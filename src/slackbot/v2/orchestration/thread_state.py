"""Thread State: what the bot's last answer in a thread settled, for follow-ups.

The state holds only the bot's own resolved metric, definition, period,
and filters, never anyone's raw messages. It lives in memory, keyed on
the thread, and rides along on each answer as Slack message metadata, so
after a restart it can be rebuilt from the bot's own replies.
"""

import threading
from collections import OrderedDict
from dataclasses import asdict, dataclass

EVENT_TYPE = "r2v2_answer"
MAX_CHARS = 200
MAX_FILTERS = 5
SEPARATOR = "; "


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
    """

    metric: str
    definition: str
    period: str
    filters: tuple[str, ...] = ()
    unit: str = "other"
    shape: str = "number"

    def __post_init__(self):
        for name in ("metric", "definition", "period", "unit", "shape"):
            object.__setattr__(self, name, str(getattr(self, name))[:MAX_CHARS])
        filters = tuple(str(f)[:MAX_CHARS] for f in self.filters if str(f).strip())[:MAX_FILTERS]
        object.__setattr__(self, "filters", filters)

    def to_prompt(self) -> dict:
        """Return the state as the router sees it."""
        fields = asdict(self)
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


class ThreadStateStore:
    """Thread states in memory, keyed on ``channel:thread_ts``.

    Parameters
    ----------
    max_threads : int
        How many threads to remember; the least recently used go first.
    """

    def __init__(self, max_threads: int = 1000):
        self.max_threads = max_threads
        self._states: OrderedDict[str, ThreadState] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, thread_id: str | None) -> ThreadState | None:
        """Return the thread's state, or None."""
        if thread_id is None:
            return None
        with self._lock:
            state = self._states.get(thread_id)
            if state is not None:
                self._states.move_to_end(thread_id)
            return state

    def set(self, thread_id: str, state: ThreadState) -> None:
        """Remember the state of the thread's latest answer."""
        with self._lock:
            self._states[thread_id] = state
            self._states.move_to_end(thread_id)
            while len(self._states) > self.max_threads:
                self._states.popitem(last=False)


STORE = ThreadStateStore()
