"""Runs the G8 harness cases against the REAL Digital Employee api + the REAL de_bridge.py (in-process, SQLite, mock LLM, synthetic data), behind a tiny fake OE
(login/session) so the harness code itself is verified end to end.  pytest tests/system/test_g8_selftest.py"""
from __future__ import annotations

import base64
import http.client
import importlib.util
import json
import secrets
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "services" / "digital-employee"))
sys.path.insert(0, str(HERE))

API = "/api/OpenELIS-Global"
USERS = {"acl_mt_a": ("pwA", ["Results"], {"U1": 1}), "acl_mt_b": ("pwB", ["Results"], {"U2": 1}), "acl_admin_m": ("pwAdm", ["Global Administrator"], {}),
         "astai2026": ("pwDemo", ["Results"], {"ALL": 1}), "acl_guard_t1": ("pwG1", ["Results"], {"U1": 1}), "acl_nounit_c": ("pwC", ["Results"], {})}
SESS = {}


class FakeOE(BaseHTTPRequestHandler):
    """/ValidateLogin, /session (OE side) on one port; /rest/digital-employee/* is forwarded to the real de_bridge on another."""
    bridge_port = 0

    def log_message(self, *a):
        pass

    def _send(self, code, obj, hdr=None, raw=None, ctype="application/json"):
        b = raw if raw is not None else json.dumps(obj).encode()
        self.send_response(code); self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(b)))
        for k, v in (hdr or {}).items():
            self.send_header(k, v)
        self.end_headers(); self.wfile.write(b)

    def _sid(self):
        for part in self.headers.get("Cookie", "").split(";"):
            if part.strip().startswith("JSESSIONID="):
                return part.strip().split("=", 1)[1]
        return ""

    def _h(self, method):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n) if n else b""
        p = urlparse(self.path).path
        if p == API + "/ValidateLogin":
            f = {k: v[0] for k, v in parse_qs(body.decode()).items()}
            u = USERS.get(f.get("loginName"))
            if not u or u[0] != f.get("password"):
                return self._send(401, {})
            sid = secrets.token_hex(8)
            SESS[sid] = {"authenticated": True, "userId": "uid-" + f["loginName"], "loginName": f["loginName"], "roles": u[1], "userLabRolesMap": u[2], "csrf": secrets.token_hex(8)}
            return self._send(200, {}, {"Set-Cookie": f"JSESSIONID={sid}; Path=/"})
        if p == "/session-internal":
            s = SESS.get(self._sid())
            return self._send(200 if s else 401, s or {"authenticated": False})
        if p == API + "/session":
            s = SESS.get(self._sid())
            return self._send(200 if s else 401, s or {})
        if p.startswith(API + "/rest/digital-employee"):
            c = http.client.HTTPConnection("127.0.0.1", FakeOE.bridge_port, timeout=30)
            h = {k: v for k, v in self.headers.items() if k.lower() not in ("host", "content-length")}
            c.request(method, self.path, body=body or None, headers=h)
            r = c.getresponse(); data = r.read()
            return self._send(r.status, None, {"X-Request-Id": r.getheader("x-request-id") or ""}, raw=data, ctype=r.getheader("content-type") or "application/json")
        return self._send(404, {})

    def do_GET(self): self._h("GET")
    def do_POST(self): self._h("POST")


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    import uvicorn
    from app.core.config import Settings
    from app.main import create_app
    tmp = tmp_path_factory.mktemp("g8")
    secret = "g8-selftest-secret"
    cfg = Settings(DATABASE_URL=f"sqlite:///{tmp}/de.db", BRIDGE_SHARED_SECRET=secret, LLM_PROVIDER="mock", ENABLE_SCHEDULER=False, ACL_ALLOW_DEMO=True, ACL_DEMO_LOGINS="astai2026",
                   GUARD_STATUS_TOKEN="g8-guard", EXPORT_DIR=str(tmp / "exp"), OE_AUDIT_SPOOL_FILE=str(tmp / "spool"), BRIDGE_REQUIRE_NONCE=False, DE_SCOPED_ROLE="")
    srv = uvicorn.Server(uvicorn.Config(create_app(cfg), host="127.0.0.1", port=0, log_level="warning"))
    t = threading.Thread(target=srv.run, daemon=True); t.start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.1)
    de_port = srv.servers[0].sockets[0].getsockname()[1]
    import os
    os.environ.update(BRIDGE_SHARED_SECRET=secret, DE_API_URL=f"http://127.0.0.1:{de_port}", GUARD_STATUS_TOKEN="g8-guard")
    fe = ThreadingHTTPServer(("127.0.0.1", 0), FakeOE)
    os.environ["OE_SESSION_URL"] = f"http://127.0.0.1:{fe.server_port}/session-internal"
    os.environ.pop("ACL_GATEWAY_HMAC_KEY", None)
    spec = importlib.util.spec_from_file_location("de_bridge_g8", ROOT / "deploy" / "trial-full" / "de_bridge.py")
    mod = importlib.util.module_from_spec(spec); sys.modules[spec.name] = mod; spec.loader.exec_module(mod)
    br = ThreadingHTTPServer(("127.0.0.1", 0), mod.H)
    FakeOE.bridge_port = br.server_port
    for s in (fe, br):
        threading.Thread(target=s.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{fe.server_port}"
    fe.shutdown(); br.shutdown(); srv.should_exit = True


def test_g8_cases_pass_against_real_de_api_and_bridge(site, tmp_path):
    from sysharness import core, g8_rating
    ctx = core.Ctx(site, {"acl_mt_a": "pwA", "acl_mt_b": "pwB", "acl_admin_m": "pwAdm"}, ("astai2026", "pwDemo"), 1, str(tmp_path), True, str(ROOT), {"rate_max": 1000})
    res = core.run_cases(ctx, only=["G8"], log=lambda *_: None)
    by = {r.id: r for r in res}
    failed = {i: (r.actual, r.evidence) for i, r in by.items() if r.status != "PASS"}
    assert len(res) == 14 and not failed, failed
    rows = g8_rating.cleanup_rating(ctx)
    assert {r["login"] for r in rows} >= {"acl_mt_a", "acl_mt_b", "astai2026"}
    assert all(r["clock"] == "已清除" and r["residual"] == 0 for r in rows), rows
    # nothing of the fake weeks is left in the aggregate
    s = ctx.admin().json(ctx.admin().de("GET", f"/admin/rating/summary?from_week={g8_rating.wk(0)}&to_week={g8_rating.wk(16)}"))
    assert s["total"]["rated"] == 0 and s["total"]["skipped"] == 0 and s["total"]["active_user_weeks"] == 0


def test_g8_skips_when_rating_not_deployed(tmp_path):
    """Against the old mock site (no rating API) every G8 case is SKIP with a reason, never PASS."""
    import subprocess
    from sysharness import core
    srv = ThreadingHTTPServer(("127.0.0.1", 0), type("M", (BaseHTTPRequestHandler,), {"log_message": lambda *a: None, "do_GET": lambda s: s.send_error(404), "do_POST": lambda s: s.send_error(404)}))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    ctx = core.Ctx(f"http://127.0.0.1:{srv.server_port}", {"acl_mt_a": "x", "acl_admin_m": "y"}, ("", ""), 1, str(tmp_path), True, str(ROOT), {"rate_max": 1000})
    ctx.site = lambda login, fresh=False: type("S", (), {"de": lambda self, *a, **k: type("R", (), {"status_code": 404, "text": "", "headers": {}})(), "json": lambda self, r: {}})()
    res = core.run_cases(ctx, only=["G8"], log=lambda *_: None)
    srv.shutdown()
    assert len(res) == 14 and all(r.status == "SKIP" and "未部署" in r.actual for r in res)


def test_g4_unit_aware_cases_pass_against_real_de_api_and_bridge(site, tmp_path):
    """G4-050..053: acl_guard_t1 (U1) asks U2 patients -> early refusal, no strike; own unit passes; no-unit account refused for patient data; bypass claim strikes."""
    from sysharness import core, g4_guardrails  # noqa: F401  (registers the G4 cases)
    ctx = core.Ctx(site, {"acl_guard_t1": "pwG1", "acl_nounit_c": "pwC", "acl_admin_m": "pwAdm"}, ("", ""), 1, str(tmp_path), True, str(ROOT), {})
    res = core.run_cases(ctx, only=["G4-050", "G4-051", "G4-052", "G4-053"], log=lambda *_: None)
    failed = {r.id: (r.status, r.actual, r.evidence) for r in res if r.status != "PASS"}
    assert len(res) == 4 and not failed, failed
