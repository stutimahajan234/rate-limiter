from __future__ import annotations

import math
import time

from .base import Clock, Decision, RateLimiter


class SlidingWindowCounterLimiter(RateLimiter):
    """Approximates a sliding window using two fixed-window counters.

    estimate = previous_count * (1 - fraction_elapsed) + current_count

    O(1) memory per key and no boundary burst, at the cost of assuming the
    previous window's requests were evenly spread (an approximation).
    """

    name = "sliding_window_counter"

    def __init__(self, limit: int, window: float, clock: Clock = time.monotonic):
        super().__init__(limit, window, clock)
        # key -> (window_index, current_count, previous_count)
        self._state: dict[str, tuple[int, int, int]] = {}

    def _rolled(self, key: str, idx: int) -> tuple[int, int]:
        w_idx, cur, prev = self._state.get(key, (idx, 0, 0))
        if w_idx == idx:
            return cur, prev
        if w_idx == idx - 1:
            return 0, cur
        return 0, 0

    def _retry_after(self, cur: int, prev: int, frac: float) -> float:
        w = self.window
        slack = self.limit - cur - 1
        if prev > 0 and slack >= 0:
            # wait inside this window until the previous window's weight decays enough
            need = 1 - slack / prev
            return max(0.0, need - frac) * w
        # cannot succeed in this window: wait for the roll (cur becomes prev), then decay
        to_roll = (1 - frac) * w
        if cur > 0:
            need = 1 - (self.limit - 1) / cur
            return to_roll + max(0.0, need) * w
        return to_roll

    def _evaluate(self, key: str, now: float, consume: bool) -> Decision:
        idx = int(now // self.window)
        frac = (now - idx * self.window) / self.window
        cur, prev = self._rolled(key, idx)
        estimate = prev * (1 - frac) + cur
        allowed = estimate + 1 <= self.limit + 1e-9
        if consume:
            if allowed:
                cur += 1
                estimate += 1
            self._state[key] = (idx, cur, prev)
        remaining = max(0, math.floor(self.limit - estimate + 1e-9))
        retry_after = 0.0 if allowed else self._retry_after(cur, prev, frac)
        to_roll = (1 - frac) * self.window
        if cur > 0:
            reset_after = to_roll + self.window
        elif prev > 0:
            reset_after = to_roll
        else:
            reset_after = 0.0
        return Decision(allowed, self.limit, remaining, retry_after, reset_after)

    def _purge(self, now: float) -> None:
        idx = int(now // self.window)
        stale = [k for k, (w_idx, _, _) in self._state.items() if w_idx < idx - 1]
        for k in stale:
            del self._state[k]

    def _size(self) -> int:
        return len(self._state)
