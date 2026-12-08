# Rate Limiter / API Gateway

[![CI](https://github.com/stutimahajan234/rate-limiter/actions/workflows/ci.yml/badge.svg)](https://github.com/stutimahajan234/rate-limiter/actions)

A FastAPI service that protects an endpoint with a **pluggable, thread-safe rate limiter**: four algorithms behind one interface, per-API-key tiers, a per-IP limit, standard rate-limit headers, Prometheus metrics, and an optional **Redis backend** whose atomic Lua scripts keep the limit correct across workers and instances.

**Live demo:** https://rate-limiter-hsd7.onrender.com/docs

## Algorithms

Select one with `RATE_LIMIT_ALGORITHM` (default `token_bucket`). Each exists as an in-memory class and as a Redis Lua script with identical behaviour.

| Algorithm | State / key | Boundary burst? | Notes |
|---|---|---|---|
| `token_bucket` | O(1) | No | Allows bursts up to capacity, enforces the average rate. |
| `fixed_window` | O(1) | **Yes (up to 2x)** | Cheapest; the flaw is demonstrated in the tests. |
| `sliding_window_log` | O(limit) | No | Exact, but stores a timestamp per request. |
| `sliding_window_counter` | O(1) | No | Weighted sum of two windows; an approximation. |

All implement `check(key)` (consume) and `peek(key)` (inspect only) and return a `Decision(allowed, limit, remaining, retry_after, reset_after)`.

## Distributed mode (Redis)

Set `REDIS_URL` and every limiter switches to Redis. Without it, the app uses in-process memory.

**Why it matters.** With in-memory state each worker process counts separately. Measured locally with 60 simultaneous requests against a limit of 5, on 4 uvicorn workers:

| Backend | Requests admitted |
|---|---|
| in-memory | **20** (5 per worker) |
| Redis | **5** |

**Why Lua.** A check is read, decide, write. Done from Python as GET then SET, two instances can both read "1 token left" and both admit. `examples/naive_vs_atomic.py` shows it: 2 instances, 16 threads, limit 100. The naive version admitted roughly 850 to 900 requests in my runs; the Lua version admitted exactly 100 every time. Redis runs each script atomically, so no other command interleaves.

**Design notes**
- Time comes from Redis (`TIME`) by default, so instances agree on "now" regardless of local clock skew. Tests inject a clock instead.
- Keys expire via `PEXPIRE`, so idle state cleans itself up. Keys are namespaced by algorithm and tier.
- **Failure handling** (`REDIS_FAILURE_MODE`): if Redis is unreachable the app stays up.
  - `local` (default): per-process in-memory fallback, approximate but still protective
  - `open`: admit everything
  - `closed`: reject everything

  A small circuit breaker skips Redis for `REDIS_COOLDOWN` seconds after a failure, so requests don't each wait for a timeout. `/health` reports `degraded` meanwhile.

## Per-IP limit

Every request to `/protected` and `/status/*` is first checked against a per-IP limit (`IP_LIMIT` requests per `IP_WINDOW` seconds, default 120 per 60 s), **before** the API key is looked at. Floods of invalid keys are therefore throttled instead of being free. Set `IP_LIMIT=0` to disable.

**Behind a reverse proxy** the socket peer is the proxy, not the user, so every user would share one budget. Set `TRUSTED_PROXY_HOPS=N` to the number of trusted proxies in front of the app. The client is then taken as the Nth entry from the right of `X-Forwarded-For`; entries further left are client-controlled and ignored, so forging the header cannot evade the limit. `GET /whoami` shows the IP the limiter sees, which is how to find the right N for your host.

**Turn off uvicorn's own proxy-header handling.** `serve.py` does this for you. With plain `uvicorn`, pass `--no-proxy-headers`. Reason: when uvicorn is told to trust all proxies (`FORWARDED_ALLOW_IPS=*`, common on PaaS hosts) it replaces the client address with the *leftmost* `X-Forwarded-For` entry, which a client can forge, and that would let anyone rotate their way around the per-IP limit. To check a deployment: `curl -H "X-Forwarded-For: 1.2.3.4" <url>/whoami` must not report `1.2.3.4`.

## Observability

`GET /metrics` serves Prometheus metrics:

| Metric | Labels | Meaning |
|---|---|---|
| `ratelimiter_requests_total` | `tier`, `decision` | `allowed`, `rejected`, `ip_limited`, `unauthorized` |
| `ratelimiter_check_seconds` | `backend`, `algorithm` | histogram of one limiter check (includes the Redis round trip) |
| `ratelimiter_redis_failures_total` | | failed Redis calls that tripped the breaker |
| `ratelimiter_degraded_decisions_total` | | decisions served by the failure policy |

Labels are low-cardinality on purpose: API keys and IPs are never labels. Metrics are aggregated across uvicorn workers (`PROMETHEUS_MULTIPROC_DIR`, set in the Dockerfile). Set `ADMIN_TOKEN` to require `Authorization: Bearer <token>` on `/metrics` and `/logs`.

`docker compose up` also starts Prometheus on http://localhost:9090. Useful queries:

```
sum(rate(ratelimiter_requests_total[1m])) by (decision)                       # traffic and rejections
histogram_quantile(0.99, sum(rate(ratelimiter_check_seconds_bucket[1m])) by (le))   # p99 check latency
rate(ratelimiter_redis_failures_total[5m])                                    # Redis trouble
```

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `RATE_LIMIT_ALGORITHM` | `token_bucket` | one of the four algorithms |
| `TIERS` | built-in `free`, `premium` | extra or overriding tiers: `name:limit:window_seconds,...` |
| `API_KEYS` | unset | extra keys: `abc123:premium,def456` (tier optional) |
| `IP_LIMIT` / `IP_WINDOW` | `120` / `60` | per-IP limit (`0` disables) |
| `TRUSTED_PROXY_HOPS` | `0` | trusted proxies in front of the app (see above) |
| `ADMIN_TOKEN` | unset | bearer token for `/logs` and `/metrics` |
| `REDIS_URL` | unset | enables the Redis backend, e.g. `redis://localhost:6379/0` |
| `REDIS_FAILURE_MODE` | `local` | `local`, `open` or `closed` |
| `REDIS_TIMEOUT` / `REDIS_COOLDOWN` | `0.25` / `5` | socket timeout; seconds to skip Redis after a failure |
| `REDIS_PREFIX` | `rl` | key prefix |

Only registered API keys are accepted (`free_user` and `premium_user` are built-in demo keys). Unknown or malformed keys get `401` and never create limiter state.

## Endpoints

| Endpoint | Method | Description |
|---|---|---|
| `/protected` | GET | Requires `x-api-key`. `200` if allowed; `429` with `Retry-After` if limited (`X-RateLimit-Scope` says `key` or `ip`); `401` for an unknown key. |
| `/status/{api_key}` | GET | Remaining quota for a key, without consuming any. |
| `/logs?limit=N` | GET | Totals plus the most recent N log entries. |
| `/metrics` | GET | Prometheus metrics. |
| `/whoami` | GET | The IP the per-IP limiter would use for you. |
| `/health` | GET | Status (`ok` or `degraded`), algorithm and backend. |

## Run it

```bash
python3 -m venv venv && source venv/bin/activate
pip install -r requirements-dev.txt

uvicorn main:app --reload                                    # in-memory
REDIS_URL=redis://localhost:6379/0 uvicorn main:app          # Redis backend
RATE_LIMIT_ALGORITHM=sliding_window_counter uvicorn main:app # another algorithm

python serve.py --workers 4                                  # several workers (see note below)
docker compose up --build                                    # API (4 workers) + Redis + Prometheus
```

> **Several workers on Python 3.14:** plain `uvicorn main:app --workers 4` can add ~40 ms to every response (Nagle's algorithm on the shared listening socket). Use `python serve.py --workers 4`, which enables `TCP_NODELAY`; with one worker plain `uvicorn` is fine.

```bash
# fire 12 requests at once; with a limit of 5 expect about 5x 200 and 7x 429
seq 1 12 | xargs -P 12 -I{} curl -s -o /dev/null -w "%{http_code}\n" -H "x-api-key: free_user" localhost:8000/protected | sort | uniq -c
```

## Tests

```bash
sudo service redis-server start      # Redis tests skip themselves if no server is reachable
pytest -q
```

- The same contract tests run on **both backends**: burst limits, `retry_after` accuracy, key isolation, peek not consuming, exact admission under 16 concurrent threads, no boundary burst.
- A **differential test** drives random traffic through the in-memory and Lua implementations on a fake clock and asserts every decision, `remaining`, `retry_after` and `reset_after` agree.
- Two simulated app instances share one limit; Lua state expires via TTL; Redis outages are exercised for all three failure modes.
- Per-IP limiting (including forged `X-Forwarded-For`), metrics counters, the admin token and config parsing are covered.
- CI runs against a Redis service container with `REQUIRE_REDIS=1`, so the Redis tests cannot be silently skipped.

## Benchmarks

Two scripts, both reproducible on your machine:

```bash
python benchmarks/bench_limiters.py        # cost of one limiter check, per backend and algorithm
sudo apt install wrk
python benchmarks/http_bench.py            # req/s and p50/p99 through the real server (via serve.py)
```

`http_bench.py` compares `/health` (no limiter) with `/protected` on the in-memory and Redis backends, plus the rejected (429) path. The difference between `/health` and `/protected` is the cost the limiter adds per request, including request logging, headers and metrics. Numbers depend heavily on hardware, worker count and where Redis runs, so measure on your own machine and record the settings you used.

### Results

Setup: laptop with an Intel Core i7-13650HX (20 threads) and 16 GB RAM, plugged in, running WSL2 Ubuntu; Python 3.14; Redis 8.0.5 on localhost. `wrk` with 2 threads and 64 connections for 10 s per row; server is 4 uvicorn workers started with `serve.py`, token bucket, `IP_LIMIT=0`. Second of two consecutive runs; throughput agreed within 3% between them.

| scenario | req/s | p50 (ms) | p99 (ms) | throughput vs baseline |
|---|---:|---:|---:|---:|
| baseline: `/health` (no limiter) | 9,874 | 6.24 | 14.45 | |
| `/protected`, in-memory | 6,031 | 10.51 | 18.23 | -39% |
| `/protected`, Redis | 3,967 | 15.76 | 29.04 | -60% |
| `/protected`, Redis, rejected (429) path | 3,707 | 18.38 | 55.65 | -62% |

How to read it:
- With 64 connections the server is saturated, so p50 is mostly queueing (about connections divided by throughput), not the time one request takes. Use p99 and req/s from this table; for per-request cost use the micro-benchmark below.
- A single limiter check measured in isolation (`bench_limiters.py`, one thread) takes about 1.3 to 1.7 microseconds in-memory and about 0.18 to 0.22 ms through Redis, which is mostly the localhost round trip. The larger in-memory gap above therefore comes mainly from the rest of the endpoint (request log, headers, metrics), not from the algorithm.
- The Redis rows pay one network round trip per request, per worker thread. Redis here is on the same machine; a remote Redis adds its network latency to every request.
- Single machine, loopback traffic, and the load generator shares the CPU with the server: treat these as relative costs, not capacity planning figures.

## Project structure

```
app/
  main.py                      # app factory, routes, auth, per-IP guard
  config.py                    # tiers, API keys, IP and Redis settings
  client_ip.py                 # trusted-proxy aware client IP
  metrics.py                   # Prometheus metrics
  limiters/
    base.py                    # RateLimiter interface + Decision
    token_bucket.py, fixed_window.py, sliding_window_log.py, sliding_window_counter.py
    redis_limiters.py          # Lua-script versions of all four
    resilient.py               # failure policy + circuit breaker
tests/                         # pytest suite (both backends)
benchmarks/                    # limiter micro-benchmark, wrk HTTP benchmark
examples/naive_vs_atomic.py    # why the scripts are atomic
monitoring/prometheus.yml
Dockerfile, docker-compose.yml
main.py                        # shim so `uvicorn main:app` works
serve.py                       # launcher for multiple workers (TCP_NODELAY)
```

## Roadmap

- Per-route limits and a reverse-proxy mode
- Grafana dashboard on top of the Prometheus metrics
- Authentication and per-key management beyond the static registry
