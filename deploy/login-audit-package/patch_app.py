#!/usr/bin/env python3
"""patch_app.py - idempotent, anchor-based hooks for files the login-audit package does not own (stdlib only, python 3.6+; the Mac ships 3.9).

  patch_app.py apply|remove|check|lint <kind> <file>      (lint: nginx-server only - offline brace / semicolon / quote balance check, NOT a replacement for nginx -t)
         kind = sidecar-app | audit-tool | de-main | nginx-server | dockerfile | de-store-purpose
  apply   inserts each hook ONCE, wrapped in  `# [login-audit:begin <id>]` ... `# [login-audit:end <id>]`  lines right before/after an EXACT anchor text
          (the anchor must occur exactly once, otherwise the run fails and the file is left untouched).  Already present -> skipped (idempotent).
  remove  deletes exactly the marker blocks (insert-only patches => the original bytes come back).  check prints  <id>=present|absent|anchor-missing  and exits 0 when
          all are present (apply) ... use `check` to detect that another package (guardrails) replaced the file.
Why anchors and not a whole-file copy: a later guardrails package that ships its own app.py / main.py must not be reverted by this package (both orders work; re-run apply)."""
import sys

B, E = "# [login-audit:begin %s]", "# [login-audit:end %s]"

# (id, position, anchor, indent, lines)
SIDECAR_APP = [
    ("import", "after", "import guard_client\n", "", ["import login_audit", "login_audit.bind(sys.modules[__name__])"]),
    ("superseded", "before", '    sess = get_session(cookie)\n    if not sess:\n', "    ", [
        "_sup = login_audit.check_superseded(rel, cookie)",
        "if _sup is not None:",
        '    return Decision(False, 401, "session_superseded", ident=dict(login=_sup.get("login", "")), roles=set())']),
    ("touch", "before", '    is_logout = rel in ("/Logout", "/session")\n', "    ", ["login_audit.touch(cookie, login, rel, interactive)"]),
    ("audit-skip", "after", "def audit_event(d, method, raw_uri, headers, result, reason, rows=None, extra=None, to_jsonl=False):\n", "    ", [
        'if reason == "session_superseded" and not login_audit.superseded_audit_due(headers):',
        "    return None"]),
    ("client-ip", "after", '          "request_id": headers.get("X-Request-Id") or uuid.uuid4().hex[:16]}\n', "    ", [
        'ev["client_ip"] = login_audit.audit_client_ip(headers) or ev["client_ip"]']),
    ("deny-body", "after", '            hdrs_out += [("X-ACL-Until", until), ("X-ACL-Detail", extra["message"])]\n', "        ", [
        "extra.update(login_audit.superseded_fields(d))"]),
    ("handle", "before", "        if not d.allow:\n            r = self._deny(d, method, raw_uri, hdrs, not auth_mode)\n", "        ", [
        'self._la = login_audit.begin(method, raw_uri or "", hdrs, login_name_from_body(self.headers.get("Content-Type"), body_bytes), self.client_address) if (not auth_mode and method == "POST") else None',
        "if self._la is not None and not d.allow:",
        "    login_audit.record_denied(self._la, d)",
        "    self._la = None"]),
    ("proxy", "after", "        content, rh = r.content, r.headers.multi_items()\n", "        ", [
        'if getattr(self, "_la", None) is not None:',
        "    login_audit.after_login(self._la, r.status_code, rh)"]),
    ("fwd-headers", "before", '        fwd = Headers((k, v) for k, v in hdrs.items() if k not in HOP and k != "accept-encoding")\n', "        ", ["hdrs = login_audit.forward_safe(hdrs)"]),
    ("start", "after", "    audit_db.start()\n", "    ", ["login_audit.start()"]),
    # T33-B1-09 (NF-2 family): a non-ASCII Cookie pair must not make the /session lookup / Logout call fail (httpx encodes header values as ASCII)
    ("cookie-ascii-session", "before", '        r = oe.get(OE + API + "/session", headers={"Cookie": cookie, "Accept": "application/json"})\n', "        ", ["cookie = login_audit.ascii_cookie(cookie)"]),
    # T33-B2-08: >100 request headers -> http.server answers 431 -> nginx auth_request 500; answer 403 JSON instead
    ("too-many-headers", "before", '    def _send(self, status, body=b"", headers=(), ctype="application/json"):\n', "    ", [
        "def send_error(self, code, message=None, explain=None):",
        "    if code == 431 and login_audit.too_many_headers(self):",
        "        return",
        "    return super().send_error(code, message, explain)"]),
    ("cookie-ascii-logout", "before", '        oe.post(OE + API + "/Logout", headers={"Cookie": cookie, "X-CSRF-Token": (sess or {}).get("csrf", ""), "Content-Type": "application/json"})\n', "        ", ["cookie = login_audit.ascii_cookie(cookie)"]),
]
AUDIT_TOOL = [
    ("map-legacy", "before", '    skip = {"who", "source", "result", "reason_code", "purpose", "client_ip", "request_id", "rows_returned", "event_id", "ts", "seq", "prev_hash", "hash", "path", "event"}\n',
     "    ", ['if ev.get("action") in ("LOGIN", "SESSION_SUPERSEDED", "LOGIN_LOCKOUT", "LOGIN_UNLOCK"): action = ev["action"]']),
]
DE_MAIN = [
    ("import", "after", "from app.api.guard_routes import machine_router as guard_machine_router, router as guard_router\n", "",
     ["from app.api.session_alert_routes import router as session_alert_router"]),
    ("include", "after", "    app.include_router(guard_machine_router)\n", "    ", ["app.include_router(session_alert_router)"]),
]
# nginx include acl/nginx/server.inc (nginx comments use the same `# [login-audit:begin id]` marker lines)
_ZH, _EN = "\\u60a8\\u7684\\u5e33\\u865f\\u5df2\\u5728\\u5176\\u4ed6\\u5730\\u65b9\\u767b\\u5165", "Your account was signed in elsewhere"      # \uXXXX stays literal inside an nginx quoted string = valid JSON escapes
NGINX_SERVER = [
    ("cf-auth", "after", "    proxy_set_header X-Forwarded-For $http_x_forwarded_for;\n", "    ", ["proxy_set_header CF-Connecting-IP $http_cf_connecting_ip;"]),
    ("cf-guard", "after", "    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;\n", "    ", ["proxy_set_header CF-Connecting-IP $http_cf_connecting_ip;"]),
    # NF-7 (P-11): ValidateLogin goes through this ACL regex location, not the /api/ one in nginx-full.conf, so its JSESSIONID Set-Cookie got no SameSite.  nginx 1.15 syntax (NOT proxy_cookie_flags, >= 1.19.3).
    ("samesite", "after", "    proxy_read_timeout 300s;\n", "    ", ['proxy_cookie_path ~^(.*)$ "$1; SameSite=Lax";']),
    ("401-superseded", "before", "    return 401 '{\"error\":\"unauthorized\",\"reason\":\"$acl_reason\",\"message\":\"Session expired. Please sign in again.\"}';\n", "    ", [
        "if ($acl_reason = session_superseded) {",
        "    return 401 '{\"error\":\"unauthorized\",\"reason\":\"session_superseded\",\"message\":\"%s / %s\",\"message_zh\":\"%s\",\"message_en\":\"%s\"}';" % (_ZH, _EN, _ZH, _EN),
        "}"]),
]
# sidecar Dockerfile (v1.0.2): the image COPYs an explicit file list, so login_audit.py never reached the image (ModuleNotFoundError at start).  The hook is ONE extra COPY line (a Dockerfile comment is the marker).
# A Dockerfile that already copies login_audit.py (plain line, or a wildcard COPY . / *.py) counts as present: apply/remove leave it alone.
DOCKERFILE = [
    ("copy", "after", "COPY app.py audit.py audit_db.py guard_client.py ./\n", "", ["COPY login_audit.py ./"]),
]
KINDS = {"sidecar-app": SIDECAR_APP, "audit-tool": AUDIT_TOOL, "de-main": DE_MAIN, "nginx-server": NGINX_SERVER, "dockerfile": DOCKERFILE, "de-store-purpose": None}

# DE tree hot-fix (v1.0.3) - guardrails/store.py mirrors guard events to oe_audit with purpose="SECURITY", which audit.events' CHECK constraint rejects
# (allowed: REGISTRATION RESULT_ENTRY VALIDATION REPORTING QA UNSPECIFIED BREAK_GLASS) -> the event is spooled and the poisoned spool blocks every later DE audit write.
# A REPLACEMENT hook (not insert-only): ONE exact line is rewritten and tagged with a trailing marker comment; `remove` restores the original line bit-for-bit.
# Anchor not there and no purpose="SECURITY" left anywhere = upstream already fixed it: skipped (state upstream-fixed, counts as in place).
STORE_OLD = 'reason_code=kind, purpose="SECURITY", detail={k: v for k, v in detail.items() if k != "excerpt"})\n'
STORE_MARK = "  # [login-audit:store-purpose]"
STORE_NEW = 'reason_code=kind, purpose="QA", detail={k: v for k, v in detail.items() if k != "excerpt"})' + STORE_MARK + "\n"
OE_PURPOSES = ("REGISTRATION", "RESULT_ENTRY", "VALIDATION", "REPORTING", "QA", "UNSPECIFIED", "BREAK_GLASS")


def store_state(src):
    if STORE_NEW in src:
        return "present"
    n = src.count(STORE_OLD)
    if n == 1:
        return "absent"
    if n == 0 and 'purpose="SECURITY"' not in src:
        return "upstream-fixed"
    return "anchor-missing"


def store_apply(src):
    st = store_state(src)
    if st in ("present", "upstream-fixed"):
        return src
    if st != "absent":
        raise SystemExit("patch_app: anchor for 'store-purpose' not usable (purpose=\"SECURITY\" occurs but not as the expected single line) - file not changed")
    return src.replace(STORE_OLD, STORE_NEW, 1)


def store_remove(src):
    return src.replace(STORE_NEW, STORE_OLD)


def copies_login_audit(src):
    """True when some COPY/ADD line already brings login_audit.py into the image (explicit name, `.`, or *.py as a source)."""
    for ln in src.splitlines():
        t = ln.split()
        if len(t) >= 3 and t[0].upper() in ("COPY", "ADD"):
            srcs = [x for x in t[1:-1] if not x.startswith("--")]
            if any(x in (".", "./", "*.py", "login_audit.py") or x.endswith("/login_audit.py") for x in srcs):
                return True
    return False


def block(pid, indent, lines):
    return "".join(indent + l + "\n" for l in [B % pid] + lines + [E % pid])


def state(src, pid, anchor):
    if (B % pid) in src:
        return "present"
    if pid == "copy" and copies_login_audit(src):
        return "present"
    return "absent" if src.count(anchor) == 1 else "anchor-missing"


def apply(src, patches):
    for pid, pos, anchor, indent, lines in patches:
        st = state(src, pid, anchor)
        if st == "present":
            continue
        if st != "absent":
            raise SystemExit("patch_app: anchor for '%s' %s (found %d) - file not changed" % (pid, "not found" if src.count(anchor) == 0 else "is ambiguous", src.count(anchor)))
        i = src.index(anchor)
        i = i if pos == "before" else i + len(anchor)
        src = src[:i] + block(pid, indent, lines) + src[i:]
    return src


def remove(src, patches):
    out, skip = [], None
    for ln in src.splitlines(True):
        s = ln.strip()
        if skip is None:
            hit = [p[0] for p in patches if s == B % p[0]]
            if hit:
                skip = E % hit[0]; continue
            out.append(ln)
        elif s == skip:
            skip = None
    if skip is not None:
        raise SystemExit("patch_app: unterminated block (%s) - file not changed" % skip)
    return "".join(out)


def lint_nginx(src):
    """Offline syntax sanity for an nginx include when nginx itself is not available: quotes closed, braces balanced, every statement ends with ; { or }.
    Strings are masked first (a ; or } inside '...' is not syntax), # comments dropped.  Returns a list of problems (empty = looks fine)."""
    probs, out, i, n = [], [], 0, len(src)
    line = 1
    while i < n:
        c = src[i]
        if c == "\n":
            line += 1
        if c == "#":
            while i < n and src[i] != "\n":
                i += 1
            continue
        if c in "'\"":
            q, j, start = c, i + 1, line
            while j < n and src[j] != q:
                if src[j] == "\\":
                    j += 1
                if j < n and src[j] == "\n":
                    line += 1
                j += 1
            if j >= n:
                probs.append("unterminated quote opened at line %d" % start); break
            out.append("S"); i = j + 1; continue
        out.append(c); i += 1
    flat, depth = "".join(out), 0
    for ch in flat:
        depth += (ch == "{") - (ch == "}")
        if depth < 0:
            probs.append("unmatched }"); break
    if depth > 0:
        probs.append("%d unclosed {" % depth)
    tail = flat.rstrip()
    if tail and tail[-1] not in ";}":
        probs.append("last statement lacks ; or }")
    for k, ch in enumerate(flat):
        if ch == "}":
            prev = flat[:k].rstrip()[-1:]
            if prev and prev not in ";{}":
                probs.append("statement before a } lacks the closing ;"); break
    return probs


def main(argv):
    if len(argv) != 4 or argv[1] not in ("apply", "remove", "check", "lint") or argv[2] not in KINDS:
        print(__doc__); return 2
    mode, kind, path = argv[1:]
    if mode == "lint":
        if kind != "nginx-server":
            print("lint: nginx-server only"); return 2
        pr = lint_nginx(open(path, encoding="utf-8", newline="").read())
        for x in pr:
            print("lint: " + x, file=sys.stderr)
        print("lint nginx-server: %s (offline check only; nginx -t inside the proxy container is the real one)" % ("FAIL" if pr else "ok"))
        return 1 if pr else 0
    patches = KINDS[kind]
    src = open(path, encoding="utf-8", newline="").read()
    if kind == "de-store-purpose":
        if mode == "check":
            st = store_state(src); print("store-purpose=%s" % st); return 0 if st in ("present", "upstream-fixed") else 1
        new = store_apply(src) if mode == "apply" else store_remove(src)
        if new != src:
            with open(path, "r+", encoding="utf-8", newline="") as f:
                f.seek(0); f.write(new); f.truncate()
        print("%s %s: %s%s" % (mode, kind, "changed" if new != src else "no change", " (upstream already fixed: INFO, skipped)" if mode == "apply" and store_state(src) == "upstream-fixed" else ""))
        return 0
    if mode == "check":
        sts = [(p[0], state(src, p[0], p[2])) for p in patches]
        print(" ".join("%s=%s" % x for x in sts))
        return 0 if all(s == "present" for _, s in sts) else 1
    new = apply(src, patches) if mode == "apply" else remove(src, patches)
    if new != src:
        with open(path, "r+", encoding="utf-8", newline="") as f:      # in place (same inode: a bind-mounted file keeps working)
            f.seek(0); f.write(new); f.truncate()
    print("%s %s: %s" % (mode, kind, "changed" if new != src else "no change"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
