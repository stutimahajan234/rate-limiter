"""Failure handling. None of these need a running Redis."""
import pytest
import redis
from fastapi.testclient import TestClient

from app import config
from app.limiters import ResilientLimiter, build_limiter
from app.limiters.base import Decision
from app.main import create_app


class FlakyLimiter:
    """Stands in for a Redis limiter; raises while `down` is True."""
    limit, window = 5, 10

    def __init__(self):
        self.down = True
        self.calls = 0

    def check(self, key):
        self.calls += 1
        if self.down:
            raise redis.ConnectionError("boom")
        return Decision(True, 5, 4, 0.0, 0.0)

    peek = check


def make(mode, clock, cooldown=5.0):
    primary = FlakyLimiter()
    fallback = build_limiter("token_bucket", 5, 10, clock) if mode == "local" else None
    return primary, ResilientLimiter(primary, mode, fallback, cooldown=cooldown, clock=clock)


def test_fail_open_admits_while_redis_is_down(clock):
    _, lim = make("open", clock)
    assert all(lim.check("k").allowed for _ in range(20))
    assert lim.degraded


def test_fail_closed_rejects_with_retry_hint(clock):
    _, lim = make("closed", clock, cooldown=5.0)
    d = lim.check("k")
    assert not d.allowed and d.retry_after == 5.0


def test_local_fallback_still_enforces_a_limit(clock):
    _, lim = make("local", clock)
    results = [lim.check("k").allowed for _ in range(10)]
    assert sum(results) == 5


def test_circuit_breaker_skips_redis_during_cooldown_then_probes(clock):
    primary, lim = make("open", clock, cooldown=5.0)
    for _ in range(10):
        lim.check("k")
    assert primary.calls == 1                  # one failure, then skipped
    clock.advance(5.1)
    lim.check("k")
    assert primary.calls == 2                  # cooldown over -> probe again


def test_recovers_when_redis_comes_back(clock):
    primary, lim = make("closed", clock, cooldown=5.0)
    assert not lim.check("k").allowed
    primary.down = False
    clock.advance(5.1)
    assert lim.check("k").allowed and not lim.degraded


def test_non_redis_errors_are_not_swallowed(clock):
    class Buggy(FlakyLimiter):
        def check(self, key):
            raise ValueError("a real bug")
    lim = ResilientLimiter(Buggy(), "open", cooldown=5, clock=clock)
    with pytest.raises(ValueError):
        lim.check("k")


def test_invalid_configuration():
    with pytest.raises(ValueError):
        ResilientLimiter(FlakyLimiter(), "nope")
    with pytest.raises(ValueError):
        ResilientLimiter(FlakyLimiter(), "local")      # needs a fallback


# ---- whole app with a Redis that is unreachable --------------------------------
def dead_redis():
    return redis.Redis(port=1, socket_connect_timeout=0.05, socket_timeout=0.05)


def statuses(client, n):
    return [client.get("/protected", headers={"x-api-key": "free_user"}).status_code
            for _ in range(n)]


def test_app_survives_dead_redis_open():
    c = TestClient(create_app(redis_client=dead_redis(), failure_mode="open"))
    assert statuses(c, 8) == [200] * 8
    assert c.get("/health").json()["status"] == "degraded"


def test_app_survives_dead_redis_local_and_still_limits():
    c = TestClient(create_app(redis_client=dead_redis(), failure_mode="local"))
    codes = statuses(c, 8)
    assert codes.count(200) == 5 and codes.count(429) == 3


def test_app_survives_dead_redis_closed():
    c = TestClient(create_app(redis_client=dead_redis(), failure_mode="closed"))
    assert set(statuses(c, 4)) == {429}


def test_app_starts_with_dead_redis_url(monkeypatch):
    monkeypatch.setattr(config, "REDIS_URL", "redis://127.0.0.1:1/0")
    c = TestClient(create_app())
    assert c.get("/health").json()["backend"] == "redis"


def test_event_hook_reports_failures_and_degraded_calls(clock):
    events = []
    primary = FlakyLimiter()
    lim = ResilientLimiter(primary, "open", cooldown=5, clock=clock, on_event=events.append)
    for _ in range(3):
        lim.check("k")
    assert events == ["failure", "degraded", "degraded", "degraded"]


def test_limiters_are_always_truthy_without_touching_redis(clock):
    primary = FlakyLimiter()
    assert bool(ResilientLimiter(primary, "open", clock=clock))
    assert primary.calls == 0
