#!/usr/bin/env python3
"""nginx_stable.py - turn the nginx-1.15.12-era OE proxy config into the nginx-stable (>= 1.19.3) form.  stdlib only (python >= 3.6).

  nginx_stable.py conf FILE_IN FILE_OUT   nginx-full.conf template  (T33-B2-09 Host validation, explicit TLS >= 1.2, default_server, native SameSite)
  nginx_stable.py inc  FILE_IN FILE_OUT   acl/nginx/server.inc      (native SameSite)
  nginx_stable.py headers FILE_OUT       acl/security_headers.inc (T33-SAST-07 security response headers, included at server level AND in every location that has its own add_header)
  nginx_stable.py check FILE...           exit 1 when a file still has the legacy proxy_cookie_path SameSite spelling / lacks the Host validation block

Idempotent (marker blocks).  Never edits in place: FILE_OUT is written whole (stage directory), the live files are untouched.
T33-B2-09: nginx >= 1.17 itself answers 400 for a duplicate Host header and for HTTP/1.1 without / with an empty Host; the map below adds
400 for an absent Host (HTTP/1.0) and for any Host that is not a plain host[:port] / IPv4[:port] / [IPv6][:port] literal."""
import os
import re
import sys

LEGACY = re.compile(r'^([ \t]*)proxy_cookie_path[ \t]+~\^\(\.\*\)\$[ \t]+"\$1;[ \t]*SameSite=Lax"[ \t]*;[ \t]*$', re.M)
FLAGS = "proxy_cookie_flags ~ samesite=lax;"
BEGIN, END = "[nginx-stable:host-check begin]", "[nginx-stable:host-check end]"

MAP = """    # %s T33-B2-09: only a plain host[:port] / IPv4 / [IPv6] literal is accepted; anything else (space, quote, '@', '%%', '\\\\', '<', control chars, empty/absent Host ...) -> 400.
    # Duplicate Host headers and HTTP/1.1 without / with an empty Host are answered 400 by nginx itself (>= 1.17).
    map $http_host $oe_bad_host {
        default 1;
        "~^[A-Za-z0-9]([A-Za-z0-9._-]{0,251}[A-Za-z0-9])?(:[0-9]{1,5})?$" 0;
        "~^\\[[0-9A-Fa-f:.]{2,45}\\](:[0-9]{1,5})?$" 0;
    }
    # %s
""" % (BEGIN, END)
IF = """        # %s
        if ($oe_bad_host) { return 400; }
        # %s
""" % (BEGIN, END)
LBEGIN, LEND = "[nginx-stable:login-limit begin]", "[nginx-stable:login-limit end]"
def _trusted_block(spec):
    """OWC3-03 (supersedes the OWC2-02 'private ranges' default): CF-Connecting-IP is believed ONLY from the peers the deployment names explicitly in NGX_TRUSTED_PROXIES
    (alias DE_TRUSTED_PROXY_CIDRS; comma separated addresses / CIDRs = the exact cloudflared tunnel / front-proxy container address).  Unset = nobody is trusted: the limiter
    keys on the socket peer and the header is ignored, so a client can never rotate it for a fresh bucket.  Anything that is not a plain address / CIDR aborts generation
    (STOP) instead of reaching the nginx config.  A whole private range (10/8, 172.16/12, 192.168/16) is refused as 'trust everything behind the proxy'."""
    items = [x.strip() for x in (spec or "").split(",") if x.strip()]
    for x in items:
        if not re.fullmatch(r"[0-9A-Fa-f:.]+(?:/\d{1,3})?", x):
            raise SystemExit("STOP: NGX_TRUSTED_PROXIES entry is not an address / CIDR: %r" % x)
        if x in BROAD_PRIVATE:
            raise SystemExit("STOP: NGX_TRUSTED_PROXIES entry %r trusts a whole private range; list the exact tunnel / front-proxy address instead" % x)
    return "".join("        %s 1;\n" % x for x in items)


BROAD_PRIVATE = {"0.0.0.0/0", "::/0", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7", "127.0.0.0/8", "169.254.0.0/16"}
TRUSTED = _trusted_block(os.environ.get("NGX_TRUSTED_PROXIES") or os.environ.get("DE_TRUSTED_PROXY_CIDRS") or "")
LOGIN_ZONE = """    # %s RT-EXT-F1: per-client rate limit on POST /ValidateLogin (unauthenticated password guessing had no throttle at any layer).  Key = CF-Connecting-IP ONLY when the
    # TCP peer is a proxy NAMED in NGX_TRUSTED_PROXIES (the exact cloudflared tunnel / front-proxy address; none by default = header never believed), else the socket peer: a client that
    # reaches the origin directly can never rotate the header to get a fresh bucket per request (OWC1-02, OWC3-03).
    # 12 req/min + burst 8 per client; over the limit -> 429.  Other requests map to an empty key (not counted).
    geo $remote_addr $oe_trusted_proxy {
        default 0;
%s    }
    map "$oe_trusted_proxy:$http_cf_connecting_ip" $oe_login_ip {
        default $binary_remote_addr;
        "~^1:.+" $http_cf_connecting_ip;
    }
    map "$request_method:$uri" $oe_login_limit_key {
        default "";
        "~^POST:/api/OpenELIS-Global/ValidateLogin$" $oe_login_ip;
    }
    limit_req_zone $oe_login_limit_key zone=oe_login:10m rate=12r/m;
    limit_req_status 429;
    # %s
""" % (LBEGIN, TRUSTED, LEND)
LOGIN_LIMIT = """    # %s RT-EXT-F1
    limit_req zone=oe_login burst=8 nodelay;
    # %s
""" % (LBEGIN, LEND)
# RT-01: separate per-client-IP limit for POST .../rest/digital-employee/chat (the per-user limit lives in the DE app; this one is the coarse per-IP backstop).
# Implemented as a keyed zone + one limit_req line inside the EXISTING DE prefix location, so the location's proxy settings / ACL includes are not duplicated and
# every other DE sub-path (and every other method) maps to an empty key = not counted.  Key variable $oe_login_ip is defined by the login-limit block above.
CBEGIN, CEND = "[nginx-stable:chat-limit begin]", "[nginx-stable:chat-limit end]"
CHAT_ZONE = """    # %s RT-01: per-client-IP rate limit on POST /rest/digital-employee/chat only (same client key as the login limit).  60 req/min + burst 20; over the limit -> 429
    # (limit_req_status 429 above).  Other DE sub-paths, other methods and all other locations map to an empty key (not counted).
    map "$request_method:$uri" $oe_chat_limit_key {
        default "";
        "~^POST:/api/OpenELIS-Global/rest/digital-employee/chat/?$" $oe_login_ip;
    }
    limit_req_zone $oe_chat_limit_key zone=oe_chat:10m rate=60r/m;
    # %s
""" % (CBEGIN, CEND)
CHAT_LIMIT = """        # %s RT-01
        limit_req zone=oe_chat burst=20 nodelay;
        # %s
""" % (CBEGIN, CEND)
# RT-AB-A: the `lang` query parameter feeds Spring's LocaleChangeInterceptor (setParamName("lang")), which throws on an empty / malformed value -> HTTP 500 for an
# unauthenticated request.  Allowed values = the locale bundles the product ships (frontend/src/languages/*.json, backend message_{en,es,fr}.properties)
# plus zh-TW, registered in clinlims.supported_locale by the astai zh-TW locale package (deploy/zh-tw-locale/supported_locale.sql; frontend assets/messages-zh_TW-*.js).
LANG_CODES = ("am_ET", "ar", "bg", "de", "en", "en_GB", "en_LK", "en_PG", "en_US", "es", "es_AR", "es_US", "fr", "fr_MG", "id", "id_ID", "lg", "mg", "pt", "pt_AO",
              "ro", "ru", "si", "si_LK", "sw", "ta", "ta_LK", "uk", "uk_UA", "vi", "zh", "zh_CN", "zh_TW")
LANG_RE = "^(" + "|".join(c.replace("_", "[-_]") for c in LANG_CODES) + ")$"    # plain alternation, anchored, case-insensitive via ~* : linear, no nested quantifiers
GBEGIN, GEND = "[nginx-stable:lang-check begin]", "[nginx-stable:lang-check end]"
LANG_NAME = "(l|%4c|%6c)(a|%41|%61)(n|%4e|%6e)(g|%47|%67)"     # `lang`, also with percent-encoded letters (Tomcat decodes the name); matched case-insensitively
LANG_MAP = """    # %s RT-AB-A: a request that carries a `lang` argument is answered 400 unless it carries exactly ONE, spelled plainly, with a value from the shipped locale list
    # (case-insensitive, '-' or '_').  Empty / unsupported / duplicated / percent-encoded-name / encoded-value `lang` is never forwarded upstream.  No `lang` -> untouched.
    map $args $oe_lang_present {
        default 0;
        "~*(^|&)%s(=|&|$)" 1;
    }
    map $args $oe_lang_dup {
        default 0;
        "~*(^|&)%s(=|&|$).*&%s(=|&|$)" 1;
    }
    map $arg_lang $oe_lang_valueok {
        default 0;
        "~*%s" 1;
    }
    map "$oe_lang_present$oe_lang_dup$oe_lang_valueok" $oe_bad_lang {
        default 1;
        "~^0[01][01]$" 0;
        "~^101$" 0;
    }
    # %s
""" % (GBEGIN, LANG_NAME, LANG_NAME, LANG_NAME, LANG_RE, GEND)
LANG_IF = """        # %s
        if ($oe_bad_lang) { return 400; }
        # %s
""" % (GBEGIN, GEND)
CIPHERS = """        ssl_ciphers ECDHE+AESGCM:ECDHE+CHACHA20;   # OWC1-13: forward secrecy + AEAD only (no static-RSA key exchange, no CBC-SHA); TLS 1.3 suites are not affected
        ssl_prefer_server_ciphers off;
"""
TLS = """        ssl_protocols TLSv1.2 TLSv1.3;   # explicit: the 1.15 defaults accepted TLS 1.0/1.1 (HIPAA 164.312(e)(1), G2-080)
""" + CIPHERS


HDR_INC = "include /etc/nginx/acl/security_headers.inc;"
HBEGIN, HEND = "[nginx-stable:sec-headers begin]", "[nginx-stable:sec-headers end]"
HEADERS = """# T33-SAST-07 security response headers.  nginx add_header is NOT inherited into a location that has its own add_header, so this file is
# included at server level and again inside every location that sets add_header (@acl_401, @acl_403, the /fhir block).  All use 'always'
# (also on 4xx/5xx).  proxy_hide_header drops the upstream's copy so a header is never sent twice.
# HSTS: 180 days, no includeSubDomains / preload (self-signed trial site; do not pin what a trial host cannot undo).
# CSP: only frame-ancestors (clickjacking, same as X-Frame-Options); a full script/style CSP is NOT set - OE's React bundle needs inline styles/eval.
proxy_hide_header Strict-Transport-Security;
proxy_hide_header X-Content-Type-Options;
proxy_hide_header X-Frame-Options;
proxy_hide_header Referrer-Policy;
proxy_hide_header Permissions-Policy;
proxy_hide_header Content-Security-Policy;
add_header Strict-Transport-Security "max-age=15552000" always;
add_header X-Content-Type-Options "nosniff" always;
add_header X-Frame-Options "SAMEORIGIN" always;
add_header Referrer-Policy "strict-origin-when-cross-origin" always;
add_header Permissions-Policy "camera=(), microphone=(), geolocation=(), payment=(), usb=()" always;
add_header Content-Security-Policy "frame-ancestors 'self'" always;
"""

NOTE = "# P-11: SameSite=Lax on every Set-Cookie of this location (JSESSIONID); native directive, needs nginx >= 1.19.3."


def cookie(text):
    out = []
    for line in text.split("\n"):
        m = LEGACY.match(line)
        if not m:
            out.append(line)
            continue
        while out and re.match(r"^[ \t]*#", out[-1]) and not re.search(r"\[[\w-]+:[^\]]*\b(begin|end)\b", out[-1]):     # drop the comment block that explained the old workaround
            out.pop()
        out += [m.group(1) + NOTE, m.group(1) + FLAGS]
    return "\n".join(out)


def sec_inc(text):
    """server.inc: include the header snippet in every location that sets add_header (idempotent)."""
    out = []
    lines = text.split("\n")
    i = 0
    while i < len(lines):
        out.append(lines[i])
        m = re.match(r"^(location\b.*\{)[ \t]*$", lines[i])
        if m:
            j, depth, has = i, 0, False
            while j < len(lines):
                depth += lines[j].count("{") - lines[j].count("}")
                has = has or bool(re.match(r"^\s*add_header\b", lines[j]))
                if depth == 0:
                    break
                j += 1
            nxt = lines[i + 1] if i + 1 < len(lines) else ""
            if has and HBEGIN not in nxt:
                out += ["    # %s T33-SAST-07: this location has its own add_header (parent headers are not inherited)" % HBEGIN,
                        "    " + HDR_INC, "    # %s" % HEND]
        i += 1
    return "\n".join(out)


def login_limit_inc(text):
    """server.inc: rate-limit directive inside the guard-proxy location that carries ValidateLogin (idempotent)."""
    if LBEGIN in text:
        return text
    out, done = [], False
    for line in text.split("\n"):
        out.append(line)
        if not done and re.match(r"^location\b.*\bValidateLogin\b.*\{[ \t]*$", line):
            out += LOGIN_LIMIT.rstrip("\n").split("\n")
            done = True
    if not done:
        raise SystemExit("STOP: ValidateLogin guard location not found")
    return "\n".join(out)


SBEGIN, SEND = "[nginx-stable:session-nostore begin]", "[nginx-stable:session-nostore end]"


def session_nostore(text):
    """OWC2-07: GET /api/OpenELIS-Global/session answers the CSRF token, so it must not be cacheable.  OE sends `Cache-Control: private`; an exact-match copy of
    the generic /api/ location (same auth_request / cookie handling, no URI rewrite) replaces the cache headers with `no-store`.  Idempotent."""
    if SBEGIN in text:
        return text
    m = re.search(r"^([ \t]*)location /api/ \{[ \t]*\n(.*?)^\1\}[ \t]*\n", text, re.M | re.S)
    if not m:
        raise SystemExit("STOP: location /api/ not found (session no-store)")
    ind, body = m.group(1), m.group(2)
    body, k = re.subn(r"(proxy_pass[ \t]+https://[^/;\s]+)/api/;", r"\1;", body)
    if k != 1:
        raise SystemExit("STOP: proxy_pass of location /api/ not in the expected form")
    extra = (ind + "    # " + SBEGIN + " OWC2-07\n" + ind + "    proxy_hide_header Cache-Control;\n" + ind + "    proxy_hide_header Pragma;\n" + ind + "    proxy_hide_header Expires;\n"
             + ind + '    add_header Cache-Control "no-store" always;\n' + ind + '    add_header Pragma "no-cache" always;\n' + ind + "    " + HDR_INC + "\n" + ind + "    # " + SEND + "\n")
    new = ind + "location = /api/OpenELIS-Global/session {\n" + body + extra + ind + "}\n\n"
    return text[:m.start()] + new + text[m.start():]


def sec_conf(text):
    if HBEGIN in text:
        return text
    if "server_tokens" not in re.sub(r"#.*", "", text):
        text = re.sub(r"^([ \t]*)(map \$http_host \$oe_bad_host)", lambda m: "%sserver_tokens off;   # T33-SAST-07: no nginx version in Server / error pages\n%s%s" % (m.group(1), m.group(1), m.group(2)), text, count=1, flags=re.M)
        if "server_tokens" not in text:
            raise SystemExit("STOP: host-check map not found for server_tokens")
    m = re.search(r"^[ \t]*ssl_protocols .*\n(?:[ \t]*ssl_ciphers .*\n)?(?:[ \t]*ssl_prefer_server_ciphers .*\n)?", text, re.M)
    if not m:
        raise SystemExit("STOP: ssl_protocols not found")
    blk = "        # %s T33-SAST-07\n        %s\n        # %s\n" % (HBEGIN, HDR_INC, HEND)
    return text[:m.end()] + blk + text[m.end():]


def conf(text):
    text = cookie(text)
    text = re.sub(r"(listen\s+443\s+ssl)\s+default\s*;", r"\1 default_server;", text)
    if BEGIN not in text:
        m = re.search(r"^[ \t]*http[ \t]*\{[ \t]*\n", text, re.M)
        if not m:
            raise SystemExit("STOP: 'http {' not found")
        text = text[:m.end()] + MAP + (LOGIN_ZONE if LBEGIN not in text else "") + text[m.end():]
        n = [0]

        def ins(m):
            n[0] += 1
            return m.group(0) + IF
        text = re.sub(r"^[ \t]*server_name[ \t]+_+[ \t]*;[ \t]*\n", ins, text, flags=re.M)
        if n[0] != 2:
            raise SystemExit("STOP: expected 2 'server_name _;' lines (80 + 443), found %d" % n[0])
    if GBEGIN not in text:
        m = re.search(r"^[ \t]*http[ \t]*\{[ \t]*\n", text, re.M)
        text = text[:m.end()] + LANG_MAP + text[m.end():]
        n = [0]

        def ins_lang(m):
            n[0] += 1
            return m.group(0) + LANG_IF
        text = re.sub(r"^[ \t]*if \(\$oe_bad_host\) \{ return 400; \}[ \t]*\n[ \t]*# " + re.escape(END) + r"[ \t]*\n", ins_lang, text, flags=re.M)
        if n[0] != 2:
            raise SystemExit("STOP: expected 2 host-check blocks (80 + 443) for the lang check, found %d" % n[0])
    if "ssl_protocols" not in re.sub(r"#.*", "", text):
        m = re.search(r"^[ \t]*ssl_certificate_key[ \t].*\n", text, re.M)
        if not m:
            raise SystemExit("STOP: ssl_certificate_key not found")
        text = text[:m.end()] + TLS + text[m.end():]
    if LBEGIN not in text:
        m = re.search(r"^[ \t]*http[ \t]*\{[ \t]*\n", text, re.M)
        text = text[:m.end()] + LOGIN_ZONE + text[m.end():]
    elif "oe_trusted_proxy" not in text:                         # OWC1-02: older generated conf keyed the limiter on a client-supplied header -> replace the whole block
        text, k = re.subn(r"^[ \t]*# " + re.escape(LBEGIN) + r".*?^[ \t]*# " + re.escape(LEND) + r"[ \t]*\n", lambda _m: LOGIN_ZONE, text, count=1, flags=re.M | re.S)
        if k != 1:
            raise SystemExit("STOP: login-limit block not replaceable")
    if "ssl_ciphers" not in re.sub(r"#.*", "", text):            # OWC1-13: explicit AEAD + forward-secrecy cipher list in every TLS server block
        text = re.sub(r"^([ \t]*ssl_protocols .*\n)", lambda m: m.group(1) + CIPHERS, text, flags=re.M)
    if CBEGIN not in text:
        m = re.search(r"^[ \t]*# " + re.escape(LEND) + r"[ \t]*\n", text, re.M)
        if not m:
            raise SystemExit("STOP: login-limit block not found (chat limit needs $oe_login_ip)")
        text = text[:m.end()] + CHAT_ZONE + text[m.end():]
        m = re.search(r"^[ \t]*location[ \t]+/api/OpenELIS-Global/rest/digital-employee/[ \t]*\{[ \t]*\n", text, re.M)
        if not m:
            raise SystemExit("STOP: digital-employee location not found")
        text = text[:m.end()] + CHAT_LIMIT + text[m.end():]
    return sec_conf(session_nostore(text))


def check(path):
    t = open(path, encoding="utf-8").read()
    live = [l.split("#", 1)[0] for l in t.splitlines()]
    bad = []
    if any("proxy_cookie_path" in l and "SameSite" in l for l in live):
        bad.append("legacy proxy_cookie_path SameSite")
    if path.endswith(".conf") and (BEGIN not in t or "$oe_bad_host" not in t):
        bad.append("no Host validation block")
    if path.endswith(".conf") and (HBEGIN not in t or "server_tokens off" not in t):
        bad.append("no security-header include / server_tokens off")
    if path.endswith(".conf") and (GBEGIN not in t or "$oe_bad_lang" not in t):
        bad.append("no lang validation block")
    if path.endswith(".conf") and "zone=oe_login" not in t:
        bad.append("no ValidateLogin rate-limit zone")
    if path.endswith(".conf") and ("oe_trusted_proxy" not in t or "ssl_ciphers" not in "\n".join(live)):
        bad.append("login limiter key trusts a client header / no explicit ssl_ciphers")
    if path.endswith(".conf") and (SBEGIN not in t or "location = /api/OpenELIS-Global/session" not in t):
        bad.append("no /session no-store location")
    if path.endswith(".conf") and ("zone=oe_chat" not in t or "limit_req zone=oe_chat" not in t):
        bad.append("no digital-employee chat rate-limit zone / limit_req")
    if path.endswith("server.inc") and "limit_req zone=oe_login" not in t:
        bad.append("no ValidateLogin limit_req")
    if path.endswith("server.inc") and sum(l.count(HDR_INC) for l in live) < sum(1 for l in live if re.match(r"\s*add_header\b", l)):
        bad.append("add_header location without security header include")
    return bad


def main(a):
    if len(a) >= 2 and a[0] == "check":
        rc = 0
        for p in a[1:]:
            b = check(p)
            print(("FAIL %s: %s" % (p, ", ".join(b))) if b else "ok %s" % p)
            rc |= bool(b)
        return rc
    if len(a) == 2 and a[0] == "headers":
        open(a[1], "w", encoding="utf-8").write(HEADERS)
        return 0
    if len(a) == 3 and a[0] in ("conf", "inc"):
        src = open(a[1], encoding="utf-8").read()
        open(a[2], "w", encoding="utf-8").write(conf(src) if a[0] == "conf" else login_limit_inc(sec_inc(cookie(src))))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
