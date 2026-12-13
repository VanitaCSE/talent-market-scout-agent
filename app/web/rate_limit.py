"""In-memory sliding-window rate limiter protecting live public API quota."""

from collections import deque
from threading import Lock
import time


class SlidingWindowRateLimiter:
    """Thread-safe sliding-window request limiter keyed by bucket name."""

    def __init__(self, max_requests: int = 10, window_seconds: int = 60) -> None:
        self.max_requests = max(1, max_requests)
        self.window_seconds = max(1, window_seconds)
        self._buckets: dict[str, deque[float]] = {}
        self._lock = Lock()

    def allow(self, key: str = "live_global", now: float | None = None) -> bool:
        """Record a request if under quota; return False if limit is reached."""
        ts = time.monotonic() if now is None else now
        cutoff = ts - self.window_seconds
        with self._lock:
            dq = self._buckets.setdefault(key, deque())
            while dq and dq[0] <= cutoff:
                dq.popleft()
            if len(dq) >= self.max_requests:
                return False
            dq.append(ts)
            return True
