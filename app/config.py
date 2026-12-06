import os
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Tier:
    limit: int       # requests allowed per window (token bucket: capacity)
    window: float    # seconds (token bucket refill rate = limit / window)


TIERS = {
    "free": Tier(limit=5, window=5.0),        # 1 request/sec sustained, burst of 5
    "premium": Tier(limit=20, window=4.0),    # 5 requests/sec sustained, burst of 20
}
DEFAULT_TIER = "free"

# Only registered keys are accepted, so arbitrary strings cannot create
# limiter state. Format: only letters, digits, '_' and '-', up to 64 chars.
API_KEY_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,64}")


def parse_api_keys(raw: str) -> dict[str, str]:
    """Parse 'key1:premium,key2' (tier optional, defaults to DEFAULT_TIER)."""
    keys: dict[str, str] = {}
    for part in (p.strip() for p in raw.split(",")):
        if not part:
            continue
        key, _, tier = part.partition(":")
        tier = tier or DEFAULT_TIER
        if not API_KEY_PATTERN.fullmatch(key):
            raise ValueError(f"invalid API key format: {key!r}")
        if tier not in TIERS:
            raise ValueError(f"unknown tier {tier!r} for key {key!r}")
        keys[key] = tier
    return keys


API_KEY_TIERS = {
    "premium_user": "premium",     # demo keys
    "free_user": "free",
    **parse_api_keys(os.getenv("API_KEYS", "")),
}

ALGORITHM = os.getenv("RATE_LIMIT_ALGORITHM", "token_bucket")
LOG_BUFFER_SIZE = 1000

# Redis backend (optional). Unset REDIS_URL -> in-memory limiters.
REDIS_URL = os.getenv("REDIS_URL")
REDIS_PREFIX = os.getenv("REDIS_PREFIX", "rl")
REDIS_TIMEOUT = float(os.getenv("REDIS_TIMEOUT", "0.25"))        # seconds
REDIS_FAILURE_MODE = os.getenv("REDIS_FAILURE_MODE", "local")    # open | closed | local
REDIS_COOLDOWN = float(os.getenv("REDIS_COOLDOWN", "5"))         # seconds
