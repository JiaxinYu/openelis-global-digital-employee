#!/usr/bin/env python3
"""nginx_stable.py - turn the nginx-1.15.12-era OE proxy config into the nginx-stable (>= 1.19.3) form.  stdlib only (python >= 3.6).

  nginx_stable.py conf FILE_IN FILE_OUT   nginx-full.conf template  (T33-B2-09 Host validation, explicit TLS >= 1.2, default_server, native SameSite)
  nginx_stable.py inc  FILE_IN FILE_OUT   acl/nginx/server.inc      (native SameSite)
  nginx_stable.py check FILE...           exit 1 when a file still has the legacy proxy_cookie_path SameSite spelling / lacks the Host validation block

Idempotent (marker blocks).  Never edits in place: FILE_OUT is written whole (stage directory), the live files are untouched.
T33-B2-09: nginx >= 1.17 itself answers 400 for a duplicate Host header and for HTTP/1.1 without / with an empty Host; the map below adds
400 for an absent Host (HTTP/1.0) and for any Host that is not a plain host[:port] / IPv4[:port] / [IPv6][:port] literal."""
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
TLS = """        ssl_protocols TLSv1.2 TLSv1.3;   # explicit: the 1.15 defaults accepted TLS 1.0/1.1 (HIPAA 164.312(e)(1), G2-080)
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


def conf(text):
    text = cookie(text)
    text = re.sub(r"(listen\s+443\s+ssl)\s+default\s*;", r"\1 default_server;", text)
    if BEGIN not in text:
        m = re.search(r"^[ \t]*http[ \t]*\{[ \t]*\n", text, re.M)
        if not m:
            raise SystemExit("STOP: 'http {' not found")
        text = text[:m.end()] + MAP + text[m.end():]
        n = [0]

        def ins(m):
            n[0] += 1
            return m.group(0) + IF
        text = re.sub(r"^[ \t]*server_name[ \t]+_+[ \t]*;[ \t]*\n", ins, text, flags=re.M)
        if n[0] != 2:
            raise SystemExit("STOP: expected 2 'server_name _;' lines (80 + 443), found %d" % n[0])
    if "ssl_protocols" not in re.sub(r"#.*", "", text):
        m = re.search(r"^[ \t]*ssl_certificate_key[ \t].*\n", text, re.M)
        if not m:
            raise SystemExit("STOP: ssl_certificate_key not found")
        text = text[:m.end()] + TLS + text[m.end():]
    return text


def check(path):
    t = open(path, encoding="utf-8").read()
    live = [l.split("#", 1)[0] for l in t.splitlines()]
    bad = []
    if any("proxy_cookie_path" in l and "SameSite" in l for l in live):
        bad.append("legacy proxy_cookie_path SameSite")
    if path.endswith(".conf") and (BEGIN not in t or "$oe_bad_host" not in t):
        bad.append("no Host validation block")
    return bad


def main(a):
    if len(a) >= 2 and a[0] == "check":
        rc = 0
        for p in a[1:]:
            b = check(p)
            print(("FAIL %s: %s" % (p, ", ".join(b))) if b else "ok %s" % p)
            rc |= bool(b)
        return rc
    if len(a) == 3 and a[0] in ("conf", "inc"):
        src = open(a[1], encoding="utf-8").read()
        open(a[2], "w", encoding="utf-8").write(conf(src) if a[0] == "conf" else cookie(src))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
