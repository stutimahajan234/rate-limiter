import threading

import pytest

from app.limiters import ALGORITHMS, build_limiter

ALGOS = sorted(ALGORITHMS)


@pytest.mark.parametrize("algo", ALGOS)
def test_burst_never_exceeds_limit(algo, make_limiter):
    lim = make_limiter(algo, limit=5, window=10)
    results = [lim.check("k").allowed for _ in range(20)]
    assert results[:5] == [True] * 5
    assert sum(results) == 5


@pytest.mark.parametrize("algo", ALGOS)
def test_remaining_counts_down(algo, make_limiter):
    lim = make_limiter(algo, limit=5, window=10)
    assert [lim.check("k").remaining for _ in range(5)] == [4, 3, 2, 1, 0]


@pytest.mark.parametrize("algo", ALGOS)
def test_retry_after_is_accurate(algo, make_limiter, clock):
    lim = make_limiter(algo, limit=5, window=10)
    for _ in range(5):
        lim.check("k")
    denied = lim.check("k")
    assert not denied.allowed and denied.retry_after > 0

    clock.advance(denied.retry_after * 0.5)          # too early -> still denied
    assert not lim.check("k").allowed
    clock.advance(denied.retry_after * 0.5 + 1e-6)   # at the hinted time -> admitted
    assert lim.check("k").allowed


@pytest.mark.parametrize("algo", ALGOS)
def test_keys_are_isolated(algo, make_limiter):
    lim = make_limiter(algo, limit=2, window=10)
    assert lim.check("a").allowed and lim.check("a").allowed
    assert not lim.check("a").allowed
    assert lim.check("b").allowed


@pytest.mark.parametrize("algo", ALGOS)
def test_peek_never_consumes(algo, make_limiter):
    lim = make_limiter(algo, limit=5, window=10)
    for _ in range(10):
        lim.peek("k")
    assert lim.check("k").remaining == 4


@pytest.mark.parametrize("algo", ALGOS)
def test_exactly_limit_admitted_under_concurrency(algo, make_limiter):
    """16 threads x 200 attempts against a limit of 100 must admit exactly 100."""
    lim = make_limiter(algo, limit=100, window=60)   # clock frozen: no refill
    admitted = []

    def worker():
        n = 0
        for _ in range(200):
            if lim.check("shared").allowed:
                n += 1
        admitted.append(n)

    threads = [threading.Thread(target=worker) for _ in range(16)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sum(admitted) == 100


# ---- the reason sliding windows exist -------------------------------------
def _burst_across_boundary(algo, make_limiter, clock):
    lim = make_limiter(algo, limit=5, window=10)
    clock.set(9.9)
    first = sum(lim.check("k").allowed for _ in range(5))
    clock.set(10.0)                                   # 0.1s later, new fixed window
    second = sum(lim.check("k").allowed for _ in range(5))
    return first + second


@pytest.mark.parametrize("algo", [a for a in ALGOS if a != "fixed_window"])
def test_no_boundary_burst(algo, make_limiter, clock):
    assert _burst_across_boundary(algo, make_limiter, clock) <= 5


def test_fixed_window_boundary_burst_is_a_known_weakness(make_limiter, clock):
    # documents the flaw: 2x the limit admitted within 0.1 seconds
    assert _burst_across_boundary("fixed_window", make_limiter, clock) == 10


# ---- memory hygiene ---------------------------------------------------------
@pytest.mark.parametrize("algo", ALGOS)
def test_purge_drops_idle_keys(algo, make_memory_limiter, clock):
    lim = make_memory_limiter(algo, limit=5, window=10)
    for k in ("a", "b", "c"):
        lim.check(k)
    assert len(lim) == 3
    clock.advance(1000)
    lim.purge()
    assert len(lim) == 0


@pytest.mark.parametrize("algo", ALGOS)
def test_purge_keeps_active_keys_and_state(algo, make_memory_limiter, clock):
    lim = make_memory_limiter(algo, limit=2, window=10)
    lim.check("busy"); lim.check("busy")
    lim.purge()                                        # nothing idle yet
    assert not lim.check("busy").allowed


@pytest.mark.parametrize("algo", ALGOS)
def test_automatic_purge_runs_periodically(algo, make_memory_limiter, clock):
    lim = make_memory_limiter(algo, limit=5, window=10)
    lim.PURGE_EVERY = 10
    for i in range(5):
        lim.check(f"old{i}")
    clock.advance(1000)
    for _ in range(10):
        lim.check("new")
    assert len(lim) == 1


def test_unknown_algorithm_and_bad_config():
    with pytest.raises(ValueError):
        build_limiter("nope", 5, 10)
    with pytest.raises(ValueError):
        build_limiter("nope", 5, 10, redis=object())
    with pytest.raises(ValueError):
        build_limiter("token_bucket", 0, 10)
    with pytest.raises(ValueError):
        build_limiter("token_bucket", 5, 0)


def test_token_bucket_refills_gradually_and_caps_at_capacity(make_limiter, clock):
    lim = make_limiter("token_bucket", limit=5, window=5)   # 1 token/sec
    for _ in range(5):
        lim.check("k")
    assert not lim.check("k").allowed
    clock.advance(2.0)
    assert lim.check("k").allowed and lim.check("k").allowed
    assert not lim.check("k").allowed
    clock.advance(1000)
    assert lim.peek("k").remaining == 5                     # capped, not 1000
