import hmac
import math
import threading
import time
from collections import deque
from datetime import datetime, timezone

import redis
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response

from . import config
from .client_ip import client_ip
from .limiters import Clock, Decision, ResilientLimiter, build_limiter
from .metrics import (CHECK_SECONDS, DEGRADED_DECISIONS, REDIS_FAILURES, REQUESTS,
                      render_metrics)


def create_app(algorithm: str | None = None, clock: Clock | None = None,
               redis_client=None, failure_mode: str | None = None) -> FastAPI:
    """Build the app. Uses Redis when a client is given or REDIS_URL is set."""
    algorithm = algorithm or config.ALGORITHM
    mode = failure_mode or config.REDIS_FAILURE_MODE
    ip_limit, ip_window = config.IP_LIMIT, config.IP_WINDOW
    trusted_hops = config.TRUSTED_PROXY_HOPS
    admin_token = config.ADMIN_TOKEN
    if redis_client is None and config.REDIS_URL:
        redis_client = redis.Redis.from_url(
            config.REDIS_URL,
            socket_timeout=config.REDIS_TIMEOUT,
            socket_connect_timeout=config.REDIS_TIMEOUT,
        )
    backend = "redis" if redis_client is not None else "memory"
    app = FastAPI(title="Rate Limiter / API Gateway", version="2.2.0")

    def on_event(event: str) -> None:
        (REDIS_FAILURES if event == "failure" else DEGRADED_DECISIONS).inc()

    def make_limiter(name: str, tier: config.Tier):
        if redis_client is None:
            return build_limiter(algorithm, tier.limit, tier.window, clock or time.monotonic)
        primary = build_limiter(
            algorithm, tier.limit, tier.window, clock, redis=redis_client,
            prefix=f"{config.REDIS_PREFIX}:{algorithm}:{name}",
        )
        fallback = (build_limiter(algorithm, tier.limit, tier.window)
                    if mode == "local" else None)
        return ResilientLimiter(primary, mode, fallback, cooldown=config.REDIS_COOLDOWN,
                                on_event=on_event)

    # one limiter per tier; each keeps (or shares, via Redis) per-key state
    limiters = {name: make_limiter(name, tier) for name, tier in config.TIERS.items()}
    # "_ip" can never collide with a tier name (tier names start with a letter/digit)
    ip_limiter = (make_limiter("_ip", config.Tier(ip_limit, ip_window))
                  if ip_limit > 0 else None)
    app.state.limiters = limiters
    app.state.ip_limiter = ip_limiter

    check_seconds = CHECK_SECONDS.labels(backend, algorithm)

    def timed_check(limiter, key: str) -> Decision:
        start = time.perf_counter()
        try:
            return limiter.check(key)
        finally:
            check_seconds.observe(time.perf_counter() - start)

    request_log: deque = deque(maxlen=config.LOG_BUFFER_SIZE)   # bounded
    totals = {"allowed": 0, "rejected": 0, "unauthorized": 0}
    totals_lock = threading.Lock()

    def tier_of(api_key: str) -> str | None:
        return config.API_KEY_TIERS.get(api_key)

    def unauthorized() -> HTTPException:
        with totals_lock:
            totals["unauthorized"] += 1
        REQUESTS.labels("none", "unauthorized").inc()
        # Unknown keys never reach a key limiter, so they cannot create key state.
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

    def ip_guard(request: Request) -> None:
        """Per-IP limit, checked before the API key so bad-key floods are throttled."""
        if ip_limiter is None:
            return
        decision = timed_check(ip_limiter, client_ip(request, trusted_hops))
        if not decision.allowed:
            REQUESTS.labels("none", "ip_limited").inc()
            headers = rate_limit_headers(decision)
            headers["X-RateLimit-Scope"] = "ip"
            raise HTTPException(status_code=429, detail="Too many requests from this IP",
                                headers=headers)

    def require_admin(authorization: str | None = Header(default=None)) -> None:
        if admin_token is None:
            return
        expected = f"Bearer {admin_token}"
        if authorization is None or not hmac.compare_digest(authorization, expected):
            raise HTTPException(status_code=401, detail="Admin token required",
                                headers={"WWW-Authenticate": "Bearer"})

    @app.get("/protected", dependencies=[Depends(ip_guard)])
    def protected(response: Response, x_api_key: str = Header(...)):
        tier = tier_of(x_api_key)
        if tier is None:
            raise unauthorized()
        decision = timed_check(limiters[tier], x_api_key)
        record(x_api_key, decision.allowed)
        REQUESTS.labels(tier, "allowed" if decision.allowed else "rejected").inc()
        headers = rate_limit_headers(decision)
        headers["X-RateLimit-Scope"] = "key"
        if not decision.allowed:
            raise HTTPException(status_code=429, detail="Rate limit exceeded", headers=headers)
        response.headers.update(headers)
        return {"message": "Request successful", "remaining": decision.remaining}

    @app.get("/status/{api_key}", dependencies=[Depends(ip_guard)])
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

    @app.get("/logs", dependencies=[Depends(require_admin)])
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

    @app.get("/metrics", dependencies=[Depends(require_admin)])
    def metrics():
        body, content_type = render_metrics()
        return Response(content=body, media_type=content_type)

    @app.get("/whoami")
    def whoami(request: Request):
        """Shows the IP the per-IP limiter would use: handy for setting TRUSTED_PROXY_HOPS."""
        return {
            "client_ip": client_ip(request, trusted_hops),
            "socket_peer": request.client.host if request.client else None,
            "x_forwarded_for": request.headers.get("x-forwarded-for"),
            "trusted_proxy_hops": trusted_hops,
        }

    @app.get("/health")
    def health():
        every = list(limiters.values()) + ([ip_limiter] if ip_limiter is not None else [])
        degraded = any(getattr(lim, "degraded", False) for lim in every)
        body = {"status": "degraded" if degraded else "ok",
                "algorithm": algorithm, "backend": backend}
        if backend == "redis":
            body["failure_mode"] = mode
        return body

    return app


app = create_app()
