"""Allow something only so many times per key in a time window."""

import threading
import time
from collections import deque
from collections.abc import Callable, Hashable


class Throttle:
    """Kept in memory; may be used from several threads."""

    def __init__(
        self, limit: int, window_s: float, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._limit = limit
        self._window_s = window_s
        self._clock = clock
        self._lock = threading.Lock()
        self._recent: dict[Hashable, deque[float]] = {}

    def allow(self, key: Hashable) -> bool:
        """Count one use. False, and not counted, if the limit was reached."""
        with self._lock:
            now = self._clock()
            self._forget_old(now)
            times = self._recent.setdefault(key, deque())
            if len(times) >= self._limit:
                return False
            times.append(now)
            return True

    def _forget_old(self, now: float) -> None:
        for key, times in list(self._recent.items()):
            while times and now - times[0] >= self._window_s:
                times.popleft()
            if not times:
                del self._recent[key]
