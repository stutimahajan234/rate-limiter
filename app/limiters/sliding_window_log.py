from __future__ import annotations

import time
from collections import deque

from .base import Clock, Decision, RateLimiter


class SlidingWindowLogLimiter(RateLimiter):
    """Keeps a timestamp per admitted request and counts those in the last `window`.

    Exact (no boundary burst) but O(limit) memory per key.
    """

    name = "sliding_window_log"

    def __init__(self, limit: int, window: float, clock: Clock = time.monotonic):
        super().__init__(limit, window, clock)
        self._logs: dict[str, deque[float]] = {}

    def _evaluate(self, key: str, now: float, consume: bool) -> Decision:
        log = self._logs.get(key)
        cutoff = now - self.window
        if log is not None:
            while log and log[0] <= cutoff:
                log.popleft()
        count = len(log) if log else 0
        allowed = count < self.limit
        if consume and allowed:
            if log is None:
                log = self._logs[key] = deque()
            log.append(now)
            count += 1
        retry_after = 0.0 if allowed else log[0] + self.window - now
        reset_after = (log[-1] + self.window - now) if count > 0 else 0.0
        return Decision(allowed, self.limit, self.limit - count, retry_after, reset_after)

    def _purge(self, now: float) -> None:
        cutoff = now - self.window
        stale = [k for k, log in self._logs.items() if not log or log[-1] <= cutoff]
        for k in stale:
            del self._logs[k]

    def _size(self) -> int:
        return len(self._logs)
