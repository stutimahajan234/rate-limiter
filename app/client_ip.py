"""Work out which IP to rate-limit.

X-Forwarded-For is client-controlled until a trusted proxy appends to it, so it
must not be believed blindly. Each trusted proxy appends the address of the peer
that connected to it; with N trusted proxies in front of the app, the real
client is the Nth entry from the RIGHT. Anything further left was supplied by
the client and is ignored, so rotating a fake leftmost value cannot evade a limit.

trusted_hops = 0 (default): ignore the header, use the socket peer. Behind a
reverse proxy that makes every user look like the proxy, so set it correctly there
(GET /whoami shows what the app sees).
"""
from fastapi import Request


def client_ip(request: Request, trusted_hops: int) -> str:
    peer = request.client.host if request.client else "unknown"
    if trusted_hops <= 0:
        return peer
    header = request.headers.get("x-forwarded-for", "")
    parts = [p.strip() for p in header.split(",") if p.strip()]
    if len(parts) < trusted_hops:
        return peer           # chain shorter than expected: don't trust it
    return parts[-trusted_hops]
