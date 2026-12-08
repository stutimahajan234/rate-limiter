import os
import socket
import sys

from uvicorn.config import Config

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


def test_listening_socket_has_tcp_nodelay(monkeypatch):
    monkeypatch.setattr(Config, "bind_socket", Config.bind_socket)   # restore after the test
    import serve
    serve.enable_nodelay()
    sock = Config("main:app", host="127.0.0.1", port=0).bind_socket()
    try:
        assert sock.getsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY) == 1
    finally:
        sock.close()
