import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

from app import config
from app.client_ip import client_ip
from app.main import create_app


def make_client(monkeypatch, clock, limit=5, window=60.0, hops=0, algorithm="token_bucket"):
    monkeypatch.setattr(config, "IP_LIMIT", limit)
    monkeypatch.setattr(config, "IP_WINDOW", window)
    monkeypatch.setattr(config, "TRUSTED_PROXY_HOPS", hops)
    return TestClient(create_app(algorithm=algorithm, clock=clock))


def get(client, key="premium_user", xff=None):
    headers = {"x-api-key": key}
    if xff:
        headers["x-forwarded-for"] = xff
    return client.get("/protected", headers=headers)


def test_ip_limit_applies_across_all_keys(monkeypatch, clock):
    c = make_client(monkeypatch, clock, limit=5)
    codes = [get(c, "premium_user").status_code for _ in range(3)]
    codes += [get(c, "free_user").status_code for _ in range(3)]
    assert codes == [200, 200, 200, 200, 200, 429]
    r = get(c)
    assert r.status_code == 429 and r.headers["X-RateLimit-Scope"] == "ip"
    assert int(r.headers["Retry-After"]) >= 1


def test_bad_key_floods_are_throttled_by_ip(monkeypatch, clock):
    """The point of checking the IP BEFORE the key: 401s are not free."""
    c = make_client(monkeypatch, clock, limit=5)
    codes = [get(c, f"junk{i}").status_code for i in range(8)]
    assert codes == [401] * 5 + [429] * 3


def test_key_limit_reports_key_scope(monkeypatch, clock):
    c = make_client(monkeypatch, clock, limit=1000)
    for _ in range(5):
        get(c, "free_user")
    r = get(c, "free_user")
    assert r.status_code == 429 and r.headers["X-RateLimit-Scope"] == "key"


def test_ip_limit_recovers(monkeypatch, clock):
    c = make_client(monkeypatch, clock, limit=2, window=10)
    assert [get(c).status_code for _ in range(3)] == [200, 200, 429]
    clock.advance(10.1)
    assert get(c).status_code == 200


def test_ip_limit_zero_disables(monkeypatch, clock):
    c = make_client(monkeypatch, clock, limit=0)
    assert c.app.state.ip_limiter is None
    assert [get(c, "premium_user").status_code for _ in range(20)] == [200] * 20


def test_spoofed_forwarded_for_is_ignored_by_default(monkeypatch, clock):
    c = make_client(monkeypatch, clock, limit=3, hops=0)
    codes = [get(c, xff=f"10.0.0.{i}").status_code for i in range(5)]
    assert codes == [200, 200, 200, 429, 429]          # rotating the header doesn't help


def test_trusted_proxy_hops_uses_rightmost_entries(monkeypatch, clock):
    c = make_client(monkeypatch, clock, limit=2, hops=1)
    # same proxy-appended address (rightmost) => same client, whatever the client forged on the left
    codes = [get(c, xff=f"forged{i}, 203.0.113.9").status_code for i in range(4)]
    assert codes == [200, 200, 429, 429]
    # a different real client gets its own budget
    assert get(c, xff="forged, 198.51.100.7").status_code == 200


def _request(peer, xff=None):
    headers = [(b"x-forwarded-for", xff.encode())] if xff else []
    return Request({"type": "http", "headers": headers, "client": (peer, 1234)})


def test_client_ip_edge_cases():
    assert client_ip(_request("9.9.9.9"), 0) == "9.9.9.9"
    assert client_ip(_request("9.9.9.9", "1.1.1.1"), 0) == "9.9.9.9"
    assert client_ip(_request("9.9.9.9", "a, b, c"), 1) == "c"
    assert client_ip(_request("9.9.9.9", "a, b, c"), 2) == "b"
    assert client_ip(_request("9.9.9.9", "only"), 2) == "9.9.9.9"       # chain too short
    assert client_ip(_request("9.9.9.9"), 1) == "9.9.9.9"               # no header
    assert client_ip(Request({"type": "http", "headers": [], "client": None}), 0) == "unknown"


def test_whoami_shows_what_the_limiter_sees(monkeypatch, clock):
    c = make_client(monkeypatch, clock, hops=1)
    body = c.get("/whoami", headers={"x-forwarded-for": "1.2.3.4, 5.6.7.8"}).json()
    assert body["client_ip"] == "5.6.7.8" and body["trusted_proxy_hops"] == 1
