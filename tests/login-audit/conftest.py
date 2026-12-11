"""login-audit tests: the REAL sidecar (app.py + login_audit.py) in-process, a fake OE (session fixation, /session, /Logout) and a fake DE api (guard status + session-alert machine endpoint).
Synthetic data only; no docker, no network beyond 127.0.0.1.  A throw-away PostgreSQL (initdb in a temp dir) is used for the oe_audit database test when its binaries exist."""
from __future__ import annotations

import glob
import http.client
import importlib.util
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SIDECAR = ROOT / "deploy" / "access-control" / "sidecar"
SQL = ROOT / "deploy" / "access-control" / "sql"
TOKEN = "login-audit-test-token"
API = "/api/OpenELIS-Global"
MODS = ("sidecar_app", "guard_client", "audit", "audit_db", "login_audit", "mfa")


class FakeOE(BaseHTTPRequestHandler):
    """OE with session-fixation protection: a login that CARRIES a JSESSIONID invalidates it and issues a new one."""
    users = {}
    sessions = {}
    counter = [0]
    fail_status = [401]
    lock = threading.Lock()

    def log_message(self, *a): pass

    def _sid(self):
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == "JSESSIONID":
                return v
        return ""

    def _out(self, code, obj=b"{}", extra=()):
        body = obj if isinstance(obj, bytes) else json.dumps(obj).encode()
        self.send_response(code)
        for k, v in extra: self.send_header(k, v)
        self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0); raw = self.rfile.read(n).decode()
        p = self.path.split("?")[0]
        with FakeOE.lock:
            if p == API + "/ValidateLogin":
                form = {k: v[0] for k, v in urllib.parse.parse_qs(raw).items()}
                if FakeOE.users.get(form.get("loginName")) != form.get("password"):
                    return self._out(FakeOE.fail_status[0], {"success": False})
                FakeOE.sessions.pop(self._sid(), None)                 # fixation protection
                FakeOE.counter[0] += 1; sid = "SID%04d" % FakeOE.counter[0]
                FakeOE.sessions[sid] = {"login": form["loginName"], "csrf": "csrf-" + sid}
                return self._out(200, {"success": True}, [("Set-Cookie", "JSESSIONID=%s; Path=/; HttpOnly" % sid)])
            if p == API + "/Logout":
                FakeOE.sessions.pop(self._sid(), None); return self._out(302, b"", [("Location", "/LoginPage")])   # real OE: 302 -> LoginPage
        self._out(200, {"ok": True})

    def do_GET(self):
        p = self.path.split("?")[0]
        with FakeOE.lock:
            s = FakeOE.sessions.get(self._sid())
        if p == API + "/session":
            if not s: return self._out(200, {"authenticated": False})
            return self._out(200, {"authenticated": True, "loginName": s["login"], "userId": "u-" + s["login"], "roles": ["Results"], "csrf": s["csrf"]})
        if not s: return self._out(401, {"error": "unauthenticated"})
        self._out(200, {"ok": True, "user": s["login"]})


class FakeDE(BaseHTTPRequestHandler):
    state = {}          # login -> guard status dict
    alerts = []
    fail_alert = [False]

    def log_message(self, *a): pass

    def _json(self, code, obj):
        b = json.dumps(obj).encode(); self.send_response(code); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

    def do_GET(self):
        if self.headers.get("X-Guard-Token") != TOKEN: return self._json(401, {})
        login = urllib.parse.parse_qs(self.path.partition("?")[2]).get("login", [""])[0]
        self._json(200, FakeDE.state.get(login, {"suspended": False, "strike_count": 0}))

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0); body = json.loads(self.rfile.read(n) or b"{}")
        if self.headers.get("X-Guard-Token") != TOKEN: return self._json(401, {})
        if FakeDE.fail_alert[0]: return self._json(500, {})
        FakeDE.alerts.append(body); self._json(200, {"ok": True})


def _serve(handler):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def load_sidecar(env, tmp):
    for k, v in env.items(): os.environ[k] = v
    for m in MODS: sys.modules.pop(m, None)
    spec = importlib.util.spec_from_file_location("sidecar_app", SIDECAR / "app.py")
    app = importlib.util.module_from_spec(spec); sys.modules["sidecar_app"] = app
    spec.loader.exec_module(app)
    sys.path[:] = [p for p in sys.path if os.path.abspath(p) != str(SIDECAR)]          # the DE api package is also called "app"
    return app


class Gw:
    """what the tests drive: gateway HTTP port + the sidecar module + the fake DE / OE bookkeeping"""
    def __init__(self, app, port, tmp, audit_rows):
        self.app, self.port, self.tmp, self.db_rows, self.la = app, port, tmp, audit_rows, sys.modules["login_audit"]

    @property
    def jsonl(self): return os.path.join(self.tmp, "audit", "acl_audit_v1.jsonl")

    def rows(self, action=None):
        if not os.path.exists(self.jsonl): return []
        out = [json.loads(l) for l in open(self.jsonl, encoding="utf-8") if l.strip()]
        return [r for r in out if action is None or r.get("action") == action]


class Browser:
    """a browser with its own cookie jar talking to the sidecar the way nginx does (guard proxy for ValidateLogin, auth_request for everything else)"""
    def __init__(self, gw, cf_ip="", ua="Mozilla/5.0 test", peer="172.20.9.7", xff=""):
        self.gw, self.cf, self.ua, self.peer, self.xff, self.sid = gw, cf_ip, ua, peer, xff, ""

    def _headers(self, extra=None):
        h = {"X-Real-IP": self.peer, "User-Agent": self.ua}
        if self.cf: h["CF-Connecting-IP"] = self.cf
        if self.xff: h["X-Forwarded-For"] = self.xff
        if self.sid: h["Cookie"] = "JSESSIONID=" + self.sid
        h.update(extra or {}); return h

    def _req(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.gw.port, timeout=10)
        c.request(method, path, body=body, headers=headers or {}); r = c.getresponse(); data = r.read()
        return r.status, {k.lower(): v for k, v in r.getheaders()}, data

    def login(self, user, pw, keep_cookie=True):
        body = urllib.parse.urlencode({"loginName": user, "password": pw}).encode()
        st, hd, data = self._req("POST", API + "/ValidateLogin?apiCall=true", body, self._headers({"Content-Type": "application/x-www-form-urlencoded"}))
        sc = hd.get("set-cookie", "")
        if sc.startswith("JSESSIONID="): self.sid = sc.split(";")[0].split("=", 1)[1]
        return st, hd, data

    def auth(self, path=API + "/rest/menu", method="GET"):
        """what nginx's auth_request subrequest does -> (status, X-ACL-Reason)"""
        st, hd, _ = self._req("GET", "/_acl/auth", None, self._headers({"X-Original-URI": path, "X-Original-Method": method}))
        return st, hd.get("x-acl-reason", "")

    def proxy(self, path=API + "/rest/patient-search-results?lastName=x"):
        return self._req("GET", path, None, self._headers())

    def logout(self):
        return self.auth(API + "/Logout", "POST")


@pytest.fixture()
def gw(monkeypatch):
    tmp = tempfile.mkdtemp(); os.makedirs(tmp + "/audit")
    oe, de = _serve(FakeOE), _serve(FakeDE)
    FakeOE.users = {"alice": "pw-a", "bob": "pw-b", "carol": "pw-c", "dave": "pw-d", "erin": "pw-e"}
    FakeOE.sessions, FakeOE.counter[0], FakeOE.fail_status[0] = {}, 0, 401
    FakeDE.state, FakeDE.alerts, FakeDE.fail_alert[0] = {}, [], False
    env = {"ACL_AUDIT_FILE": tmp + "/audit/acl_audit_v1.jsonl", "ACL_DB_URL": "postgresql://x:y@127.0.0.1:1/z", "GUARD_STATUS_URL": "http://127.0.0.1:%d/internal/guard/status" % de.server_port,
           "GUARD_STATUS_TOKEN": TOKEN, "GUARD_CACHE_SECONDS": "1", "OE_BASE_URL": "http://127.0.0.1:%d" % oe.server_port, "ACL_IDLE_MINUTES": "15"}
    for k in ("ACL_MFA", "ACL_MFA_KEY", "ACL_MFA_REQUIRED_ROLES", "ACL_MFA_EXEMPT_LOGINS", "ACL_MFA_STATE_FILE", "ACL_MFA_MAX_FAILS", "ACL_ADMIN_DELAY", "ACL_ADMIN_DELAY_BASE_S", "ACL_ADMIN_DELAY_MAX_S", "ACL_LOGIN_AUDIT", "ACL_SINGLE_SESSION", "ACL_TRUSTED_PROXIES", "ACL_ALERT_URL", "ACL_SESSION_STATE_FILE"): os.environ.pop(k, None)
    app = load_sidecar(env, tmp)
    db_rows = []
    monkeypatch.setattr(sys.modules["audit_db"], "submit", lambda ev: db_rows.append(ev))
    monkeypatch.setattr(app, "identity", lambda login: dict(login=login, sys_id=5, is_admin=False, disabled=False, units={"1"}, has_all=False))
    sys.modules["guard_client"].clear_cache()
    srv = app.Quiet(("127.0.0.1", 0), app.H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    g = Gw(app, srv.server_port, tmp, db_rows)
    yield g
    srv.shutdown(); oe.shutdown(); de.shutdown()
    for m in MODS: sys.modules.pop(m, None)
    shutil.rmtree(tmp, ignore_errors=True)


@pytest.fixture(scope="session")
def pg(tmp_path_factory):
    """throw-away PostgreSQL with the real oe_audit schema (m4_00 roles + m4_10 schema); skipped when initdb is not installed"""
    bins = sorted(glob.glob("/usr/lib/postgresql/*/bin"))
    if not bins or not os.path.exists(bins[-1] + "/initdb"):
        pytest.skip("no local PostgreSQL binaries")
    b = bins[-1]; d = tmp_path_factory.mktemp("pgdata"); sock = tempfile.mkdtemp()
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    subprocess.run([b + "/initdb", "-D", str(d), "-U", "postgres", "--auth=trust", "-E", "UTF8"], check=True, capture_output=True)
    subprocess.run([b + "/pg_ctl", "-D", str(d), "-o", "-p %d -k %s -c listen_addresses=127.0.0.1" % (port, sock), "-w", "start", "-l", str(d) + "/log"], check=True, capture_output=True)
    def psql(*a, inp=None):
        return subprocess.run(["psql", "-X", "-q", "-h", "127.0.0.1", "-p", str(port), "-U", "postgres", "-v", "ON_ERROR_STOP=1", *a], input=inp, capture_output=True, text=True, check=True)
    psql("-d", "postgres", "-v", "pw_owner=o", "-v", "pw_gw=g", "-v", "pw_de=d", "-v", "pw_reader=r", "-f", str(SQL / "m4_00_roles_db.sql.tpl"))
    psql("-d", "oe_audit", "-f", str(SQL / "m4_10_schema.sql"))
    yield dict(port=port, gw="postgresql://oe_audit_gw:g@127.0.0.1:%d/oe_audit" % port, reader="postgresql://oe_audit_reader:r@127.0.0.1:%d/oe_audit" % port, psql=psql)
    subprocess.run([b + "/pg_ctl", "-D", str(d), "-m", "immediate", "stop"], capture_output=True)
    shutil.rmtree(sock, ignore_errors=True)
