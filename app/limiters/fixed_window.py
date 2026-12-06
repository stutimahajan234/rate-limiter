from __future__ import annotations

import time

from .base import Clock, Decision, RateLimiter


class FixedWindowLimiter(RateLimiter):
    """Counts requests per aligned time window; the counter resets at each boundary.

    Cheapest option (one int per key) but has the classic boundary flaw: a
    client can send `limit` requests just before a boundary and `limit` more
    just after, i.e. 2x the limit in a short span.
    """

    name = "fixed_window"

    def __init__(self, limit: int, window: float, clock: Clock = time.monotonic):
        super().__init__(limit, window, clock)
        self._state: dict[str, tuple[int, int]] = {}   # key -> (window_index, count)

    def _evaluate(self, key: str, now: float, consume: bool) -> Decision:
        idx = int(now // self.window)
        w_idx, count = self._state.get(key, (idx, 0))
        if w_idx != idx:
            count = 0
        allowed = count < self.limit
        if consume:
            if allowed:
                count += 1
            self._state[key] = (idx, count)
        time_left = (idx + 1) * self.window - now
        return Decision(
            allowed,
            self.limit,
            self.limit - count,
            0.0 if allowed else time_left,
            time_left if count > 0 else 0.0,
        )

    def _purge(self, now: float) -> None:
        idx = int(now // self.window)
        stale = [k for k, (w_idx, _) in self._state.items() if w_idx != idx]
        for k in stale:
            del self._state[k]

    def _size(self) -> int:
        return len(self._state)
