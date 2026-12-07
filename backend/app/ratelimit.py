"""Sliding-window counters for rate limits (sign-in attempts, language-model calls). In memory: the app runs as one
process, and a restart forgetting the counts is acceptable for limits measured in minutes."""
from __future__ import annotations

import math
import threading
import time
from collections import deque


class SlidingWindow:
    def __init__(self, limit: int, window_s: float) -> None:
        self.limit, self.window_s = limit, window_s
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def _recent(self, key: str, now: float) -> deque[float]:
        q = self._hits.setdefault(key, deque())
        while q and q[0] <= now - self.window_s:
            q.popleft()
        return q

    def retry_after(self, key: str) -> int:
        """Seconds until ``key`` may act again (0: it may now). A limit of 0 means no limit."""
        if self.limit <= 0:
            return 0
        with self._lock:
            now = time.monotonic()
            q = self._recent(key, now)
            return max(1, math.ceil(q[0] + self.window_s - now)) if len(q) >= self.limit else 0

    def hit(self, key: str) -> None:
        if self.limit <= 0:
            return
        with self._lock:
            now = time.monotonic()
            self._recent(key, now).append(now)
            if len(self._hits) > 10_000:  # forget idle keys
                for k in [k for k, q in self._hits.items() if not q or q[-1] <= now - self.window_s]:
                    del self._hits[k]

    def take(self, key: str) -> int:
        """Count one action if allowed; returns 0, or the seconds to wait (and counts nothing)."""
        if self.limit <= 0:
            return 0
        with self._lock:
            now = time.monotonic()
            q = self._recent(key, now)
            if len(q) >= self.limit:
                return max(1, math.ceil(q[0] + self.window_s - now))
            q.append(now)
            return 0

    def reset(self, key: str) -> None:
        with self._lock:
            self._hits.pop(key, None)
