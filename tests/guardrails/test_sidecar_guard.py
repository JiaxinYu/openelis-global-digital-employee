"""Access-gateway sidecar: a suspended account is blocked on every /api request (403 + JSON reason + recovery time); recovery / early lift within the cache window."""
from __future__ import annotations

import http.client
import importlib
import json
import os
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SIDECAR = ROOT / "deploy" / "access-control" / "sidecar"
TOKEN = "sidecar-test-token"


class FakeDE(BaseHTTPRequestHandler):
    state = {}          # login -> dict
    calls = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        FakeDE.calls.append(self.path)
        if self.headers.get("X-Guard-Token") != TOKEN:
            self.send_response(401); self.end_headers(); return
        login = self.path.split("login=")[1].split("&")[0]
        body = json.dumps(FakeDE.state.get(login, {"suspended": False, "strike_count": 0})).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)


@pytest.fixture()
def gw(monkeypatch):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeDE)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    FakeDE.state, FakeDE.calls = {}, []
    monkeypatch.setenv("GUARD_STATUS_URL", f"http://127.0.0.1:{srv.server_port}/internal/guard/status")
    monkeypatch.setenv("GUARD_STATUS_TOKEN", TOKEN)
    monkeypatch.setenv("GUARD_CACHE_SECONDS", "2")
    monkeypatch.setenv("ACL_AUDIT_FILE", tempfile.mkdtemp() + "/a.jsonl")
    monkeypatch.setenv("ACL_DB_URL", "postgresql://x:y@127.0.0.1:1/z")
    for m in ("sidecar_app", "guard_client", "audit", "audit_db"):
        sys.modules.pop(m, None)
    import importlib.util
    spec = importlib.util.spec_from_file_location("sidecar_app", SIDECAR / "app.py")      # NOT named "app": the DE api package already owns that name
    app = importlib.util.module_from_spec(spec)
    sys.modules["sidecar_app"] = app
    spec.loader.exec_module(app)                      # (app.py inserts its own directory at sys.path[0] -> removed again below: it would shadow the DE "app" package)
    sys.path[:] = [p for p in sys.path if os.path.abspath(p) != str(SIDECAR)]
    gc = sys.modules["guard_client"]
    killed = []
    monkeypatch.setattr(app, "get_session", lambda cookie: {"loginName": "acl_guard_t1", "userId": "5", "roles": ["Results"]} if cookie else None)
    monkeypatch.setattr(app, "identity", lambda login: dict(login=login, sys_id=5, is_admin=False, disabled=False, units={"1"}, has_all=False))
    monkeypatch.setattr(app, "kill_session", lambda cookie, sess: killed.append(1))
    monkeypatch.setattr(app, "hkey", lambda: b"k" * 32)
    gc.clear_cache()
    yield app, gc, killed
    srv.shutdown()
    for m in ("sidecar_app", "guard_client", "audit", "audit_db"):
        sys.modules.pop(m, None)


URI = "/api/OpenELIS-Global/rest/menu"


def test_not_suspended_is_allowed(gw):
    app, gc, killed = gw
    d = app.decide("GET", URI, {"cookie": "JSESSIONID=1"})
    assert d.allow and not killed


def test_suspended_is_403_with_recovery_time_and_session_killed(gw):
    app, gc, killed = gw
    until = "2026-12-08T15:00:00+00:00"
    FakeDE.state["acl_guard_t1"] = {"suspended": True, "suspended_until": until, "strike_count": 1, "remaining_seconds": 1800}
    for uri in (URI, "/api/OpenELIS-Global/session", "/api/OpenELIS-Global/rest/digital-employee/health", "/api/OpenELIS-Global/rest/patient-search?lastName=x"):
        gc.clear_cache()
        d = app.decide("GET", uri, {"Cookie": "JSESSIONID=1"})                  # mixed-case header name: still found (README_zh section 8)
        assert (d.allow, d.status, d.reason) == (False, 403, "guard_suspended"), uri
        assert d.ctx["until"] == until
    assert killed
    # logout stays reachable
    gc.clear_cache()
    assert app.decide("POST", "/api/OpenELIS-Global/Logout", {"cookie": "JSESSIONID=1"}).allow


def test_http_response_body_and_headers(gw):
    app, gc, killed = gw
    FakeDE.state["acl_guard_t1"] = {"suspended": True, "suspended_until": "2026-12-08T15:00:00+00:00", "strike_count": 2, "remaining_seconds": 1800}
    srv = app.Quiet(("127.0.0.1", 0), app.H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    c = http.client.HTTPConnection("127.0.0.1", srv.server_port)
    c.request("GET", "/_acl/auth", headers={"X-Original-URI": URI, "X-Original-Method": "GET", "cookie": "JSESSIONID=1"})
    r = c.getresponse()
    body = json.loads(r.read())
    assert r.status == 403 and r.getheader("X-ACL-Reason") == "guard_suspended" and r.getheader("X-ACL-Until") == "2026-12-08T15:00:00+00:00"
    assert body["reason"] == "guard_suspended" and body["suspended_until"] == "2026-12-08T15:00:00+00:00" and body["strike_count"] == 2
    srv.shutdown()


def test_cache_is_short_and_lift_takes_effect(gw):
    app, gc, killed = gw
    FakeDE.state["acl_guard_t1"] = {"suspended": True, "suspended_until": "x", "strike_count": 1}
    assert not app.decide("GET", URI, {"cookie": "c"}).allow
    n = len(FakeDE.calls)
    assert not app.decide("GET", URI, {"cookie": "c"}).allow
    assert len(FakeDE.calls) == n                         # cached
    FakeDE.state["acl_guard_t1"] = {"suspended": False, "strike_count": 0}      # admin lifted / time passed
    time.sleep(2.2)
    assert app.decide("GET", URI, {"cookie": "c"}).allow    # <= GUARD_CACHE_SECONDS (hard cap 10 s)
    assert gc.TTL <= 10


def test_fail_open_when_de_down_and_fail_closed_option(gw, monkeypatch):
    app, gc, killed = gw
    monkeypatch.setattr(gc, "URL", "http://127.0.0.1:1/x")
    gc.clear_cache()
    assert app.decide("GET", URI, {"cookie": "c"}).allow                        # default: fail-open (logged)
    monkeypatch.setattr(gc, "FAIL_MODE", "closed")
    gc.clear_cache()
    with pytest.raises(RuntimeError):
        app.decide("GET", URI, {"cookie": "c"})                                 # the HTTP handler turns this into 503 (fail-closed)


def test_wrong_token_never_suspends(gw, monkeypatch):
    app, gc, killed = gw
    monkeypatch.setattr(gc, "TOKEN", "wrong")
    FakeDE.state["acl_guard_t1"] = {"suspended": True, "suspended_until": "x", "strike_count": 1}
    gc.clear_cache()
    assert app.decide("GET", URI, {"cookie": "c"}).allow                        # 401 from DE = lookup failure = fail-open (documented)


class FakeOE(BaseHTTPRequestHandler):
    hits = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        FakeOE.hits.append((self.path, self.rfile.read(n)))
        self.send_response(200)
        self.send_header("Content-Type", "application/json"); self.send_header("Set-Cookie", "JSESSIONID=abc; Path=/; HttpOnly"); self.send_header("Content-Length", "2")
        self.end_headers(); self.wfile.write(b"{}")


@pytest.fixture()
def gw_login(gw):
    app, gc, killed = gw
    oe_srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeOE)
    threading.Thread(target=oe_srv.serve_forever, daemon=True).start()
    FakeOE.hits = []
    app.OE = f"http://127.0.0.1:{oe_srv.server_port}"
    gw_srv = app.Quiet(("127.0.0.1", 0), app.H)
    threading.Thread(target=gw_srv.serve_forever, daemon=True).start()
    yield app, gc, gw_srv.server_port
    gw_srv.shutdown(); oe_srv.shutdown()


def _login(port, login, ctype="application/x-www-form-urlencoded", path="/api/OpenELIS-Global/ValidateLogin?apiCall=true"):
    body = (json.dumps({"loginName": login, "password": "x"}) if "json" in ctype else f"loginName={login}&password=Secret%21&apiCall=true").encode()
    c = http.client.HTTPConnection("127.0.0.1", port)
    c.request("POST", path, body=body, headers={"Content-Type": ctype})
    r = c.getresponse()
    return r.status, dict(r.getheaders()), r.read()


def test_login_endpoint_blocks_suspended_name_case_insensitively_before_oe_sees_it(gw_login):
    app, gc, port = gw_login
    until = "2026-12-08T15:00:00+00:00"
    FakeDE.state["acl_guard_t1"] = {"suspended": True, "suspended_until": until, "strike_count": 3, "remaining_seconds": 600}
    for name in ("acl_guard_t1", "ACL_Guard_T1", "Acl_Guard_t1 "):
        gc.clear_cache()
        status, hdrs, body = _login(port, name.strip())
        j = json.loads(body)
        assert status == 403 and j["reason"] == "guard_suspended" and j["suspended_until"] == until, name
        assert hdrs.get("X-ACL-Reason") == "guard_suspended" and hdrs.get("X-ACL-Until") == until
    gc.clear_cache()
    status, _, body = _login(port, "ACL_GUARD_T1", ctype="application/json")
    assert status == 403 and json.loads(body)["suspended_until"] == until
    assert FakeOE.hits == []                                     # OE never saw a password attempt for a suspended account
    assert b"Secret" not in body


def test_login_endpoint_passes_other_users_and_other_paths(gw_login):
    app, gc, port = gw_login
    FakeDE.state["acl_guard_t1"] = {"suspended": True, "suspended_until": "x", "strike_count": 1}
    status, hdrs, _ = _login(port, "some_other_user")
    assert status == 200 and "JSESSIONID=abc" in {k.lower(): v for k, v in hdrs.items()}.get("set-cookie", "") and len(FakeOE.hits) == 1
    assert FakeOE.hits[0][0].endswith("/ValidateLogin?apiCall=true") and b"loginName=some_other_user" in FakeOE.hits[0][1]
    # a suspended name on a different endpoint is judged by the normal (session based) rules, not by the login rule
    d = app.decide_login("POST", "/api/OpenELIS-Global/rest/menu", "acl_guard_t1")
    assert d is None
    # empty / malformed body -> not blocked here (OE rejects it itself)
    assert app.decide_login("POST", "/api/OpenELIS-Global/ValidateLogin", "") is None
    assert app.login_name_from_body("application/x-www-form-urlencoded", b"\xff\xfe") == ""
