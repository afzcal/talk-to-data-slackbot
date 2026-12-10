"""Thread Memory: the last question and answer in each Slack thread, for follow-ups.

Memory lasts only within a thread and only while the bot runs (the design's pick);
the oldest threads are dropped past a cap.
"""

import threading
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Turn:
    """One question and the bot's reply.

    Attributes
    ----------
    question : str
        The standalone question the bot worked on (the user's words for ask and refuse).
    reply : str
        The reply text.
    route : str
        answer, ask, refuse, or error.
    sql : str | None
        The SQL behind an answer, so a follow-up can keep its definition.
    result, decision, wording
        The engine result, router decision, and writer lines behind an answer, so
        "show it as a table" can reshape it without running the question again.
    """

    question: str
    reply: str
    route: str
    sql: str | None = None
    result: Any = None
    decision: Any = None
    wording: Any = None


class ThreadMemory:
    """The last ``Turn`` per thread id.

    Parameters
    ----------
    max_threads : int
        How many threads to keep before forgetting the oldest.
    """

    def __init__(self, max_threads: int = 1000):
        self._turns: OrderedDict[str, Turn] = OrderedDict()
        self._max = max_threads
        self._lock = threading.Lock()

    def get(self, thread_id: str | None) -> Turn | None:
        """Return the thread's last turn, or None."""
        if thread_id is None:
            return None
        with self._lock:
            return self._turns.get(thread_id)

    def remember(self, thread_id: str | None, turn: Turn) -> None:
        """Store the thread's latest turn; without a thread id, nothing is kept."""
        if thread_id is None:
            return
        with self._lock:
            self._turns.pop(thread_id, None)
            self._turns[thread_id] = turn
            while len(self._turns) > self._max:
                self._turns.popitem(last=False)
