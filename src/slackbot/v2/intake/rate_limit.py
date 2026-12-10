"""Per-user rate limit for Slack messages: at most 5 questions in any rolling minute."""

import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable

LIMIT_TEXT = "You've asked {limit} questions in the last minute. Please wait {seconds} seconds, then ask again."


class RateLimiter:
    """Count each user's questions over a rolling window.

    Parameters
    ----------
    limit : int
        Questions allowed per window.
    window : float
        Window length in seconds.
    clock : callable
        Returns the time in seconds (``time.monotonic``; a fake in tests).
    """

    def __init__(self, limit: int = 5, window: float = 60.0, clock: Callable[[], float] = time.monotonic):
        self.limit = limit
        self.window = window
        self._clock = clock
        self._times: dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, user_id: str | None) -> float:
        """Count one question from ``user_id`` if the limit allows it.

        Returns
        -------
        float
            0 when the question may go ahead (it is counted), otherwise the
            seconds until it would be allowed (it is not counted).
        """
        if user_id is None:
            return 0
        with self._lock:
            now = self._clock()
            times = self._times[user_id]
            while times and times[0] <= now - self.window:
                times.popleft()
            if len(times) >= self.limit:
                return times[0] + self.window - now
            times.append(now)
            return 0


LIMITER = RateLimiter()
