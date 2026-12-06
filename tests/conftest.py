import pytest

from app.limiters import build_limiter


class FakeClock:
    """Deterministic clock: time only moves when the test says so."""

    def __init__(self, start: float = 0.0):
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds

    def set(self, t: float) -> None:
        self.now = t


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def make_limiter(clock):
    def _make(algorithm, limit, window):
        return build_limiter(algorithm, limit, window, clock)
    return _make
