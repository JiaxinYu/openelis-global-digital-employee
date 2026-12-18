#!/usr/bin/env python3
"""superseded-ui-1218 v1: (1) 'sign in again' button  (2) time + IP of the sign-in that replaced this session.
Usage: patch_superseded_ui_v1.py <astai-trial dir> <out dir>      (read-only on <astai-trial dir>; writes patched copies to <out dir>)
Every replacement is guarded: the old text must occur exactly once, or the new text must already be there (idempotent)."""
import os, sys, io

SRC, OUT = sys.argv[1], sys.argv[2]
os.makedirs(OUT, exist_ok=True)

def rd(p): return io.open(p, encoding="utf-8", newline="").read()
def wr(name, s): io.open(os.path.join(OUT, name), "w", encoding="utf-8", newline="").write(s)

def sub_once(s, old, new, tag):
    if new in s and old not in s: return s                 # already applied
    if s.count(old) != 1: sys.exit("PATCH FAIL (%s): anchor occurs %d times" % (tag, s.count(old)))
    return s.replace(old, new)

# ───────────── 1. login_audit.py : /gw-session/superseded (info) + /gw-session/relogin (clear stale cookie) ─────────────
la = rd(os.path.join(SRC, "acl/sidecar/login_audit.py"))
la = sub_once(la, 'MSG_ZH, MSG_EN = "您的帳號已在其他地方登入", "Your account was signed in elsewhere"\n',
'''MSG_ZH, MSG_EN = "您的帳號已在其他地方登入", "Your account was signed in elsewhere"
# [superseded-ui:begin const]
SESSION_BASE = "/api/OpenELIS-Global/gw-session"
SHOW_SUP_IP = _flag("ACL_SUPERSEDED_SHOW_IP", True)         # show the IP of the sign-in that replaced the session (only ever to the holder of the replaced session cookie)
# [superseded-ui:end const]
''', "la-const")
la = sub_once(la, '''# ───────────── account lockout (OWC1-03) ─────────────
''', '''# [superseded-ui:begin handler]
_SES_HDR = [("Cache-Control", "no-store"), ("Pragma", "no-cache"), ("X-Content-Type-Options", "nosniff"), ("Content-Type", "application/json")]
_EXPIRE_COOKIE = "JSESSIONID=; Path=/api/OpenELIS-Global; Max-Age=0; Expires=Thu, 01 Jan 1970 00:00:00 GMT; Secure; HttpOnly; SameSite=Lax"


def session_info(method, path, headers):
    """Pages under /api/OpenELIS-Global/gw-session/ (nginx passes them straight to the sidecar).  Returns (status, headers, body bytes).  Never raises.
    GET  /superseded : what replaced THIS browser's session ({"superseded":true,"at":<epoch s>,"ip":"..."}).  Keyed by the sha256 of the presented JSESSIONID, so only the
                       holder of the replaced session cookie can read it; any other cookie (or none) gets {"superseded":false}.
    POST /relogin    : expires the stale JSESSIONID cookie in the browser (only when that session really was replaced) so the login page can load again.  Needs the header
                       X-Astai-Relogin: 1 (a cross-site form post cannot send it).  Changes nothing on the server."""
    try:
        p = path.split("?")[0].rstrip("/")
        sub = p[len(SESSION_BASE):] if p.startswith(SESSION_BASE) else None
        if sub not in ("/superseded", "/relogin"):
            return 404, _SES_HDR, b'{"error":"not_found"}'
        cookie = (headers or {}).get("Cookie", "")
        e = check_superseded("/gw-session", cookie) if SINGLE_SESSION else None
        if sub == "/superseded":
            if method not in ("GET", "HEAD"):
                return 405, _SES_HDR + [("Allow", "GET, HEAD")], b'{"error":"method_not_allowed"}'
            if not e:
                return 200, _SES_HDR, b'{"superseded":false}'
            doc = {"superseded": True, "at": int(e.get("ts", 0)), "ip": (e.get("new_ip") or "") if SHOW_SUP_IP else "", "message_zh": MSG_ZH, "message_en": MSG_EN}
            return 200, _SES_HDR, json.dumps(doc, ensure_ascii=False).encode("utf-8")
        if method != "POST":
            return 405, _SES_HDR + [("Allow", "POST")], b'{"error":"method_not_allowed"}'
        if (headers or {}).get("X-Astai-Relogin", "") != "1":
            return 400, _SES_HDR, b'{"error":"bad_request"}'
        if not e:
            return 409, _SES_HDR, b'{"ok":false,"cleared":false}'
        return 200, _SES_HDR + [("Set-Cookie", _EXPIRE_COOKIE)], b'{"ok":true,"cleared":true}'
    except Exception as ex:      # noqa: BLE001
        print("superseded-ui session_info failed:", type(ex).__name__, file=sys.stderr, flush=True)
        return 500, _SES_HDR, b'{"error":"internal"}'
# [superseded-ui:end handler]


# ───────────── account lockout (OWC1-03) ─────────────
''', "la-handler")
wr("login_audit.py", la)

# ───────────── 2. app.py : route /gw-session/* to login_audit.session_info ─────────────
ap = rd(os.path.join(SRC, "acl/sidecar/app.py"))
ap = sub_once(ap, '''        auth_mode = self.path.startswith("/_acl/auth")
        raw_uri = self.headers.get("X-Original-URI") if auth_mode else self.path
''', '''        # [superseded-ui:begin route]
        _sp = self.path.split("?")[0].rstrip("/")
        if _sp == login_audit.SESSION_BASE or _sp.startswith(login_audit.SESSION_BASE + "/"):     # nginx location ^~ /api/OpenELIS-Global/gw-session
            n = parse_content_length(self.headers)
            if n is None or n > 1024:
                self.close_connection = True
                return self._send(400, b'{"error":"bad_request"}')
            if n: self.rfile.read(n)
            st, hd, out = login_audit.session_info(method, self.path, hdrs_from(self.headers))
            return self._send(st, out, hd)
        # [superseded-ui:end route]
        auth_mode = self.path.startswith("/_acl/auth")
        raw_uri = self.headers.get("X-Original-URI") if auth_mode else self.path
''', "app-route")
wr("app.py", ap)

# ───────────── 3. nginx server.inc (the mfa stage that the proxy reads now) ─────────────
for stage in ("nginx-stable-mfa-1211",):
    ng = rd(os.path.join(SRC, stage, "acl/server.inc"))
    ng = sub_once(ng, '''# [mfa:end location]
''', '''# [mfa:end location]

# [superseded-ui:begin location]
# Who replaced my session (time / IP) and "sign in again" (expires the stale cookie).  Served by the sidecar itself; same cookie-path reasoning as gw-mfa.
location ^~ /api/OpenELIS-Global/gw-session {
    set $acl_up http://access-gateway:8080;
    proxy_pass $acl_up;
    proxy_http_version 1.1;
    proxy_set_header Connection "";
    proxy_set_header Host $http_host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For "$proxy_add_x_forwarded_for";
    proxy_set_header CF-Connecting-IP $http_cf_connecting_ip;
    client_max_body_size 1k;
}
# [superseded-ui:end location]
''', "nginx-location")
    wr("server.inc", ng)

# ───────────── 4. fe-dist/index.html : astai-session-notice v1 -> v2 ─────────────
ix = rd(os.path.join(SRC, "fe-dist/index.html"))
B, E = "<!-- astai-session-notice:begin -->", "<!-- astai-session-notice:end -->"
if ix.count(B) != 1 or ix.count(E) != 1: sys.exit("PATCH FAIL (index): notice markers")
new_block = io.open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "session_notice_v2.html"), encoding="utf-8", newline="").read().rstrip("\n")
a, b = ix.index(B), ix.index(E) + len(E)
ix = ix[:a] + new_block + ix[b:]
wr("index.html", ix)
print("OK: wrote login_audit.py app.py server.inc index.html ->", OUT)
