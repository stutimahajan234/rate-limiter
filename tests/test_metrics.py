import pytest
import redis
from fastapi.testclient import TestClient
from prometheus_client import REGISTRY

from app import config
from app.main import create_app


def value(name, **labels):
    return REGISTRY.get_sample_value(name, labels) or 0.0


@pytest.fixture
def client(clock, monkeypatch):
    monkeypatch.setattr(config, "IP_LIMIT", 1000)
    return TestClient(create_app(algorithm="token_bucket", clock=clock))


def hit(c, key):
    return c.get("/protected", headers={"x-api-key": key})


def test_request_counters_by_tier_and_decision(client):
    before = {d: value("ratelimiter_requests_total", tier="free", decision=d)
              for d in ("allowed", "rejected")}
    unauth_before = value("ratelimiter_requests_total", tier="none", decision="unauthorized")
    for _ in range(7):
        hit(client, "free_user")                 # 5 allowed, 2 rejected
    hit(client, "nobody")
    assert value("ratelimiter_requests_total", tier="free", decision="allowed") - before["allowed"] == 5
    assert value("ratelimiter_requests_total", tier="free", decision="rejected") - before["rejected"] == 2
    assert value("ratelimiter_requests_total", tier="none", decision="unauthorized") - unauth_before == 1


def test_ip_limited_counter(clock, monkeypatch):
    monkeypatch.setattr(config, "IP_LIMIT", 2)
    c = TestClient(create_app(clock=clock))
    before = value("ratelimiter_requests_total", tier="none", decision="ip_limited")
    for _ in range(5):
        hit(c, "premium_user")
    assert value("ratelimiter_requests_total", tier="none", decision="ip_limited") - before == 3


def test_check_latency_histogram_counts_every_check(client):
    labels = dict(backend="memory", algorithm="token_bucket")
    before = value("ratelimiter_check_seconds_count", **labels)
    for _ in range(4):
        hit(client, "premium_user")
    # one key check + one IP check per request
    assert value("ratelimiter_check_seconds_count", **labels) - before == 8


def test_metrics_endpoint_format_and_no_high_cardinality_labels(client):
    hit(client, "free_user")
    r = client.get("/metrics")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/plain")
    for name in ("ratelimiter_requests_total", "ratelimiter_check_seconds_bucket",
                 "ratelimiter_redis_failures_total", "ratelimiter_degraded_decisions_total"):
        assert name in r.text
    assert "free_user" not in r.text and "testclient" not in r.text   # no per-key / per-IP series


def test_redis_failures_are_counted(monkeypatch):
    monkeypatch.setattr(config, "IP_LIMIT", 0)
    dead = redis.Redis(port=1, socket_connect_timeout=0.05, socket_timeout=0.05)
    c = TestClient(create_app(redis_client=dead, failure_mode="open"))
    f0 = value("ratelimiter_redis_failures_total")
    d0 = value("ratelimiter_degraded_decisions_total")
    for _ in range(5):
        hit(c, "free_user")
    assert value("ratelimiter_redis_failures_total") - f0 == 1       # breaker trips once
    assert value("ratelimiter_degraded_decisions_total") - d0 == 5


def test_admin_token_protects_logs_and_metrics(clock, monkeypatch):
    monkeypatch.setattr(config, "ADMIN_TOKEN", "s3cret")
    c = TestClient(create_app(clock=clock))
    for path in ("/logs", "/metrics"):
        assert c.get(path).status_code == 401
        assert c.get(path, headers={"Authorization": "Bearer wrong"}).status_code == 401
        assert c.get(path, headers={"Authorization": "Bearer s3cret"}).status_code == 200
    assert c.get("/health").status_code == 200          # liveness stays open
