import math
import threading
import time
from collections import deque
from datetime import datetime, timezone

from fastapi import FastAPI, Header, HTTPException, Query, Response

from . import config
from .limiters import Clock, Decision, build_limiter


def create_app(algorithm: str | None = None, clock: Clock = time.monotonic) -> FastAPI:
    algorithm = algorithm or config.ALGORITHM
    app = FastAPI(title="Rate Limiter / API Gateway", version="2.0.0")

    # one limiter per tier; each limiter keeps its own per-key state
    limiters = {
        name: build_limiter(algorithm, tier.limit, tier.window, clock)
        for name, tier in config.TIERS.items()
    }
    app.state.limiters = limiters

    request_log: deque = deque(maxlen=config.LOG_BUFFER_SIZE)   # bounded
    totals = {"allowed": 0, "rejected": 0}
    totals_lock = threading.Lock()

    def tier_for(api_key: str) -> str:
        return config.API_KEY_TIERS.get(api_key, config.DEFAULT_TIER)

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
        decision = limiters[tier_for(x_api_key)].check(x_api_key)
        record(x_api_key, decision.allowed)
        headers = rate_limit_headers(decision)
        if not decision.allowed:
            raise HTTPException(status_code=429, detail="Rate limit exceeded", headers=headers)
        response.headers.update(headers)
        return {"message": "Request successful", "remaining": decision.remaining}

    @app.get("/status/{api_key}")
    def get_status(api_key: str):
        tier_name = tier_for(api_key)
        decision = limiters[tier_name].peek(api_key)      # peek: never consumes
        return {
            "api_key": api_key,
            "algorithm": algorithm,
            "tier": tier_name,
            "limit": decision.limit,
            "window_seconds": config.TIERS[tier_name].window,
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
            "logs": list(request_log)[-limit:],
        }

    @app.get("/health")
    def health():
        return {"status": "ok", "algorithm": algorithm}

    return app


app = create_app()
