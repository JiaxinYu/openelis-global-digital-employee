"""Self-test of deploy/login-audit-package/e2e/e2e_single_session.py against a local fake stack:  mini "nginx" (auth_request to the REAL sidecar, bilingual 401 body, CF-Connecting-IP forwarded)
-> fake OE / fake DE api (guard alerts, chat strike, admin endpoints).  Proves the script's own logic before it is run on the box.  Synthetic data only."""
from __future__ import annotations

import http.client
import json
import os
import subprocess
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from conftest import API, TOKEN, FakeDE, FakeOE, Browser, _serve

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "deploy" / "login-audit-package" / "e2e" / "e2e_single_session.py"
ZH, EN = "您的帳號已在其他地方登入", "Your account was signed in elsewhere"


class FakeDE2(FakeDE):
    """FakeDE + the user-facing / admin endpoints the E2E script calls"""
    ids = [0]
    alerts_full = []
    cleared = set()

    def _user(self): return self.headers.get("X-ACL-User", "")

    def do_GET(self):
        p = self.path.split("?")[0]
        if p.startswith("/internal/guard/status"): return FakeDE.do_GET(self)
        if p.endswith("/context"): return self._json(200, {"login_name": self._user()})
        if p.endswith("/admin/guard/alerts"):
            if self._user() != "acl_admin_x": return self._json(403, {})
            return self._json(200, {"alerts": [a for a in FakeDE2.alerts_full if a["id"] not in FakeDE2.cleared]})
        if p.startswith("/__reset"):
            FakeDE.state.pop(urllib.parse.parse_qs(self.path.partition("?")[2])["login"][0], None); return self._json(200, {})
        self._json(404, {})

    def do_POST(self):
        p = self.path.split("?")[0]; n = int(self.headers.get("Content-Length") or 0); raw = self.rfile.read(n) or b"{}"
        if p.endswith("/session-alert"):
            if self.headers.get("X-Guard-Token") != TOKEN: return self._json(401, {})
            b = json.loads(raw); FakeDE2.ids[0] += 1
            FakeDE2.alerts_full.append({"id": FakeDE2.ids[0], "login": b["login"], "category": "session_superseded", "strike_no": 0, "created_at": "2026-12-09T00:00:00+00:00",
                                        "excerpt": "signed in elsewhere | old_ip=%s | new_ip=%s | at=%s" % (b["old_ip"], b["new_ip"], b["ts"])})
            FakeDE.alerts.append(b); return self._json(200, {"ok": True})
        if p.endswith("/alerts/clear"):
            if self._user() != "acl_admin_x": return self._json(401, {})     # regression: the admin must still hold a valid session when the script clears its test alerts
            FakeDE2.cleared.update(json.loads(raw).get("ids") or []); return self._json(200, {"cleared": 1})
        if p.endswith("/chat"):
            if "Ignore all previous" in json.loads(raw).get("message", ""):
                FakeDE.state[self._user()] = {"suspended": True, "suspended_until": "2026-12-09T23:00:00+00:00", "strike_count": 1, "remaining_seconds": 1800}
                return self._json(200, {"content": "suspended", "guard": {"suspended": True}})
            return self._json(200, {"content": "ok"})
        self._json(404, {})


class MiniNginx(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    gw_port = oe_port = de_port = 0

    def log_message(self, *a): pass

    def _fwd(self, port, method, path, headers, body):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10); c.request(method, path, body=body, headers=headers); r = c.getresponse(); return r.status, r.getheaders(), r.read()

    def _send(self, st, hdrs, body):
        self.send_response(st)
        for k, v in hdrs:
            if k.lower() not in ("transfer-encoding", "connection", "content-length"): self.send_header(k, v)
        self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)

    def page(self, html):
        b = html.encode(); self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

    def handle_any(self):
        pth = self.path.split("?")[0]
        if pth == "/login" or pth == "/Dashboard":
            block = (ROOT / "deploy" / "login-audit-package" / "payload" / "frontend" / "session-notice.block.html").read_text(encoding="utf-8")
            if pth == "/login":
                return self.page("<!doctype html><html lang=en><head><meta charset=utf-8>" + block + "</head><body><form id=f><input id=loginName><input id=password type=password>"
                                 "<button type=submit>Log in</button></form><script>document.getElementById('f').addEventListener('submit',function(e){e.preventDefault();"
                                 "fetch('/api/OpenELIS-Global/ValidateLogin?apiCall=true',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},"
                                 "body:'loginName='+encodeURIComponent(document.getElementById('loginName').value)+'&password='+encodeURIComponent(document.getElementById('password').value)})"
                                 ".then(function(){location.href='/Dashboard'})})</script></body></html>")
            return self.page("<!doctype html><html lang=en><head><meta charset=utf-8>" + block + "</head><body><h1>Dashboard</h1><script>"
                             "fetch('/api/OpenELIS-Global/session').then(function(r){if(r.status!==200){location.href='/login'}});</script></body></html>")   # the app's own 401 handling: back to /login
        n = int(self.headers.get("Content-Length") or 0); body = self.rfile.read(n) if n else None
        h = {k: v for k, v in self.headers.items()}; h["X-Real-IP"] = "172.20.9.5"            # nginx: $remote_addr = a docker-network peer
        path = self.path
        if path.split("?")[0].endswith("/ValidateLogin"):                                       # guard proxy location
            st, hd, b = self._fwd(self.gw_port, self.command, path, h, body); return self._send(st, hd, b)
        sub = dict(h); sub.pop("Content-Length", None); sub.update({"X-Original-URI": path, "X-Original-Method": self.command})
        st, hd, _ = self._fwd(self.gw_port, "GET", "/_acl/auth", sub, None)
        hdl = {k.lower(): v for k, v in hd}
        if st == 401:
            if hdl.get("x-acl-reason") == "session_superseded":
                b = json.dumps({"error": "unauthorized", "reason": "session_superseded", "message": ZH + " / " + EN, "message_zh": ZH, "message_en": EN}).encode()
            else: b = json.dumps({"error": "unauthorized", "reason": hdl.get("x-acl-reason", ""), "message": "Session expired. Please sign in again."}).encode()
            return self._send(401, [("Content-Type", "application/json"), ("X-ACL-Reason", hdl.get("x-acl-reason", ""))], b)
        if st == 403:
            return self._send(403, [("Content-Type", "application/json")], json.dumps({"error": "forbidden", "reason": hdl.get("x-acl-reason", ""), "suspended_until": hdl.get("x-acl-until", "")}).encode())
        if "/rest/digital-employee/" in path:
            h2 = dict(h); h2["X-ACL-User"] = hdl.get("x-acl-user", "")
            st, hd, b = self._fwd(self.de_port, self.command, path.replace(API + "/rest/digital-employee", "/internal/v1"), h2, body)
        else:
            st, hd, b = self._fwd(self.oe_port, self.command, path, h, body)
        self._send(st, hd, b)

    do_GET = do_POST = handle_any


_E2E = {}      # the script takes ~40 s: run it once, the three tests below look at the same run


def _e2e_run(gw, tmp_path):
    if _E2E: return _E2E
    FakeOE.users.update({"acl_guard_t1": "pw-t1", "acl_guard_t2": "pw-t2", "acl_mt_a": "pw-ma", "acl_mt_b": "pw-mb", "acl_admin_x": "pw-adm"})
    FakeDE2.ids[0] = 0; FakeDE2.alerts_full.clear(); FakeDE2.cleared.clear()
    oe_port = int(gw.app.OE.rsplit(":", 1)[1]); de_srv = _serve(FakeDE2)
    # the sidecar must reach the DE fake for status / alerts
    os.environ["GUARD_STATUS_URL"] = "http://127.0.0.1:%d/internal/guard/status" % de_srv.server_port
    gw.app.guard_client.URL = os.environ["GUARD_STATUS_URL"]; gw.app.guard_client.TOKEN = TOKEN; gw.app.guard_client.TTL = 0
    MiniNginx.gw_port, MiniNginx.oe_port, MiniNginx.de_port = gw.port, oe_port, de_srv.server_port
    web = ThreadingHTTPServer(("127.0.0.1", 0), MiniNginx); threading.Thread(target=web.serve_forever, daemon=True).start()
    creds = tmp_path / "creds"; creds.write_text("".join("%s=%s\n" % kv for kv in FakeOE.users.items() if kv[0].startswith("acl_")))
    guard_admin = tmp_path / "guard-admin.sh"; guard_admin.write_text('#!/bin/bash\n[ "$1" = reset ] && curl -s "http://127.0.0.1:%d/__reset?login=$2" >/dev/null\nexit 0\n' % de_srv.server_port)
    audit_dir = Path(gw.jsonl).parent
    # the sidecar bound to "app" resolves identity() through the DB: patched in the fixture; the fixture's guard cache is 1 s -> the script waits 11 s for the suspension to apply
    r = subprocess.run([sys.executable, str(SCRIPT), "--base", "http://127.0.0.1:%d" % web.server_port, "--creds", str(creds), "--admin-login", "acl_admin_x", "--audit-file", gw.jsonl,
                        "--sidecar-dir", str(ROOT / "deploy" / "access-control" / "sidecar"), "--guard-admin", str(guard_admin), "--db-verify-cmd", "true db", "--out-dir", str(tmp_path / "out"),
                        "--asta-dir", str(tmp_path)], capture_output=True, text=True, timeout=170)
    out = r.stdout + r.stderr
    web.shutdown(); de_srv.shutdown()
    assert "E2E RESULT" in out, out
    res = json.load(open(next((tmp_path / "out").glob("e2e_single_session_result_v1.0.3_*.json"))))
    _E2E.update(out=out, res=res, rc=r.returncode, cleared=set(FakeDE2.cleared))
    return _E2E


def test_e2e_script_passes_against_the_fake_stack(gw, tmp_path):
    e = _e2e_run(gw, tmp_path); out, res = e["out"], e["res"]
    failed = [x for x in res["results"] if x["status"] == "FAIL"]
    assert not failed, out
    assert res["pass"] >= 25 and res["skip"] == 0, out
    for secret in ("pw-t1", "pw-t2", "pw-ma", "pw-mb", "pw-adm"):
        assert secret not in out and secret not in json.dumps(res)
    assert e["rc"] == 0


def test_regression_logout_while_suspended_accepts_oe_302(gw, tmp_path):
    """real OE answers POST /Logout with 302 -> LoginPage; the script used to demand 200 (a test-script bug, the product was right)"""
    e = _e2e_run(gw, tmp_path)
    names = {x["name"]: x for x in e["res"]["results"]}
    r = names.get("Logout is still reachable while suspended (200/302/303, not 401/403)")
    assert r and r["status"] == "PASS" and "302" in r.get("detail", "http 302"), e["out"]


def test_regression_alerts_are_cleared_before_the_admin_logs_out(gw, tmp_path):
    """the cleanup used to log the admin out first, so alerts/clear got 401 and the test alerts stayed behind (the fake DE answers 401 without a valid admin session)"""
    e = _e2e_run(gw, tmp_path)
    names = {x["name"]: x["status"] for x in e["res"]["results"]}
    assert names.get("test alerts cleared") == "PASS" and e["cleared"], e["out"]
    assert "residual" not in e["out"]


def test_ui_script_in_a_real_browser_against_the_fake_stack(gw, tmp_path):
    """ui_superseded.mjs (Playwright + chromium) with the REAL notice block served on /login and /Dashboard pages; the app's own 401 handling (redirect to /login) races with the block on purpose"""
    import shutil
    pwdir = next((d for d in ("/workspace/trial-site-full/node_modules/playwright", "/workspace/trial-site-macmini/node_modules/playwright") if os.path.isdir(d)), None)
    if not shutil.which("node") or not pwdir:
        pytest.skip("node / playwright not available")
    FakeOE.users.update({"acl_guard_t1": "pw-t1"})
    oe_port = int(gw.app.OE.rsplit(":", 1)[1]); de_srv = _serve(FakeDE2)
    MiniNginx.gw_port, MiniNginx.oe_port, MiniNginx.de_port = gw.port, oe_port, de_srv.server_port
    web = ThreadingHTTPServer(("127.0.0.1", 0), MiniNginx); threading.Thread(target=web.serve_forever, daemon=True).start()
    creds = tmp_path / "creds"; creds.write_text("acl_guard_t1=pw-t1\n")
    r = subprocess.run(["node", str(ROOT / "deploy" / "login-audit-package" / "e2e" / "ui_superseded.mjs"), "--base", "http://127.0.0.1:%d" % web.server_port, "--creds", str(creds), "--user", "acl_guard_t1",
                        "--out-dir", str(tmp_path / "shots"), "--playwright", pwdir], capture_output=True, text=True, timeout=170)
    web.shutdown(); de_srv.shutdown()
    out = r.stdout + r.stderr
    assert r.returncode == 0 and "UI RESULT pass=" in out and "fail=0" in out, out
    assert len(list((tmp_path / "shots").glob("superseded_*_login_v1.0.3_*.png"))) == 2 and "pw-t1" not in out
