"""Redis-only guarantees. (The shared contract tests in test_limiters.py also
run against Redis.)"""
import random
import threading

import pytest
import redis

from app.limiters import ALGORITHMS, build_limiter

ALGOS = sorted(ALGORITHMS)


@pytest.mark.parametrize("seed", [1, 2, 3])
@pytest.mark.parametrize("algo", ALGOS)
def test_redis_matches_in_memory_on_random_traffic(algo, seed, clock, redis_client, redis_prefix):
    """Differential test: the Lua scripts and the Python classes must agree
    decision-for-decision (allowed, remaining, retry_after, reset_after)."""
    mem = build_limiter(algo, 5, 10, clock)
    red = build_limiter(algo, 5, 10, clock, redis=redis_client,
                        prefix=redis_prefix, ttl_margin=600)
    rng = random.Random(seed)
    clock.set(1000.0)
    for step in range(400):
        clock.advance(rng.choice([0, 0, 0, 0.01, 0.3, 1.0, 2.5, 7.0, 11.0]))
        key = rng.choice(["a", "b", "c"])
        op = rng.choice(["check", "check", "check", "peek"])
        m, r = getattr(mem, op)(key), getattr(red, op)(key)
        where = f"step={step} op={op} key={key} t={clock.now}"
        assert (r.allowed, r.remaining) == (m.allowed, m.remaining), where
        assert r.retry_after == pytest.approx(m.retry_after, abs=1e-6), where
        assert r.reset_after == pytest.approx(m.reset_after, abs=1e-6), where


@pytest.mark.parametrize("algo", ALGOS)
def test_two_app_instances_share_one_limit(algo, clock, redis_url, redis_prefix):
    """Two separate clients/limiters = two server instances. Together they may
    admit exactly `limit` requests for the same key, never 2x."""
    limiters = [
        build_limiter(algo, 100, 60, clock, redis=redis.Redis.from_url(redis_url),
                      prefix=redis_prefix, ttl_margin=600)
        for _ in range(2)
    ]
    admitted = []

    def worker(lim):
        n = 0
        for _ in range(100):
            if lim.check("shared").allowed:
                n += 1
        admitted.append(n)

    threads = [threading.Thread(target=worker, args=(limiters[i % 2],)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sum(admitted) == 100


@pytest.mark.parametrize("algo", ALGOS)
def test_state_expires_by_ttl(algo, clock, redis_client, redis_prefix):
    lim = build_limiter(algo, 5, 10, clock, redis=redis_client, prefix=redis_prefix)
    lim.check("k")
    ttl_ms = redis_client.pttl(f"{redis_prefix}:k")
    assert 0 < ttl_ms <= 10 * 2000 + 1000          # always expires, never leaks


@pytest.mark.parametrize("algo", ALGOS)
def test_uses_redis_server_time_when_no_clock_given(algo, redis_client, redis_prefix):
    lim = build_limiter(algo, 3, 60, redis=redis_client, prefix=redis_prefix)
    assert [lim.check("k").allowed for _ in range(5)] == [True, True, True, False, False]
    assert len(lim) == 1


def test_algorithms_do_not_collide_when_prefix_includes_algorithm(redis_client, redis_prefix):
    # token bucket uses a hash, sliding log a sorted set: sharing a key would
    # raise WRONGTYPE, so the app namespaces keys by algorithm.
    a = build_limiter("token_bucket", 5, 10, redis=redis_client, prefix=f"{redis_prefix}:token_bucket")
    b = build_limiter("sliding_window_log", 5, 10, redis=redis_client, prefix=f"{redis_prefix}:sliding_window_log")
    assert a.check("k").allowed and b.check("k").allowed
