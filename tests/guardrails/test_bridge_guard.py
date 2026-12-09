"""de_bridge.py refuses a suspended account before anything reaches the DE api; a normal account is proxied."""
from __future__ import annotations

import http.client
import importlib.util
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TOKEN = "bridge-test-token"


class FakeUpstream(BaseHTTPRequestHandler):
    suspended = {}
    hits = []

    def log_message(self, *a):
        pass

    def _json(self, obj, status=200):
        b = json.dumps(obj).encode()
        self.send_response(status); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

    def do_GET(self):
        if self.path.startswith("/session"):                          # OE /session
            return self._json({"authenticated": True, "userId": "7", "loginName": self.headers.get("Cookie", "").split("=")[-1], "roles": ["Results"], "csrf": "c"})
        if self.path.startswith("/internal/guard/status"):
            login = self.path.split("login=")[1].split("&")[0]
            assert self.headers.get("X-Guard-Token") == TOKEN
            return self._json({"suspended": FakeUpstream.suspended.get(login, False), "suspended_until": "2026-12-08T15:00:00+00:00", "strike_count": 1, "remaining_seconds": 100,
                               "message_en": "suspended", "message_zh": "停權中"})
        FakeUpstream.hits.append(self.path)
        return self._json({"ok": True})

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        FakeUpstream.hits.append("POST " + self.path)
        return self._json({"ok": True})


@pytest.fixture()
def bridge(monkeypatch):
    up = ThreadingHTTPServer(("127.0.0.1", 0), FakeUpstream)
    threading.Thread(target=up.serve_forever, daemon=True).start()
    FakeUpstream.suspended, FakeUpstream.hits = {}, []
    base = f"http://127.0.0.1:{up.server_port}"
    monkeypatch.setenv("BRIDGE_SHARED_SECRET", "s")
    monkeypatch.setenv("OE_SESSION_URL", base + "/session")
    monkeypatch.setenv("DE_API_URL", base)
    monkeypatch.setenv("GUARD_STATUS_TOKEN", TOKEN)
    monkeypatch.delenv("ACL_GATEWAY_HMAC_KEY", raising=False)
    spec = importlib.util.spec_from_file_location("de_bridge_under_test", ROOT / "deploy" / "trial-full" / "de_bridge.py")
    mod = importlib.util.module_from_spec(spec); sys.modules[spec.name] = mod; spec.loader.exec_module(mod)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), mod.H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_port
    srv.shutdown(); up.shutdown(); sys.modules.pop(spec.name, None)


def get(port, login):
    c = http.client.HTTPConnection("127.0.0.1", port)
    c.request("GET", "/api/OpenELIS-Global/rest/digital-employee/context", headers={"Cookie": "JSESSIONID=" + login})
    r = c.getresponse()
    return r.status, json.loads(r.read())


def test_normal_account_is_proxied(bridge):
    st, body = get(bridge, "acl_ok")
    assert st == 200 and body == {"ok": True} and FakeUpstream.hits


def test_suspended_account_refused_before_de_api(bridge):
    FakeUpstream.suspended["acl_bad"] = True
    st, body = get(bridge, "acl_bad")
    assert st == 403 and body["error"]["code"] == "GUARD_SUSPENDED" and body["error"]["details"]["suspended_until"]
    assert FakeUpstream.hits == []                      # never reached the DE api


def test_bridge_http_clients_keep_no_cookie_jar(monkeypatch):
    monkeypatch.setenv("BRIDGE_SHARED_SECRET", "s")
    spec = importlib.util.spec_from_file_location("de_bridge_cookie_probe", ROOT / "deploy" / "trial-full" / "de_bridge.py")
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    import httpx
    for client in (mod.oe, mod.api):
        c2 = httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, headers={"Set-Cookie": "JSESSIONID=x; Path=/"})))
        c2.cookies.jar.set_policy(client.cookies.jar._policy)
        c2.get("http://x.invalid/")
        assert list(c2.cookies.jar) == []
