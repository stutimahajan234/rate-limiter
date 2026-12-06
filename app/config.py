import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Tier:
    limit: int       # requests allowed per window (token bucket: capacity)
    window: float    # seconds (token bucket refill rate = limit / window)


TIERS = {
    "free": Tier(limit=5, window=5.0),        # 1 request/sec sustained, burst of 5
    "premium": Tier(limit=20, window=4.0),    # 5 requests/sec sustained, burst of 20
}
API_KEY_TIERS = {"premium_user": "premium", "free_user": "free"}
DEFAULT_TIER = "free"

ALGORITHM = os.getenv("RATE_LIMIT_ALGORITHM", "token_bucket")
LOG_BUFFER_SIZE = 1000
