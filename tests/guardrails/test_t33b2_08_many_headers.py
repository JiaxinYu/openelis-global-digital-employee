"""T33-B2-08: >100 request headers reach the sidecar auth endpoint -> clean 403 JSON (nginx auth_request would turn http.server's 431 into HTTP 500)."""
from __future__ import annotations

import json
import socket
import threading

from test_sidecar_guard import gw  # noqa: F401  (fixture reuse)


def raw(port, n_headers):
    s = socket.create_connection(("127.0.0.1", port), timeout=5)
    hdrs = "".join(f"X-Pad-{i}: v\r\n" for i in range(n_headers))
    s.sendall((f"GET /_acl/auth HTTP/1.1\r\nHost: x\r\nX-Original-URI: /api/OpenELIS-Global/rest/menu\r\nX-Original-Method: GET\r\nCookie: JSESSIONID=1\r\n{hdrs}\r\n").encode())
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = s.recv(4096)
        if not chunk:
            break
        data += chunk
    head, _, body = data.partition(b"\r\n\r\n")
    want = next((int(l.split(":", 1)[1]) for l in head.decode("latin-1").split("\r\n") if l.lower().startswith("content-length:")), 0)
    while len(body) < want:                                   # the body may arrive in a later segment than the header block
        chunk = s.recv(4096)
        if not chunk:
            break
        body += chunk
    s.close()
    return head.decode("latin-1"), body


def test_many_headers_is_403_not_5xx(gw):  # noqa: F811
    app, gc, killed = gw
    srv = app.Quiet(("127.0.0.1", 0), app.H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        for n in (100, 150, 300):
            head, body = raw(srv.server_port, n)
            assert head.startswith("HTTP/1.1 403"), (n, head[:40])
            assert "x-acl-reason: too_many_headers" in head.lower()
        assert json.loads(body)["reason"] == "too_many_headers"
    finally:
        srv.shutdown()


def test_normal_and_60_headers_still_decided(gw):  # noqa: F811
    app, gc, killed = gw
    srv = app.Quiet(("127.0.0.1", 0), app.H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        for n in (0, 60):
            head, _ = raw(srv.server_port, n)
            assert head.startswith("HTTP/1.1 200"), (n, head[:40])
    finally:
        srv.shutdown()
