"""Why each check runs as a Lua script: a naive read-modify-write over Redis
over-admits as soon as requests overlap.

Two Redis clients (= two app instances) fire concurrent requests at a limit of
100. The naive version does GET -> decide in Python -> SET; the atomic version
is this project's Lua token bucket.

    python examples/naive_vs_atomic.py        # needs Redis (REDIS_URL, default localhost db 15)
"""
import os
import sys
import threading
import uuid

import redis

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app.limiters import build_limiter  # noqa: E402

URL = os.getenv("REDIS_URL", "redis://localhost:6379/15")
LIMIT, THREADS, ATTEMPTS = 100, 16, 100


class NaiveBucket:
    """GET the counter, decide in Python, SET it back. Not atomic."""

    def __init__(self, client, key):
        self.r, self.key = client, key

    def check(self) -> bool:
        tokens = int(self.r.get(self.key))
        if tokens >= 1:
            self.r.set(self.key, tokens - 1)    # another instance may have changed it meanwhile
            return True
        return False


def hammer(checks) -> int:
    """16 threads spread over the given checkers; returns total requests admitted."""
    admitted = []

    def worker(check):
        admitted.append(sum(1 for _ in range(ATTEMPTS) if check()))

    threads = [threading.Thread(target=worker, args=(checks[i % len(checks)],))
               for i in range(THREADS)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return sum(admitted)


if __name__ == "__main__":
    prefix = f"demo:{uuid.uuid4().hex}"
    admin = redis.Redis.from_url(URL)
    clients = [redis.Redis.from_url(URL) for _ in range(2)]      # two "instances"

    admin.set(f"{prefix}:naive", LIMIT)
    naive = hammer([NaiveBucket(c, f"{prefix}:naive").check for c in clients])

    atomic_limiters = [
        build_limiter("token_bucket", LIMIT, 3600, redis=c, prefix=f"{prefix}:atomic")
        for c in clients
    ]
    atomic = hammer([(lambda lim=lim: lim.check("k").allowed) for lim in atomic_limiters])

    print(f"limit = {LIMIT}, {THREADS} threads x {ATTEMPTS} attempts, 2 instances")
    print(f"naive GET/SET : admitted {naive:4d}   (over by {naive - LIMIT})")
    print(f"Lua (atomic)  : admitted {atomic:4d}   (over by {atomic - LIMIT})")

    keys = list(admin.scan_iter(match=f"{prefix}:*"))
    if keys:
        admin.delete(*keys)
