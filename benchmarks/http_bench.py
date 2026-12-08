"""End-to-end HTTP benchmark using wrk (sudo apt install wrk).

Starts the real server (serve.py: uvicorn with N workers) and measures:

  1. /health                      no limiter in the path        (baseline)
  2. /protected, in-memory        allowed path
  3. /protected, Redis            allowed path
  4. /protected, Redis, 429 path  a key that is almost always rejected

(2) minus (1) is the cost the limiter adds to a request. It includes request
logging, header building and metrics, not only the limiter check itself.

    python benchmarks/http_bench.py                       # 4 workers, 10 s per scenario
    python benchmarks/http_bench.py --workers 2 --duration 15 --connections 128
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
import uuid

import redis

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")


def to_ms(text: str) -> float:
    value, unit = re.match(r"([\d.]+)(us|ms|s|m)", text).groups()
    return float(value) * {"us": 0.001, "ms": 1.0, "s": 1000.0, "m": 60000.0}[unit]


def parse_wrk(out: str) -> dict:
    """Parse `wrk --latency` output.

    Patterns are anchored to the start of a line: the stats lines end in values like
    '71.50%', which an unanchored r"50%" would match by accident.
    """
    def pct(n):
        m = re.search(rf"^\s*{n}%\s+(\d[\d.]*(?:us|ms|s|m))\s*$", out, re.M)
        if not m:
            raise ValueError(f"could not find the {n}% latency in wrk output:\n{out}")
        return to_ms(m.group(1))

    total = int(re.search(r"(\d+) requests in", out).group(1))
    non2xx = re.search(r"Non-2xx or 3xx responses: (\d+)", out)
    return {
        "rps": float(re.search(r"Requests/sec:\s+([\d.]+)", out).group(1)),
        "p50": pct(50),
        "p99": pct(99),
        "non2xx_pct": 100.0 * int(non2xx.group(1)) / total if non2xx else 0.0,
    }


def run_wrk(url, key, args):
    cmd = ["wrk", f"-t{args.threads}", f"-c{args.connections}", f"-d{args.duration}s",
           "--latency", "-H", f"x-api-key: {key}", url]
    return parse_wrk(subprocess.run(cmd, capture_output=True, text=True, check=True).stdout)


def start_server(args, extra_env):
    env = {**os.environ,
           "IP_LIMIT": "0",                                  # one client IP: switch the IP limit off
           "TIERS": "bench:1000000:1",                       # effectively unlimited tier
           "API_KEYS": "bench_key:bench",
           "RATE_LIMIT_ALGORITHM": args.algorithm,
           **extra_env}
    env.pop("PROMETHEUS_MULTIPROC_DIR", None)
    proc = subprocess.Popen(
        [sys.executable, os.path.join(ROOT, "serve.py"), "--port", str(args.port),
         "--workers", str(args.workers), "--log-level", "warning"],
        cwd=ROOT, env=env)
    for _ in range(60):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{args.port}/health", timeout=1)
            return proc
        except Exception:
            time.sleep(0.5)
    proc.terminate()
    raise RuntimeError("server did not start")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--threads", type=int, default=2)
    ap.add_argument("--connections", type=int, default=64)
    ap.add_argument("--duration", type=int, default=10)
    ap.add_argument("--port", type=int, default=8791)
    ap.add_argument("--algorithm", default="token_bucket")
    ap.add_argument("--redis-url", default=os.getenv("REDIS_URL", "redis://localhost:6379/0"))
    args = ap.parse_args()

    if not shutil.which("wrk"):
        sys.exit("wrk not found: sudo apt install wrk")
    try:
        redis.Redis.from_url(args.redis_url).ping()
        have_redis = True
    except redis.RedisError:
        have_redis = False
        print(f"(Redis not reachable at {args.redis_url}; skipping Redis scenarios)")

    scenarios = [("baseline: /health (no limiter)", {}, "/health", "bench_key"),
                 ("/protected, in-memory", {}, "/protected", "bench_key")]
    if have_redis:
        redis_env = {"REDIS_URL": args.redis_url, "REDIS_PREFIX": f"bench:{uuid.uuid4().hex[:8]}"}
        scenarios += [("/protected, Redis", redis_env, "/protected", "bench_key"),
                      ("/protected, Redis, rejected (429) path", redis_env, "/protected", "free_user")]

    print(f"\nwrk: {args.threads} threads, {args.connections} connections, {args.duration}s each; "
          f"server: {args.workers} uvicorn workers, algorithm={args.algorithm}\n")
    print("| scenario | req/s | p50 (ms) | p99 (ms) | non-2xx |")
    print("|---|---:|---:|---:|---:|")
    for label, extra_env, path, key in scenarios:
        proc = start_server(args, extra_env)
        try:
            r = run_wrk(f"http://127.0.0.1:{args.port}{path}", key, args)
        finally:
            proc.terminate()
            proc.wait(timeout=15)
            time.sleep(1)
        print(f"| {label} | {r['rps']:,.0f} | {r['p50']:.2f} | {r['p99']:.2f} | {r['non2xx_pct']:.0f}% |")
        sys.stdout.flush()

    if have_redis:
        client = redis.Redis.from_url(args.redis_url)
        keys = list(client.scan_iter(match="bench:*", count=1000))
        if keys:
            client.delete(*keys)


if __name__ == "__main__":
    main()
