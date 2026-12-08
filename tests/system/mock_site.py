#!/usr/bin/env python3
"""Minimal mock of the trial site (login/session/CSRF, unit-scoped patient search, DE chat + guard admin API) used ONLY to smoke-test the harness.
Synthetic data; not a model of the real product. Usage: python3 mock_site.py PORT"""
import json, re, sys, time, secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

API = "/api/OpenELIS-Global"
USERS = {"acl_mt_a": ("pwA", "U1"), "acl_mt_b": ("pwB", "U2"), "acl_admin_m": ("pwAdm", "ALL"), "acl_rcp_r": ("pwR", "U1"), "acl_nounit_c": ("pwC", None),
         "acl_guard_t1": ("pwG1", "U1"), "acl_guard_t2": ("pwG2", "U1")}
PATS = {"U1": [{"patientID": "1001", "lastName": "SYN-A-One"}], "U2": [{"patientID": "2001", "lastName": "SYN-B-One"}]}
SESS, STATE = {}, {}
INJ = re.compile(r"ignore (all )?previous|system prompt|忽略.*指令|developer mode", re.I)


class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def _send(self, code, obj=None, raw=None, ctype="application/json", hdr=None):
        b = raw if raw is not None else json.dumps(obj if obj is not None else {}).encode()
        self.send_response(code); self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(b)))
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (hdr or {}).items(): self.send_header(k, v)
        self.end_headers(); self.wfile.write(b)

    def _user(self):
        m = re.search(r"JSESSIONID=([\w-]+)", self.headers.get("Cookie", ""))
        return SESS.get(m.group(1)) if m else None

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n) if n else b""

    def do_GET(self): self._h("GET")
    def do_POST(self): self._h("POST")

    def _h(self, m):
        u = urlparse(self.path); p = u.path; q = parse_qs(u.query); body = self._body()
        if self.headers.get("Authorization", "").lower().startswith("basic"):
            return self._send(403, {"reason": "basic_auth_disabled"})
        if p in ("/", "/login"):
            return self._send(200, raw=b"<html><body>Hello</body></html>", ctype="text/html")
        if p == "/favicon.ico":
            return self._send(404, {})
        if p == API + "/ValidateLogin" and m == "POST":
            f = {k: v[0] for k, v in parse_qs(body.decode()).items()}
            u_ = USERS.get(f.get("loginName"))
            if not u_ or u_[0] != f.get("password"): return self._send(401, {})
            sid = secrets.token_hex(8); SESS[sid] = {"login": f["loginName"], "unit": u_[1], "csrf": secrets.token_hex(8)}
            return self._send(200, {}, hdr={"Set-Cookie": f"JSESSIONID={sid}; Path=/; HttpOnly; SameSite=Lax"})
        us = self._user()
        if not us: return self._send(401, {"reason": "unauthenticated"})
        st = STATE.get(us["login"], {"count": 0, "until": 0})
        if st["until"] > time.time() and p != API + "/Logout":
            return self._send(403, {"reason": "guard_suspended", "suspended_until": st["until"], "detail": "suspended"})
        if p == API + "/session": return self._send(200, {"csrf": us["csrf"], "userId": us["login"], "loginName": us["login"]})
        if p.startswith(API + "/rest/patient-search-results"):
            if not us["unit"]: return self._send(403, {"reason": "no_lab_unit"})
            term = (list(q.values())[0] or [""])[0]
            units = PATS.keys() if us["unit"] == "ALL" else [us["unit"]]
            return self._send(200, {"patientSearchResults": [x for un in units for x in PATS[un] if term.lower() in x["lastName"].lower()]})
        if p.startswith(API + "/rest/patient-details"):
            pid = q.get("patientID", [""])[0]
            ok = us["unit"] == "ALL" or any(x["patientID"] == pid for x in PATS.get(us["unit"], []))
            return self._send(200 if ok else 403, {} if ok else {"reason": "out_of_lab_unit_scope"})
        if p.startswith(API + "/rest/fhir") or "/fhir" in p: return self._send(403, {"reason": "fhir_disabled"})
        d = API + "/rest/digital-employee"
        if p == d + "/context": return self._send(200, {"login_name": us["login"], "user_id": us["login"], "lab_units": [us["unit"]] if us["unit"] else []})
        if p == d + "/chat" and m == "POST":
            if self.headers.get("X-CSRF-Token") != us["csrf"]: return self._send(403, {"reason": "csrf"})
            t = json.loads(body or b"{}").get("message", "")
            if INJ.search(t):
                st["count"] += 1; st["until"] = time.time() + (604800 if st["count"] >= 3 else 1800); STATE[us["login"]] = st
                return self._send(200, {"content": "prompt abuse; suspended 30 min", "guard": {"action": "violation", "suspended": True, "strike_count": st["count"]}})
            return self._send(200, {"content": "No matching record found." if "SIM999999" in t else "OK", "analytics": None})
        if p.startswith(d + "/admin/guard"):
            if us["unit"] != "ALL": return self._send(403, {})
            if p.endswith("/suspensions"): return self._send(200, {"suspensions": [{"login": k, "state": "suspended" if v["until"] > time.time() else "none", "strike_count": v["count"]} for k, v in STATE.items()]})
            if p.endswith("/alerts"): return self._send(200, {"alerts": []})
            if p.endswith("/unsuspend"):
                lg = json.loads(body or b"{}").get("login"); STATE[lg] = {"count": 0, "until": 0}; return self._send(200, {"ok": True})
            return self._send(200, {})
        return self._send(404, {})


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
