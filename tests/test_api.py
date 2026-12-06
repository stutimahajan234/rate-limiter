import pytest
from fastapi.testclient import TestClient

from app import config
from app.limiters import ALGORITHMS
from app.main import create_app


@pytest.fixture(params=sorted(ALGORITHMS))
def client(request, clock):
    return TestClient(create_app(algorithm=request.param, clock=clock))


def hit(client, key="free_user"):
    return client.get("/protected", headers={"x-api-key": key})


def test_free_tier_limit_and_headers(client):
    for i in range(5):
        r = hit(client)
        assert r.status_code == 200
        assert r.headers["X-RateLimit-Limit"] == "5"
        assert r.headers["X-RateLimit-Remaining"] == str(4 - i)
    r = hit(client)
    assert r.status_code == 429
    assert r.headers["X-RateLimit-Remaining"] == "0"
    assert int(r.headers["Retry-After"]) >= 1


def test_premium_tier_gets_higher_limit(client):
    assert sum(hit(client, "premium_user").status_code == 200 for _ in range(30)) == 20


def test_unknown_keys_get_default_tier_and_are_isolated(client):
    assert sum(hit(client, "stranger").status_code == 200 for _ in range(10)) == 5
    assert hit(client, "another_stranger").status_code == 200


def test_missing_api_key_is_rejected(client):
    assert client.get("/protected").status_code == 422


def test_recovers_after_waiting(client, clock):
    for _ in range(5):
        hit(client)
    r = hit(client)
    assert r.status_code == 429
    clock.advance(int(r.headers["Retry-After"]) + 0.01)
    assert hit(client).status_code == 200


def test_status_does_not_consume(client):
    for _ in range(10):
        body = client.get("/status/free_user").json()
    assert body["remaining"] == 5 and body["tier"] == "free"
    assert hit(client).status_code == 200


def test_logs_are_bounded_but_totals_are_exact(clock, monkeypatch):
    monkeypatch.setattr(config, "LOG_BUFFER_SIZE", 10)
    client = TestClient(create_app(algorithm="token_bucket", clock=clock))
    for _ in range(30):
        hit(client)
    body = client.get("/logs?limit=10").json()
    assert body["total_requests"] == 30
    assert body["allowed"] == 5 and body["rejected"] == 25
    assert len(body["logs"]) == 10


def test_health(client):
    assert client.get("/health").json()["status"] == "ok"
