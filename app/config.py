import os
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Tier:
    limit: int       # requests allowed per window (token bucket: capacity)
    window: float    # seconds (token bucket refill rate = limit / window)


TIER_NAME_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}")


def parse_tiers(raw: str) -> dict[str, Tier]:
    """Parse 'name:limit:window,name2:limit:window' (adds to / overrides defaults)."""
    tiers: dict[str, Tier] = {}
    for part in (p.strip() for p in raw.split(",")):
        if not part:
            continue
        try:
            name, limit, window = part.split(":")
            tier = Tier(limit=int(limit), window=float(window))
        except ValueError:
            raise ValueError(f"bad tier spec {part!r}; expected name:limit:window") from None
        if not TIER_NAME_PATTERN.fullmatch(name):
            raise ValueError(f"invalid tier name: {name!r}")
        if tier.limit < 1 or tier.window <= 0:
            raise ValueError(f"tier {name!r}: limit must be >= 1 and window > 0")
        tiers[name] = tier
    return tiers


TIERS = {
    "free": Tier(limit=5, window=5.0),        # 1 request/sec sustained, burst of 5
    "premium": Tier(limit=20, window=4.0),    # 5 requests/sec sustained, burst of 20
    **parse_tiers(os.getenv("TIERS", "")),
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

# Per-IP limit applied BEFORE authentication, so floods of bad keys are throttled too.
IP_LIMIT = int(os.getenv("IP_LIMIT", "120"))          # requests per window; 0 disables
IP_WINDOW = float(os.getenv("IP_WINDOW", "60"))       # seconds
TRUSTED_PROXY_HOPS = int(os.getenv("TRUSTED_PROXY_HOPS", "0"))

# If set, /logs and /metrics require "Authorization: Bearer <token>".
ADMIN_TOKEN = os.getenv("ADMIN_TOKEN")
