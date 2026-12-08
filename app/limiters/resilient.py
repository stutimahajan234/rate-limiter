"""Failure policy + circuit breaker around a Redis limiter.

If Redis is slow or down, a rate limiter must not take the whole API down with
it, but it also must not silently stop protecting it. Three explicit policies:

  open    admit everything while Redis is unavailable   (availability first)
  closed  reject everything while Redis is unavailable  (protection first)
  local   fall back to a per-process in-memory limiter  (approximate, default)

After a failure the breaker skips Redis for `cooldown` seconds so requests do
not each wait for a timeout; the next request after the cooldown probes Redis.
"""
from __future__ import annotations

import logging
import time

from redis.exceptions import RedisError

from typing import Callable

from .base import Clock, Decision, RateLimiter

log = logging.getLogger("ratelimiter")

MODES = ("open", "closed", "local")


class ResilientLimiter:
    def __init__(self, primary: RateLimiter, mode: str = "local",
                 fallback: RateLimiter | None = None, cooldown: float = 5.0,
                 clock: Clock = time.monotonic,
                 on_event: Callable[[str], None] | None = None):
        if mode not in MODES:
            raise ValueError(f"failure mode must be one of {MODES}, got {mode!r}")
        if mode == "local" and fallback is None:
            raise ValueError("mode='local' needs a fallback limiter")
        self.primary = primary
        self.fallback = fallback
        self.mode = mode
        self.cooldown = cooldown
        self.limit = primary.limit
        self.window = primary.window
        self._clock = clock
        self._on_event = on_event or (lambda event: None)
        self._down_until = 0.0
        self.failures = 0
        self.degraded_calls = 0

    @property
    def degraded(self) -> bool:
        return self._clock() < self._down_until

    def check(self, key: str) -> Decision:
        return self._call("check", key)

    def peek(self, key: str) -> Decision:
        return self._call("peek", key)

    def __len__(self) -> int:
        return len(self.primary)

    def __bool__(self) -> bool:      # never touch Redis just to test truthiness
        return True

    def _call(self, op: str, key: str) -> Decision:
        if not self.degraded:
            try:
                return getattr(self.primary, op)(key)
            except RedisError as exc:
                self.failures += 1
                self._on_event("failure")
                self._down_until = self._clock() + self.cooldown
                log.warning("Redis unavailable (%s: %s); failure mode=%s for %.0fs",
                            type(exc).__name__, exc, self.mode, self.cooldown)
        self.degraded_calls += 1
        self._on_event("degraded")
        if self.mode == "open":
            return Decision(True, self.limit, self.limit, 0.0, 0.0)
        if self.mode == "closed":
            return Decision(False, self.limit, 0, self.cooldown, self.cooldown)
        return getattr(self.fallback, op)(key)
