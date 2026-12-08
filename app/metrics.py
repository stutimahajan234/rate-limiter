"""Prometheus metrics.

Labels are deliberately low-cardinality (tier / decision / backend / algorithm).
API keys and IPs are NEVER used as labels: one time series per key would let
any client blow up the metrics store.

Multi-worker note: each uvicorn worker is its own process, so a scrape would hit
a random worker and see only its counters. Set PROMETHEUS_MULTIPROC_DIR (the
Dockerfile does) and /metrics aggregates across all workers.
"""
import os

from prometheus_client import (CONTENT_TYPE_LATEST, REGISTRY, CollectorRegistry,
                               Counter, Histogram, generate_latest, multiprocess)

REQUESTS = Counter(
    "ratelimiter_requests_total",
    "Requests by tier and outcome (allowed, rejected, ip_limited, unauthorized).",
    ["tier", "decision"],
)
CHECK_SECONDS = Histogram(
    "ratelimiter_check_seconds",
    "Latency of one limiter check (includes the Redis round trip when enabled).",
    ["backend", "algorithm"],
    buckets=(5e-5, 1e-4, 2.5e-4, 5e-4, 1e-3, 2.5e-3, 5e-3, 1e-2, 2.5e-2, 5e-2, 0.1, 0.25),
)
REDIS_FAILURES = Counter(
    "ratelimiter_redis_failures_total",
    "Redis calls that failed and tripped the circuit breaker.",
)
DEGRADED_DECISIONS = Counter(
    "ratelimiter_degraded_decisions_total",
    "Decisions served by the failure policy instead of Redis.",
)


def render_metrics() -> tuple[bytes, str]:
    if os.getenv("PROMETHEUS_MULTIPROC_DIR"):
        registry = CollectorRegistry()
        multiprocess.MultiProcessCollector(registry)
    else:
        registry = REGISTRY
    return generate_latest(registry), CONTENT_TYPE_LATEST
