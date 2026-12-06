import os
import uuid

import pytest
import redis

from app.limiters import build_limiter

TEST_REDIS_URL = os.getenv("TEST_REDIS_URL", "redis://localhost:6379/15")
BACKENDS = ["memory", "redis"]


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


# ---- Redis fixtures (skip when no server; fail in CI via REQUIRE_REDIS=1) ----
@pytest.fixture(scope="session")
def redis_url():
    return TEST_REDIS_URL


@pytest.fixture(scope="session")
def redis_client(redis_url):
    client = redis.Redis.from_url(redis_url, socket_connect_timeout=0.5, socket_timeout=5)
    try:
        client.ping()
    except redis.RedisError:
        msg = f"Redis not reachable at {redis_url}"
        if os.getenv("REQUIRE_REDIS"):
            pytest.fail(msg)
        pytest.skip(msg)
    return client


@pytest.fixture
def redis_prefix(redis_client):
    """A unique key prefix per test; everything under it is deleted afterwards."""
    prefix = f"test:{uuid.uuid4().hex}"
    yield prefix
    keys = list(redis_client.scan_iter(match=f"{prefix}:*", count=1000))
    if keys:
        redis_client.delete(*keys)


# ---- limiter factories -------------------------------------------------------
@pytest.fixture(params=BACKENDS)
def backend(request):
    return request.param


@pytest.fixture
def make_limiter(backend, clock, request):
    """Builds a limiter on each backend, so one test body checks both."""
    def _make(algorithm, limit, window):
        if backend == "memory":
            return build_limiter(algorithm, limit, window, clock)
        return build_limiter(
            algorithm, limit, window, clock,
            redis=request.getfixturevalue("redis_client"),
            prefix=request.getfixturevalue("redis_prefix"),
            ttl_margin=600,      # tests drive a fake clock; keep keys alive in real time
        )
    return _make


@pytest.fixture
def make_memory_limiter(clock):
    def _make(algorithm, limit, window):
        return build_limiter(algorithm, limit, window, clock)
    return _make
