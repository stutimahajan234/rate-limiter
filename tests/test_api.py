import pytest
from fastapi.testclient import TestClient

from app import config
from app.limiters import ALGORITHMS
from app.main import create_app

COMBOS = [(b, a) for b in ("memory", "redis") for a in sorted(ALGORITHMS)]


@pytest.fixture(params=COMBOS, ids=lambda p: f"{p[0]}-{p[1]}")
def client(request, clock, monkeypatch):
    backend, algo = request.param
    if backend == "memory":
        return TestClient(create_app(algorithm=algo, clock=clock))
    redis_client = request.getfixturevalue("redis_client")
    monkeypatch.setattr(config, "REDIS_PREFIX", request.getfixturevalue("redis_prefix"))
    return TestClient(create_app(algorithm=algo, clock=clock, redis_client=redis_client))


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


def test_tiers_are_isolated(client):
    for _ in range(6):
        hit(client, "free_user")
    assert hit(client, "premium_user").status_code == 200


def test_unknown_keys_are_rejected_and_create_no_state(client):
    for key in ("stranger", "x" * 65, "bad key!", "../etc"):
        assert hit(client, key).status_code == 401
    assert all(len(lim) == 0 for lim in client.app.state.limiters.values())
    assert client.get("/status/stranger").status_code == 404
    assert client.get("/logs").json()["unauthorized"] == 4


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


def test_health(client):
    body = client.get("/health").json()
    assert body["status"] == "ok"
    assert body["backend"] in ("memory", "redis")


def test_logs_are_bounded_but_totals_are_exact(clock, monkeypatch):
    monkeypatch.setattr(config, "LOG_BUFFER_SIZE", 10)
    client = TestClient(create_app(algorithm="token_bucket", clock=clock))
    for _ in range(30):
        hit(client)
    body = client.get("/logs?limit=10").json()
    assert body["total_requests"] == 30
    assert body["allowed"] == 5 and body["rejected"] == 25
    assert len(body["logs"]) == 10


def test_api_keys_env_parsing():
    assert config.parse_api_keys("abc:premium, def") == {"abc": "premium", "def": "free"}
    with pytest.raises(ValueError):
        config.parse_api_keys("abc:gold")
    with pytest.raises(ValueError):
        config.parse_api_keys("bad key:free")


def test_ip_limiter_is_separate_from_key_state(client):
    for key in ("stranger", "bad key!"):
        hit(client, key)
    assert client.app.state.ip_limiter is None or len(client.app.state.ip_limiter) == 1
    assert all(len(lim) == 0 for lim in client.app.state.limiters.values())


def test_tiers_env_parsing():
    parsed = config.parse_tiers("bench:1000000:1, gold:50:10")
    assert parsed["gold"].limit == 50 and parsed["gold"].window == 10.0
    for bad in ("x", "x:0:5", "x:5:0", "x:five:5", "bad name:5:5", ":5:5"):
        with pytest.raises(ValueError):
            config.parse_tiers(bad)
