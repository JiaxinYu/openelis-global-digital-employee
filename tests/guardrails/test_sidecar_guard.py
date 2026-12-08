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


# ───────────── v1.6.1: the shared OE client must not keep a cookie jar (multi-user login isolation) ─────────────
class FixationOE(BaseHTTPRequestHandler):
    """Fake OE with session-fixation protection: a login that CARRIES an existing JSESSIONID invalidates that session (what the real OE did to the previous user)."""
    sessions = {}       # jsessionid -> login
    seen_cookie = []    # Cookie header of each ValidateLogin request
    n = [0]

    def log_message(self, *a):
        pass

    def _cookie(self):
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == "JSESSIONID":
                return v
        return ""

    def _out(self, code, body=b"{}", extra=()):
        self.send_response(code)
        for k, v in extra:
            self.send_header(k, v)
        self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        form = dict(p.split("=", 1) for p in self.rfile.read(n).decode().split("&") if "=" in p)
        FixationOE.seen_cookie.append(self.headers.get("Cookie") or "")
        old = self._cookie()
        if old in FixationOE.sessions:
            del FixationOE.sessions[old]                        # session fixation protection: the carried session is invalidated
        FixationOE.n[0] += 1
        sid = f"SID{FixationOE.n[0]}"
        FixationOE.sessions[sid] = form.get("loginName", "")
        self._out(200, b"{}", [("Set-Cookie", f"JSESSIONID={sid}; Path=/; HttpOnly")])

    def do_GET(self):
        s = FixationOE.sessions.get(self._cookie())
        if s is None:
            return self._out(302, b"", [("Location", "/login")])
        self._out(200, json.dumps({"loginName": s}).encode())


def test_oe_client_has_no_cookie_jar_policy(gw):
    app, gc, killed = gw
    import httpx
    for client in (app.oe, gc._http):
        assert list(client.cookies.jar) == []
        t = httpx.MockTransport(lambda req: httpx.Response(200, headers={"Set-Cookie": "JSESSIONID=zzz; Path=/"}))
        c2 = type(client)(transport=t)
        c2.cookies.jar.set_policy(client.cookies.jar._policy)
        c2.get("http://x.invalid/a"); assert list(c2.cookies.jar) == []
    assert len(list(app.oe.cookies.jar)) == 0


def test_forward_never_replays_previous_users_cookie_and_set_cookie_passes_through(gw):
    app, gc, killed = gw
    import httpx
    seen = []

    def handler(req):
        seen.append(req.headers.get("cookie"))
        return httpx.Response(200, content=b"{}", headers={"Set-Cookie": "JSESSIONID=NEW%d; Path=/; HttpOnly" % len(seen)})
    app.oe = app.no_cookie_client(transport=httpx.MockTransport(handler), follow_redirects=False)
    d = app.Decision(True, 200, "ok", ident=None, roles=set(), ctx={})
    out = []
    app.H._send = lambda self, code, content, rh=(): out.append((code, list(rh)))
    class P(app.H):                                    # minimal handler object (no socket)
        def __init__(self): pass
    p = P()
    for _ in range(3):
        p._proxy(d, "POST", "/api/OpenELIS-Global/ValidateLogin?apiCall=true", app.Headers(), b"loginName=a")
    assert seen == [None, None, None]                  # no cookie from an earlier login was added to later forwards
    assert all(any(k.lower() == "set-cookie" and v.startswith("JSESSIONID=NEW") for k, v in rh) for _, rh in out)    # Set-Cookie goes back to the browser untouched
    seen.clear()
    p._proxy(d, "GET", "/api/OpenELIS-Global/session", app.Headers([("Cookie", "JSESSIONID=MINE")]), b"")
    assert seen == ["JSESSIONID=MINE"]                 # an explicit Cookie header is still forwarded unchanged


def test_get_session_and_logout_still_use_explicit_cookie(gw):
    app, gc, killed = gw
    import httpx
    seen = []

    def handler(req):
        seen.append((req.method, req.url.path, req.headers.get("cookie")))
        return httpx.Response(200, json={"authenticated": True, "loginName": "u", "userId": "1", "roles": []}, headers={"Set-Cookie": "JSESSIONID=LEAK; Path=/"})
    app.oe = app.no_cookie_client(transport=httpx.MockTransport(handler))
    import importlib.util
    spec = importlib.util.spec_from_file_location("sidecar_app_real", SIDECAR / "app.py")    # real get_session/kill_session (the fixture monkeypatched the module copy)
    real = importlib.util.module_from_spec(spec); sys.modules["sidecar_app_real"] = real; spec.loader.exec_module(real)
    sys.path[:] = [p for p in sys.path if os.path.abspath(p) != str(SIDECAR)]
    real.oe = real.no_cookie_client(transport=httpx.MockTransport(handler))
    assert real.get_session("JSESSIONID=ABC")["loginName"] == "u"
    real.kill_session("JSESSIONID=ABC", {"csrf": "t"})
    real.get_session("JSESSIONID=DEF")
    assert [c for _, _, c in seen] == ["JSESSIONID=ABC", "JSESSIONID=ABC", "JSESSIONID=DEF"]      # never LEAK
    sys.modules.pop("sidecar_app_real", None)


@pytest.fixture()
def gw_fixation(gw):
    app, gc, killed = gw
    oe_srv = ThreadingHTTPServer(("127.0.0.1", 0), FixationOE)
    threading.Thread(target=oe_srv.serve_forever, daemon=True).start()
    FixationOE.sessions, FixationOE.seen_cookie, FixationOE.n = {}, [], [0]
    app.OE = f"http://127.0.0.1:{oe_srv.server_port}"
    gw_srv = app.Quiet(("127.0.0.1", 0), app.H)
    threading.Thread(target=gw_srv.serve_forever, daemon=True).start()
    yield app, gw_srv.server_port, oe_srv.server_port
    gw_srv.shutdown(); oe_srv.shutdown()


def _get(port, path, cookie):
    c = http.client.HTTPConnection("127.0.0.1", port)
    c.request("GET", path, headers={"Cookie": cookie}); r = c.getresponse(); r.read(); return r.status


def test_many_users_log_in_through_the_guard_proxy_without_logging_each_other_out(gw_fixation):
    app, gw_port, oe_port = gw_fixation
    cookies = {}
    for who in ("user_a", "user_b", "user_c", "user_d"):
        status, hdrs, _ = _login(gw_port, who)
        assert status == 200
        cookies[who] = {k.lower(): v for k, v in hdrs.items()}["set-cookie"].split(";")[0]
    assert all(c == "" for c in FixationOE.seen_cookie)                              # OE never received a JSESSIONID on any login forward
    for who, ck in cookies.items():
        assert _get(oe_port, "/api/OpenELIS-Global/session", ck) == 200, who          # every earlier user's session is still valid
    # negative control: a browser that really carries user_a's session into a login (re-login) DOES invalidate it (the fake OE models fixation protection)
    c = http.client.HTTPConnection("127.0.0.1", gw_port)
    c.request("POST", "/api/OpenELIS-Global/ValidateLogin?apiCall=true", body=b"loginName=user_a&password=x", headers={"Content-Type": "application/x-www-form-urlencoded", "Cookie": cookies["user_a"]})
    c.getresponse().read()
    assert _get(oe_port, "/api/OpenELIS-Global/session", cookies["user_a"]) == 302
    assert _get(oe_port, "/api/OpenELIS-Global/session", cookies["user_b"]) == 200
