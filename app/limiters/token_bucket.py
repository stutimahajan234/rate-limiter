from __future__ import annotations

from .base import Clock, Decision, RateLimiter
import time


class TokenBucketLimiter(RateLimiter):
    """Bucket of `limit` tokens refilled continuously at limit/window per second.

    Allows bursts up to `limit` while enforcing the average rate. A key that
    has no stored state is exactly equivalent to a full bucket, which is what
    lets idle keys be purged safely.
    """

    name = "token_bucket"

    def __init__(self, limit: int, window: float, clock: Clock = time.monotonic):
        super().__init__(limit, window, clock)
        self.capacity = limit
        self.refill_rate = limit / window            # tokens per second
        self._state: dict[str, tuple[float, float]] = {}   # key -> (tokens, last_ts)

    def _tokens_now(self, key: str, now: float) -> float:
        tokens, last = self._state.get(key, (float(self.capacity), now))
        return min(float(self.capacity), tokens + max(0.0, now - last) * self.refill_rate)

    def _evaluate(self, key: str, now: float, consume: bool) -> Decision:
        tokens = self._tokens_now(key, now)
        allowed = tokens >= 1.0
        if consume:
            if allowed:
                tokens -= 1.0
            self._state[key] = (tokens, now)
        retry_after = 0.0 if allowed else (1.0 - tokens) / self.refill_rate
        reset_after = (self.capacity - tokens) / self.refill_rate
        return Decision(allowed, self.limit, int(tokens + 1e-9), retry_after, reset_after)

    def _purge(self, now: float) -> None:
        full = [k for k in self._state if self._tokens_now(k, now) >= self.capacity]
        for k in full:
            del self._state[k]

    def _size(self) -> int:
        return len(self._state)
