#!/usr/bin/env python3
"""patch_app.py - idempotent, anchor-based hooks for files the login-audit package does not own (stdlib only, python 3.6+; the Mac ships 3.9).

  patch_app.py apply|remove|check <kind> <file>        kind = sidecar-app | audit-tool | de-main | nginx-server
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
    ("start", "after", "    audit_db.start()\n", "    ", ["login_audit.start()"]),
]
AUDIT_TOOL = [
    ("map-legacy", "before", '    skip = {"who", "source", "result", "reason_code", "purpose", "client_ip", "request_id", "rows_returned", "event_id", "ts", "seq", "prev_hash", "hash", "path", "event"}\n',
     "    ", ['if ev.get("action") in ("LOGIN", "SESSION_SUPERSEDED"): action = ev["action"]']),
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
    ("401-superseded", "before", "    return 401 '{\"error\":\"unauthorized\",\"reason\":\"$acl_reason\",\"message\":\"Session expired. Please sign in again.\"}';\n", "    ", [
        "if ($acl_reason = session_superseded) {",
        "    return 401 '{\"error\":\"unauthorized\",\"reason\":\"session_superseded\",\"message\":\"%s / %s\",\"message_zh\":\"%s\",\"message_en\":\"%s\"}';" % (_ZH, _EN, _ZH, _EN),
        "}"]),
]
KINDS = {"sidecar-app": SIDECAR_APP, "audit-tool": AUDIT_TOOL, "de-main": DE_MAIN, "nginx-server": NGINX_SERVER}


def block(pid, indent, lines):
    return "".join(indent + l + "\n" for l in [B % pid] + lines + [E % pid])


def state(src, pid, anchor):
    if (B % pid) in src:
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


def main(argv):
    if len(argv) != 4 or argv[1] not in ("apply", "remove", "check") or argv[2] not in KINDS:
        print(__doc__); return 2
    mode, kind, path = argv[1:]
    patches = KINDS[kind]
    src = open(path, encoding="utf-8", newline="").read()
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
