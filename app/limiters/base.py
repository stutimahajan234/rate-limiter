"""Common interface shared by every rate-limiting algorithm.

All algorithms expose the same two operations:

    check(key)  -> consume one request for `key` and report the decision
    peek(key)   -> report what check() would say, without consuming anything

Each limiter holds its own per-key state behind a lock, so check() is atomic:
two threads can never both observe "1 token left" and both be admitted.
Time comes from an injectable clock so tests can control it deterministically.
"""
from __future__ import annotations

import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Callable

Clock = Callable[[], float]


@dataclass(frozen=True)
class Decision:
    allowed: bool
    limit: int            # max requests per window (bucket capacity)
    remaining: int        # whole requests still available after this call
    retry_after: float    # seconds until a request would be admitted (0 if allowed)
    reset_after: float    # seconds until this key's state is fully reset


class RateLimiter(ABC):
    name: str = "base"
    PURGE_EVERY = 1000    # sweep idle keys every N check() calls

    def __init__(self, limit: int, window: float, clock: Clock = time.monotonic):
        if limit < 1:
            raise ValueError("limit must be >= 1")
        if window <= 0:
            raise ValueError("window must be > 0")
        self.limit = limit
        self.window = window
        self._clock = clock
        self._lock = threading.Lock()
        self._calls = 0

    # ---- public API -------------------------------------------------------
    def check(self, key: str) -> Decision:
        with self._lock:
            now = self._clock()
            self._calls += 1
            if self._calls % self.PURGE_EVERY == 0:
                self._purge(now)
            return self._evaluate(key, now, consume=True)

    def peek(self, key: str) -> Decision:
        with self._lock:
            return self._evaluate(key, self._clock(), consume=False)

    def purge(self) -> None:
        """Drop state for keys that have been idle long enough to be 'fresh'."""
        with self._lock:
            self._purge(self._clock())

    def __len__(self) -> int:
        with self._lock:
            return self._size()

    def __bool__(self) -> bool:      # a limiter is always truthy, even with no keys yet
        return True

    # ---- implemented by each algorithm -----------------------------------
    @abstractmethod
    def _evaluate(self, key: str, now: float, consume: bool) -> Decision: ...

    @abstractmethod
    def _purge(self, now: float) -> None: ...

    @abstractmethod
    def _size(self) -> int: ...
