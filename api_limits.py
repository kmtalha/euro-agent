"""In-memory sliding-window rate limiter used by api.py.

Limits are kept per process. If you run several server instances, each instance
enforces its own limits (use a shared store such as Redis for strict global limits).
"""

import time
from collections import deque


class SlidingWindow:
    """Allow at most `limit` events per `window_seconds` for each key. limit <= 0 disables it."""

    def __init__(self, limit: int, window_seconds: int, max_keys: int = 100_000):
        self.limit = limit
        self.window = window_seconds
        self.max_keys = max_keys
        self._hits: dict = {}

    def _expire(self, hits: deque, now: float) -> None:
        while hits and now - hits[0] >= self.window:
            hits.popleft()

    def retry_after(self, key: str, now: float = None) -> int:
        """Seconds until `key` may act again (0 if it may act now)."""
        if self.limit <= 0:
            return 0
        now = time.monotonic() if now is None else now
        hits = self._hits.get(key)
        if not hits:
            return 0
        self._expire(hits, now)
        if len(hits) < self.limit:
            return 0
        return max(1, int(hits[0] + self.window - now) + 1)

    def record(self, key: str, now: float = None) -> None:
        if self.limit <= 0:
            return
        now = time.monotonic() if now is None else now
        hits = self._hits.setdefault(key, deque())
        self._expire(hits, now)
        hits.append(now)
        if len(self._hits) > self.max_keys:
            self._collect_garbage(now)

    def _collect_garbage(self, now: float) -> None:
        for key in list(self._hits):
            hits = self._hits[key]
            self._expire(hits, now)
            if not hits:
                del self._hits[key]


def acquire(checks, now: float = None):
    """Check several (name, limiter, key) rules at once.

    Nothing is recorded unless every rule allows the request, so rejected
    requests do not use up anyone's allowance.
    Returns (0, "") when allowed, otherwise (retry_after_seconds, rule_name).
    """
    now = time.monotonic() if now is None else now
    for name, limiter, key in checks:
        wait = limiter.retry_after(key, now)
        if wait > 0:
            return wait, name
    for _, limiter, key in checks:
        limiter.record(key, now)
    return 0, ""
