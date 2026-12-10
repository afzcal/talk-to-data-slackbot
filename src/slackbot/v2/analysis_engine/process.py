"""The bot's side of the analysis engine: start it as its own process and talk to it over pipes.

The engine process starts with an allowlisted environment
(``env.engine_environment``): its own settings and a few basics, so the
code PandasAI generates and runs there finds no Slack token and no other
secret from the bot's shell.
Each request is one JSON line in and one JSON line out. A child that dies
or doesn't answer in time is stopped, and the next request starts a new one.
"""

import atexit
import json
import logging
import os
import queue
import subprocess
import sys
import threading
from pathlib import Path

from slackbot.v2 import env

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[4]
COMMAND = (sys.executable, "-m", "slackbot.v2.analysis_engine.server")
RUN_TIMEOUT = 45.0
WARM_UP_TIMEOUT = 120.0


class EngineTimeout(Exception):
    """The engine process didn't answer in time and was stopped."""


class EngineDied(Exception):
    """The engine process stopped before answering."""


class EngineProcess:
    """One engine child process, started on first use and restarted when it dies or hangs.

    Parameters
    ----------
    command : sequence of str, optional
        How to start the child; the engine server by default, a fake in tests.
    timeout : float
        Seconds to wait for each reply unless the call says otherwise.
    cwd : path-like, optional
        Where the child runs: the repo root by default, so PandasAI's log
        and charts land there.
    """

    def __init__(
        self,
        command: tuple[str, ...] | list[str] | None = None,
        timeout: float = RUN_TIMEOUT,
        cwd: str | Path = REPO_ROOT,
    ):
        self._command = list(command or COMMAND)
        self.timeout = timeout
        self._cwd = cwd
        self._lock = threading.Lock()
        self._child: subprocess.Popen | None = None
        self._replies: queue.Queue = queue.Queue()

    def _start(self) -> None:
        self._child = subprocess.Popen(
            self._command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            env=env.engine_environment(os.environ),
            cwd=self._cwd,
            text=True,
            bufsize=1,
        )
        self._replies = queue.Queue()
        threading.Thread(target=self._read, args=(self._child, self._replies), daemon=True).start()
        logger.info("Started the engine process (pid %s)", self._child.pid)

    @staticmethod
    def _read(child: subprocess.Popen, replies: queue.Queue) -> None:
        for line in child.stdout:
            replies.put(line)
        replies.put(None)

    def _stop(self) -> None:
        child, self._child = self._child, None
        if child is None:
            return
        for close in (child.stdin.close, child.terminate):
            try:
                close()
            except OSError:
                pass
        try:
            child.wait(timeout=2)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait(timeout=2)
        child.stdout.close()

    def call(self, message: dict, timeout: float | None = None) -> dict:
        """Send one request and wait for its reply; one request at a time.

        Parameters
        ----------
        message : dict
            The request, e.g. ``{"op": "run", "request": {...}}``.
        timeout : float, optional
            Seconds to wait for the reply.

        Returns
        -------
        dict
            The child's reply.

        Raises
        ------
        EngineTimeout
            No reply in time; the child was stopped.
        EngineDied
            The child stopped before replying.
        """
        seconds = self.timeout if timeout is None else timeout
        with self._lock:
            if self._child is None or self._child.poll() is not None:
                self._stop()
                self._start()
            try:
                self._child.stdin.write(json.dumps(message) + "\n")
                self._child.stdin.flush()
                line = self._replies.get(timeout=seconds)
            except queue.Empty:
                self._stop()
                logger.warning("The engine process didn't answer in %.0f seconds; stopped it", seconds)
                raise EngineTimeout(f"no reply in {seconds:.0f} seconds") from None
            except OSError:
                line = None
            if line is None:
                code = self._child.poll()
                self._stop()
                logger.warning("The engine process stopped (exit code %s)", code)
                raise EngineDied(f"exit code {code}")
            return json.loads(line)

    def close(self) -> None:
        """Stop the child, if one is running."""
        with self._lock:
            self._stop()


ENGINE = EngineProcess()
atexit.register(ENGINE.close)
