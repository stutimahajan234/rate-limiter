import math
import threading
import time
from collections import deque
from datetime import datetime, timezone

import redis
from fastapi import FastAPI, Header, HTTPException, Query, Response

from . import config
from .limiters import Clock, Decision, ResilientLimiter, build_limiter


def create_app(algorithm: str | None = None, clock: Clock | None = None,
               redis_client=None, failure_mode: str | None = None) -> FastAPI:
    """Build the app. Uses Redis when a client is given or REDIS_URL is set."""
    algorithm = algorithm or config.ALGORITHM
    mode = failure_mode or config.REDIS_FAILURE_MODE
    if redis_client is None and config.REDIS_URL:
        redis_client = redis.Redis.from_url(
            config.REDIS_URL,
            socket_timeout=config.REDIS_TIMEOUT,
            socket_connect_timeout=config.REDIS_TIMEOUT,
        )
    backend = "redis" if redis_client is not None else "memory"
    app = FastAPI(title="Rate Limiter / API Gateway", version="2.1.0")

    def make_limiter(tier_name: str):
        tier = config.TIERS[tier_name]
        if redis_client is None:
            return build_limiter(algorithm, tier.limit, tier.window, clock or time.monotonic)
        primary = build_limiter(
            algorithm, tier.limit, tier.window, clock, redis=redis_client,
            prefix=f"{config.REDIS_PREFIX}:{algorithm}:{tier_name}",
        )
        fallback = (build_limiter(algorithm, tier.limit, tier.window)
                    if mode == "local" else None)
        return ResilientLimiter(primary, mode, fallback, cooldown=config.REDIS_COOLDOWN)

    # one limiter per tier; each keeps (or shares, via Redis) per-key state
    limiters = {name: make_limiter(name) for name in config.TIERS}
    app.state.limiters = limiters

    request_log: deque = deque(maxlen=config.LOG_BUFFER_SIZE)   # bounded
    totals = {"allowed": 0, "rejected": 0, "unauthorized": 0}
    totals_lock = threading.Lock()

    def tier_of(api_key: str) -> str | None:
        return config.API_KEY_TIERS.get(api_key)

    def unauthorized() -> HTTPException:
        with totals_lock:
            totals["unauthorized"] += 1
        # Unknown keys never reach a limiter, so they cannot create state.
        return HTTPException(status_code=401, detail="Invalid API key")

    def record(api_key: str, allowed: bool) -> None:
        request_log.append({
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "api_key": api_key,
            "status": "allowed" if allowed else "rejected",
        })
        with totals_lock:
            totals["allowed" if allowed else "rejected"] += 1

    def rate_limit_headers(d: Decision) -> dict[str, str]:
        headers = {
            "X-RateLimit-Limit": str(d.limit),
            "X-RateLimit-Remaining": str(d.remaining),
            "X-RateLimit-Reset": str(math.ceil(d.reset_after)),   # seconds until reset
        }
        if not d.allowed:
            headers["Retry-After"] = str(max(1, math.ceil(d.retry_after)))
        return headers

    @app.get("/protected")
    def protected(response: Response, x_api_key: str = Header(...)):
        tier = tier_of(x_api_key)
        if tier is None:
            raise unauthorized()
        decision = limiters[tier].check(x_api_key)
        record(x_api_key, decision.allowed)
        headers = rate_limit_headers(decision)
        if not decision.allowed:
            raise HTTPException(status_code=429, detail="Rate limit exceeded", headers=headers)
        response.headers.update(headers)
        return {"message": "Request successful", "remaining": decision.remaining}

    @app.get("/status/{api_key}")
    def get_status(api_key: str):
        tier = tier_of(api_key)
        if tier is None:
            raise HTTPException(status_code=404, detail="Unknown API key")
        decision = limiters[tier].peek(api_key)      # peek: never consumes
        return {
            "api_key": api_key,
            "algorithm": algorithm,
            "tier": tier,
            "limit": decision.limit,
            "window_seconds": config.TIERS[tier].window,
            "remaining": decision.remaining,
        }

    @app.get("/logs")
    def get_logs(limit: int = Query(100, ge=1, le=config.LOG_BUFFER_SIZE)):
        with totals_lock:
            counts = dict(totals)
        return {
            "total_requests": counts["allowed"] + counts["rejected"],
            "allowed": counts["allowed"],
            "rejected": counts["rejected"],
            "unauthorized": counts["unauthorized"],
            "logs": list(request_log)[-limit:],
        }

    @app.get("/health")
    def health():
        degraded = any(getattr(lim, "degraded", False) for lim in limiters.values())
        body = {"status": "degraded" if degraded else "ok",
                "algorithm": algorithm, "backend": backend}
        if backend == "redis":
            body["failure_mode"] = mode
        return body

    return app


app = create_app()
