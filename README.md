# Rate Limiter / API Gateway

[![CI](https://github.com/stutimahajan234/rate-limiter/actions/workflows/ci.yml/badge.svg)](https://github.com/stutimahajan234/rate-limiter/actions)

A FastAPI service that protects an endpoint with a **pluggable, thread-safe rate limiter**: four algorithms behind one interface, per-API-key tiers, standard rate-limit headers, and a deterministic test suite.

**Live demo:** https://rate-limiter-hsd7.onrender.com/docs

## Algorithms

Select one with the `RATE_LIMIT_ALGORITHM` env var (default `token_bucket`).

| Algorithm | Memory / key | Boundary burst? | Notes |
|---|---|---|---|
| `token_bucket` | O(1) | No | Allows bursts up to capacity, enforces the average rate. Used by AWS API Gateway, Stripe. |
| `fixed_window` | O(1) | **Yes (up to 2x)** | Cheapest; the flaw is demonstrated in `tests/test_limiters.py`. |
| `sliding_window_log` | O(limit) | No | Exact, but stores a timestamp per request. |
| `sliding_window_counter` | O(1) | No | Weighted sum of two windows; an approximation. |

All four implement `check(key)` (consume) and `peek(key)` (inspect without consuming) and return a `Decision(allowed, limit, remaining, retry_after, reset_after)`.

## Engineering notes

- **Atomic check-and-consume.** Each limiter guards its state with a lock. The original unlocked token bucket could over-admit under concurrent threads (a stress test admitted 115 requests against a capacity of 100); the new test suite asserts exactly `limit` admissions across 16 threads x 200 attempts, for every algorithm.
- **Monotonic clock, injectable.** Uses `time.monotonic()` (immune to wall-clock jumps); tests drive a fake clock, so refill and window logic are tested deterministically with no sleeps.
- **Bounded memory.** Idle keys are purged periodically (a key with no state is equivalent to a fresh one), and the request log is a fixed-size ring buffer with exact running totals.
- **Standard headers.** `X-RateLimit-Limit`, `X-RateLimit-Remaining`, `X-RateLimit-Reset`, and `Retry-After` on 429 responses.

## Project structure

```
app/
  main.py                      # FastAPI app factory, routes, headers
  config.py                    # tiers, API-key mapping, algorithm selection
  limiters/
    base.py                    # RateLimiter interface + Decision
    token_bucket.py
    fixed_window.py
    sliding_window_log.py
    sliding_window_counter.py
tests/                         # pytest: algorithms, concurrency, API
main.py                        # shim so `uvicorn main:app` keeps working
```

## Endpoints

| Endpoint | Method | Description |
|---|---|---|
| `/protected` | GET | Requires `x-api-key`. `200` if allowed, `429` + `Retry-After` if limited. |
| `/status/{api_key}` | GET | Remaining quota for a key, without consuming any. |
| `/logs?limit=N` | GET | Totals plus the most recent N log entries. |
| `/health` | GET | Liveness + active algorithm. |

## Run locally

```bash
python3 -m venv venv && source venv/bin/activate
pip install -r requirements-dev.txt
uvicorn main:app --reload
RATE_LIMIT_ALGORITHM=sliding_window_counter uvicorn main:app --reload   # try another algorithm
pytest -q
```

```bash
for i in {1..7}; do curl -s -o /dev/null -w "%{http_code} " -H "x-api-key: free_user" localhost:8000/protected; done
```

## Limitations / roadmap

- State is in-process: it resets on restart and isn't shared across workers or instances. Next: Redis-backed limiters with atomic Lua scripts behind the same interface.
- API keys are not yet validated, and `/logs` is unauthenticated.
- Next: reverse-proxy mode, Prometheus metrics, Docker Compose, load-test benchmarks.
