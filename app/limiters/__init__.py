import time

from .base import Clock, Decision, RateLimiter
from .fixed_window import FixedWindowLimiter
from .redis_limiters import REDIS_ALGORITHMS
from .resilient import MODES as FAILURE_MODES
from .resilient import ResilientLimiter
from .sliding_window_counter import SlidingWindowCounterLimiter
from .sliding_window_log import SlidingWindowLogLimiter
from .token_bucket import TokenBucketLimiter

ALGORITHMS: dict[str, type[RateLimiter]] = {
    cls.name: cls
    for cls in (
        TokenBucketLimiter,
        FixedWindowLimiter,
        SlidingWindowLogLimiter,
        SlidingWindowCounterLimiter,
    )
}


def build_limiter(algorithm: str, limit: int, window: float, clock: Clock | None = None,
                  *, redis=None, prefix: str = "rl", ttl_margin: float = 1.0):
    """In-memory limiter by default; Redis-backed when a client is passed."""
    table = REDIS_ALGORITHMS if redis is not None else ALGORITHMS
    try:
        cls = table[algorithm]
    except KeyError:
        raise ValueError(
            f"unknown algorithm {algorithm!r}; choose from {sorted(table)}"
        ) from None
    if redis is not None:
        return cls(limit, window, clock, client=redis, prefix=prefix, ttl_margin=ttl_margin)
    return cls(limit, window, clock or time.monotonic)


__all__ = ["ALGORITHMS", "REDIS_ALGORITHMS", "FAILURE_MODES", "ResilientLimiter",
           "build_limiter", "Clock", "Decision", "RateLimiter"]
