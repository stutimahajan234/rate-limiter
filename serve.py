"""Run the API with uvicorn, with TCP_NODELAY enabled on the listening socket.

    python serve.py --workers 4 --port 8000

Why this exists: with `uvicorn --workers N` (N > 1) the listening socket is created in
the parent process and handed to the workers. On Python 3.14 the connections the workers
accept then run with Nagle's algorithm on, and every response is delayed ~40 ms by the
Nagle / delayed-ACK interaction (1 connection: ~23 req/s instead of ~2,700). Setting
TCP_NODELAY on the listening socket fixes it, because accepted connections inherit it on
Linux. With a single worker, or on Python 3.12, `uvicorn main:app` is already fine.
"""
import argparse
import socket

import uvicorn
from uvicorn.config import Config


def enable_nodelay() -> None:
    original = Config.bind_socket

    def bind_socket_nodelay(self):
        sock = original(self)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        return sock

    Config.bind_socket = bind_socket_nodelay


def run_kwargs(args) -> dict:
    return dict(
        host=args.host, port=args.port, workers=args.workers, log_level=args.log_level,
        # app/client_ip.py (TRUSTED_PROXY_HOPS, rightmost-N of X-Forwarded-For) is the only
        # proxy-header logic. uvicorn's own takes the LEFTMOST entry when it is told to trust
        # all proxies, and that entry is client-controlled, so it must stay off.
        proxy_headers=False,
    )


enable_nodelay()

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--log-level", default="info")
    uvicorn.run("main:app", **run_kwargs(ap.parse_args()))
