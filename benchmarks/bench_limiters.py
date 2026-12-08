"""Micro-benchmark: cost of one limiter check, per backend and algorithm.

Single thread, one process, many keys, "allowed" path (limits are huge).
The Redis numbers include a real network round trip to your Redis.

    python benchmarks/bench_limiters.py                    # 20,000 checks each
    python benchmarks/bench_limiters.py --n 50000 --redis-url redis://localhost:6379/0
"""
import argparse
import os
import sys
import time
import uuid

import redis

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app.limiters import ALGORITHMS, build_limiter  # noqa: E402


def bench(limiter, n: int, keys: int):
    names = [f"k{i}" for i in range(keys)]
    for i in range(min(2000, n // 5)):                    # warm-up (also loads Lua scripts)
        limiter.check(names[i % keys])
    samples = []
    start = time.perf_counter()
    for i in range(n):
        t0 = time.perf_counter_ns()
        limiter.check(names[i % keys])
        samples.append(time.perf_counter_ns() - t0)
    elapsed = time.perf_counter() - start
    samples.sort()
    return n / elapsed, samples[n // 2] / 1000, samples[int(n * 0.99)] / 1000


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=20000)
    ap.add_argument("--keys", type=int, default=1000)
    ap.add_argument("--redis-url", default=os.getenv("REDIS_URL", "redis://localhost:6379/0"))
    args = ap.parse_args()

    client = redis.Redis.from_url(args.redis_url)
    try:
        client.ping()
    except redis.RedisError:
        print(f"(Redis not reachable at {args.redis_url}; skipping Redis rows)\n")
        client = None
    prefix = f"bench:{uuid.uuid4().hex}"

    print(f"{args.n} checks per row, {args.keys} keys, single thread\n")
    print("| backend | algorithm | checks/sec | p50 (us) | p99 (us) |")
    print("|---|---|---:|---:|---:|")
    for backend in ("memory", "redis"):
        if backend == "redis" and client is None:
            continue
        for name in sorted(ALGORITHMS):
            if backend == "memory":
                lim = build_limiter(name, 1_000_000, 1.0)
            else:
                lim = build_limiter(name, 1_000_000, 1.0, redis=client, prefix=f"{prefix}:{name}")
            ops, p50, p99 = bench(lim, args.n, args.keys)
            print(f"| {backend} | {name} | {ops:,.0f} | {p50:,.1f} | {p99:,.1f} |")

    if client is not None:
        keys = list(client.scan_iter(match=f"{prefix}:*", count=1000))
        for i in range(0, len(keys), 500):
            client.delete(*keys[i:i + 500])


if __name__ == "__main__":
    main()
