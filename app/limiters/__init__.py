import time

from .base import Clock, Decision, RateLimiter
from .fixed_window import FixedWindowLimiter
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


def build_limiter(algorithm: str, limit: int, window: float,
                  clock: Clock = time.monotonic) -> RateLimiter:
    try:
        cls = ALGORITHMS[algorithm]
    except KeyError:
        raise ValueError(
            f"unknown algorithm {algorithm!r}; choose from {sorted(ALGORITHMS)}"
        ) from None
    return cls(limit, window, clock)


__all__ = ["ALGORITHMS", "build_limiter", "Clock", "Decision", "RateLimiter"]
