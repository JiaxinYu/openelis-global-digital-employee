#!/usr/bin/env python3
"""check_login_audit.py - live check for the login-audit package (stdlib only, python 3.6+).  Used by apply.sh after the stack is up.

Logs in with a synthetic NON-admin test account (password read from the `login=password` credentials file, NEVER printed) through the public edge, with a marker User-Agent and a
documentation-range CF-Connecting-IP, then checks in the sidecar's JSONL audit file that
  * a LOGIN row exists for that account with login_result=success, the marker User-Agent, a 32-hex session_hash (no cookie / password anywhere in the row),
  * its client_ip equals the forwarded address when the edge's peer is a trusted proxy (it is on the box and behind front-proxy) - otherwise the peer address is accepted and reported,
  * the JSONL hash chain verifies (the sidecar's own audit.verify).
Then it logs out (clears the sidecar's session state).   Exit: 0 PASS | 1 FAIL | 2 SKIP (no credential / login failed / audit file unreadable - caller decides) | 3 usage.
usage: check_login_audit.py --base URL --creds FILE --audit-file FILE --sidecar-dir DIR [--login acl_guard_t1] [--insecure]"""
import argparse, http.cookiejar, json, os, ssl, sys, time, urllib.error, urllib.parse, urllib.request

API = "/api/OpenELIS-Global"
FWD_IP = "192.0.2.77"          # RFC 5737 documentation address


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k): return None


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True); ap.add_argument("--creds", required=True); ap.add_argument("--audit-file", required=True); ap.add_argument("--sidecar-dir", required=True)
    ap.add_argument("--login", default="acl_guard_t1"); ap.add_argument("--insecure", action="store_true")
    a = ap.parse_args(argv)
    pw = None
    try:
        for ln in open(a.creds, encoding="utf-8"):
            k, _, v = ln.rstrip("\n").partition("=")
            if k.strip() == a.login and v: pw = v
    except OSError:
        pass
    if not pw:
        print("SKIP no credential line for %s" % a.login); return 2
    jar = http.cookiejar.CookieJar(); handlers = [urllib.request.HTTPCookieProcessor(jar), NoRedirect()]
    if a.insecure:
        ctx = ssl.create_default_context(); ctx.check_hostname = False; ctx.verify_mode = ssl.CERT_NONE; handlers.append(urllib.request.HTTPSHandler(context=ctx))
    op = urllib.request.build_opener(*handlers)
    marker = "login-audit-verify/1.0 %d" % int(time.time())
    def req(method, path, data=None, hdr=None):
        h = {"User-Agent": marker, "CF-Connecting-IP": FWD_IP, "Accept": "application/json"}; h.update(hdr or {})
        body = urllib.parse.urlencode(data).encode() if data is not None else None
        if body: h["Content-Type"] = "application/x-www-form-urlencoded"
        try:
            r = op.open(urllib.request.Request(a.base.rstrip("/") + path, data=body, headers=h, method=method), timeout=30); return r.status, r.read()
        except urllib.error.HTTPError as e: return e.code, e.read()
        except Exception as e: return 0, str(e).encode()
    c, _ = req("POST", API + "/ValidateLogin?apiCall=true", {"loginName": a.login, "password": pw})
    if c != 200:
        print("SKIP login of %s failed (http=%s)" % (a.login, c)); return 2
    c, b = req("GET", API + "/session")
    try: sess = json.loads(b.decode())
    except Exception: sess = {}
    if not sess.get("authenticated"):
        print("SKIP session after login is not authenticated (http=%s)" % c); return 2
    time.sleep(1.5)                                   # the row is written before the response; give a slow volume a moment
    row = None
    try:
        for ln in open(a.audit_file, encoding="utf-8"):
            if marker in ln:
                r = json.loads(ln)
                if r.get("action") == "LOGIN" and r.get("user_agent") == marker: row = r
    except FileNotFoundError:
        row = None                                    # login worked but the gateway wrote no audit file at all: that IS the failure this check exists for
    except OSError as e:
        print("SKIP audit file unreadable: %s" % e); return 2
    bad = []
    if row is None: bad.append("no LOGIN row with the marker User-Agent")
    else:
        if row.get("login_result") != "success" or (row.get("who") or {}).get("login_name", "").lower() != a.login.lower(): bad.append("row is not a success row of %s" % a.login)
        sh = row.get("session_hash") or ""
        if len(sh) != 32 or any(ch not in "0123456789abcdef" for ch in sh): bad.append("session_hash is not a 32-hex digest")
        blob = json.dumps(row)
        if pw in blob or "JSESSIONID" in blob: bad.append("row contains a password or cookie text")
        ip = row.get("client_ip")
        print("row: client_ip=%s peer_ip=%s ua_ok=%s result=%s" % (ip, row.get("peer_ip"), row.get("user_agent") == marker, row.get("login_result")))
        if ip != FWD_IP:
            print("NOTE client_ip is %s, not the forwarded %s: the edge peer is not in ACL_TRUSTED_PROXIES (set ACL_TRUSTED_PROXIES if nginx sits behind another proxy)" % (ip, FWD_IP))
            if not ip: bad.append("client_ip empty")
    sys.dont_write_bytecode = True       # never leave __pycache__ in the sidecar tree (rollback compares it byte-for-byte)
    sys.path.insert(0, a.sidecar_dir)
    try:
        import audit
        ok, n, msg = audit.verify(a.audit_file); print("jsonl chain: " + msg)
        if not ok: bad.append("JSONL hash chain broken")
    except Exception as e:
        bad.append("cannot verify JSONL chain: %s" % type(e).__name__)
    req("POST", API + "/Logout", None, {"X-CSRF-Token": sess.get("csrf") or ""})
    for x in bad: print("FAIL " + x)
    if not bad: print("PASS login row + hash chain")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
