"""Thread State: what the bot's last answer in a thread settled, for follow-ups.

The state holds only the bot's own resolved metric, definition, period,
filters, and SQL, never anyone's raw messages. It lives in memory, keyed
on the thread, and rides along on each answer as Slack message metadata,
so after a restart it can be rebuilt from the bot's own replies.

Three more things are kept per thread, in memory only: the last answer's
data (to reformat it without asking again), the clarifying question the
bot is waiting on, and whether the bot has replied in the thread.
"""

import threading
from collections import OrderedDict
from dataclasses import asdict, dataclass
from typing import Any

EVENT_TYPE = "r2v2_answer"
MAX_CHARS = 200
MAX_SQL_CHARS = 2500
MAX_FILTERS = 5
SEPARATOR = "; "
PROMPT_FIELDS = ("metric", "definition", "period", "filters", "unit", "shape")


@dataclass(frozen=True)
class ThreadState:
    """The last answer's settled terms.

    Attributes
    ----------
    metric : str
        Metric name, e.g. "churn_rate".
    definition : str
        The definition used, one sentence.
    period : str
        The period answered, e.g. "April 2026".
    filters : tuple of str
        Filters applied, e.g. ("paid plans",).
    unit : str
        count, usd, percent, minutes, or other.
    shape : str
        number, table, or chart.
    label : str
        The metric in plain words, e.g. "monthly churn rate for paid plans".
    sql : str
        The query behind the answer, for a ``sql`` reply after a restart.
    """

    metric: str
    definition: str
    period: str
    filters: tuple[str, ...] = ()
    unit: str = "other"
    shape: str = "number"
    label: str = ""
    sql: str = ""

    def __post_init__(self):
        for name in ("metric", "definition", "period", "unit", "shape", "label"):
            object.__setattr__(self, name, str(getattr(self, name))[:MAX_CHARS])
        filters = tuple(str(f)[:MAX_CHARS] for f in self.filters if str(f).strip())[:MAX_FILTERS]
        object.__setattr__(self, "filters", filters)
        object.__setattr__(self, "sql", str(self.sql or "")[:MAX_SQL_CHARS])

    def to_prompt(self) -> dict:
        """Return the state as the router sees it: the settled terms, without the SQL."""
        fields = {name: getattr(self, name) for name in PROMPT_FIELDS}
        fields["filters"] = list(self.filters)
        return fields

    def to_metadata(self) -> dict:
        """Return Slack message metadata carrying the state (string values only)."""
        payload = asdict(self)
        payload["filters"] = SEPARATOR.join(self.filters)
        return {"event_type": EVENT_TYPE, "event_payload": payload}

    @classmethod
    def from_metadata(cls, metadata: dict | None) -> "ThreadState | None":
        """Read a state back from a message's metadata; None if it holds none."""
        if not metadata or metadata.get("event_type") != EVENT_TYPE:
            return None
        payload = metadata.get("event_payload")
        if not isinstance(payload, dict):
            return None
        try:
            filters = payload.get("filters") or ""
            return cls(
                metric=payload["metric"],
                definition=payload["definition"],
                period=payload["period"],
                filters=tuple(f for f in str(filters).split(SEPARATOR) if f),
                unit=payload.get("unit", "other"),
                shape=payload.get("shape", "number"),
                label=payload.get("label", ""),
                sql=payload.get("sql", ""),
            )
        except KeyError:
            return None


def latest_from_replies(messages: list[dict], bot_user_id: str | None, bot_id: str | None) -> ThreadState | None:
    """Rebuild a thread's state from the bot's own replies.

    Parameters
    ----------
    messages : list of dict
        The thread's messages, oldest first (``conversations.replies``).
    bot_user_id, bot_id : str or None
        This bot's identity; messages from anyone else are skipped.

    Returns
    -------
    ThreadState or None
        The state on the bot's newest answer in the thread.
    """
    for message in reversed(messages):
        own = (bot_id and message.get("bot_id") == bot_id) or (bot_user_id and message.get("user") == bot_user_id)
        if own and message.get("bot_id"):
            state = ThreadState.from_metadata(message.get("metadata"))
            if state is not None:
                return state
    return None


@dataclass
class LastAnswer:
    """The last answer the bot gave in a thread, kept so it can be shown another way without asking again.

    Attributes
    ----------
    result : EngineResult
        The engine's result, with its data and SQL.
    decision : Decision
        The router's terms for it.
    sentence : str
        The opening sentence of the reply.
    layout : str
        How it was last shown: table, list, chart, or plain.
    calculation : str
        The line under a rate that says what its two counts counted, if any.
    """

    result: Any
    decision: Any
    sentence: str
    layout: str = "plain"
    calculation: str = ""


class ThreadStore:
    """One value per thread, in memory, keyed on ``channel:thread_ts``.

    Parameters
    ----------
    max_threads : int
        How many threads to remember; the least recently used go first.
    """

    def __init__(self, max_threads: int = 1000):
        self.max_threads = max_threads
        self._values: OrderedDict[str, Any] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, thread_id: str | None) -> Any:
        """Return the thread's value, or None."""
        if thread_id is None:
            return None
        with self._lock:
            if thread_id not in self._values:
                return None
            self._values.move_to_end(thread_id)
            return self._values[thread_id]

    def set(self, thread_id: str, value: Any) -> None:
        """Remember the thread's value."""
        with self._lock:
            self._values[thread_id] = value
            self._values.move_to_end(thread_id)
            while len(self._values) > self.max_threads:
                self._values.popitem(last=False)

    def pop(self, thread_id: str | None) -> Any:
        """Forget the thread's value and return it, or None."""
        if thread_id is None:
            return None
        with self._lock:
            return self._values.pop(thread_id, None)


ThreadStateStore = ThreadStore

STORE = ThreadStore()  # ThreadState: what the last answer settled
ANSWERS = ThreadStore(200)  # LastAnswer: the last answer's data
PENDING = ThreadStore()  # str: the clarifying question the bot is waiting on
REPLIED = ThreadStore(5000)  # bool: whether the bot has replied in the thread
