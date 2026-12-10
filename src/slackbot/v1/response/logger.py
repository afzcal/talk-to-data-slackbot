"""Logger: one JSON line per question in logs/v1_questions.jsonl.

Each line has the question, how it was routed, the SQL, the answer, and the seconds
spent in each stage. No connection details or tokens. Writing the log never breaks a reply.
"""

import json
import logging
import threading
from datetime import UTC, datetime

from slackbot.v1.analysis_engine.semantic_layer import REPO_ROOT

LOG_PATH = REPO_ROOT / "logs" / "v1_questions.jsonl"

_lock = threading.Lock()
_log = logging.getLogger(__name__)


def log_question(record: dict) -> None:
    """Append one question's record, with the time it was logged.

    Parameters
    ----------
    record : dict
        Plain values: question, route, sql, answer, seconds, and so on.
    """
    line = json.dumps({"time": datetime.now(UTC).isoformat(timespec="seconds"), **record}, default=str)
    try:
        with _lock:
            LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
            with LOG_PATH.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
    except OSError as exc:
        _log.warning("Couldn't write the question log: %s", type(exc).__name__)
