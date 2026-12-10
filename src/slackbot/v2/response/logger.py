"""Logger: one JSON line per question in ``logs/v2_questions.jsonl``.

Each line records the question, how it was routed, the checks, the SQL,
the answer, the row count, tokens, seconds per stage, why any retry
happened, and what PandasAI sent to the model. The engine scrubs the
database login out of its errors before they get here.
"""

import json
import logging
import threading
from datetime import datetime
from pathlib import Path

logger = logging.getLogger(__name__)

LOG_FILE = Path(__file__).resolve().parents[4] / "logs" / "v2_questions.jsonl"
_lock = threading.Lock()


def log_question(record: dict) -> None:
    """Append one question's record, stamped with the local time. A failure to write is only warned about."""
    stamped = {"time": datetime.now().astimezone().isoformat(timespec="seconds"), **record}
    line = json.dumps(stamped, default=str, ensure_ascii=False)
    try:
        with _lock:
            LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
            with LOG_FILE.open("a", encoding="utf-8") as log:
                log.write(line + "\n")
    except OSError as exc:
        logger.warning("Couldn't write the question log: %s", type(exc).__name__)
