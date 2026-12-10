"""The analysis engine's own process: one JSON request per line on stdin, one JSON reply per line on stdout.

``process.EngineProcess`` starts it with ``python -m`` and no Slack
variable in its environment; it loads only the database login, the OpenAI
key, and the model name from ``.env``. PandasAI and the code it generates
run here, away from the Slack tokens. PandasAI and LiteLLM both load the
whole ``.env`` when imported, so the Slack variables are dropped again
after the libraries load and before every request.

Requests: ``{"op": "ping"}`` (load the libraries), ``{"op": "warm_up"}``,
and ``{"op": "run", "request": {...}}``.
"""

import json
import logging
import os
import sys
from typing import TextIO

from slackbot.v2 import env
from slackbot.v2.analysis_engine import engine

logger = logging.getLogger(__name__)


def _load_libraries() -> dict:
    """Import PandasAI and LiteLLM, then report what's left of Slack in the environment.

    Both libraries load the whole ``.env`` on import, so the Slack variables
    come back with them and are dropped again here, before any generated
    code can run.
    """
    from slackbot.v2.analysis_engine import pandasai_agent  # noqa: F401 - imported for its side effects

    seen = env.drop_slack_variables() > 0
    return {"ok": True, "slack_variables": sum("SLACK" in name.upper() for name in os.environ), "dotenv_seen": seen}


def handle(message: dict) -> dict:
    """Carry out one request and return its reply."""
    op = message.get("op")
    if op == "ping":
        return _load_libraries()
    if op == "warm_up":
        engine.warm_up_here()
        return {"ok": True, "slack_variables": env.drop_slack_variables()}
    if op == "run":
        result = engine.run_here(engine.request_from_dict(message["request"]))
        return {"ok": True, "result": engine.to_dict(result)}
    return {"ok": False, "error": f"unknown op {op!r}"}


def serve(requests: TextIO, replies: TextIO) -> None:
    """Answer requests until the input closes; every non-empty line gets exactly one reply line."""
    for line in requests:
        if not line.strip():
            continue
        try:
            env.drop_slack_variables()
            reply = handle(json.loads(line))
        except Exception as exc:  # noqa: BLE001 - the bot must get a reply for every request
            reply = {"ok": False, "error": engine.short_error(f"{type(exc).__name__}: {exc}")}
        replies.write(json.dumps(reply) + "\n")
        replies.flush()


def main() -> None:
    """Keep stdout for the protocol, send everything else to stderr, and serve."""
    env.drop_slack_variables()
    replies = os.fdopen(os.dup(1), "w", buffering=1)
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    package_logger = logging.getLogger("slackbot")
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s [engine]: %(message)s"))
    package_logger.addHandler(handler)
    package_logger.setLevel(logging.INFO)
    package_logger.propagate = False
    serve(sys.stdin, replies)


if __name__ == "__main__":
    main()
