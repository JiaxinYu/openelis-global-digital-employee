"""Login audit + single active session ("new login wins") for the access gateway.  New module; app.py only calls the small hooks below
(they are inserted by deploy/login-audit-package/patch_app.py between `# [login-audit:begin ..]` / `# [login-audit:end ..]` markers).

1. Login audit.  Every POST /ValidateLogin that reaches the gateway is recorded in the oe_audit hash chain (audit.append JSONL = always-on fallback,
   audit_db.submit = oe_audit database, identical rows): login name (the attempted name on failure), real client IP, User-Agent (truncated), result
   (success / failure / suspended / blocked), reason code and an irreversible session hash (HMAC with the existing audit key).  Never the password,
   never a cookie / token / raw JSESSIONID.  DB columns: action=LOGIN, result ALLOW (success) | DENY (everything else); the fine-grained outcome is
   `detail.login_result` -> no oe_audit schema change.
2. Real client IP.  CF-Connecting-IP, else X-Forwarded-For (walked from the right, first address that is not a trusted proxy), BUT only when the direct peer
   (nginx's $remote_addr, forwarded as X-Real-IP) is in ACL_TRUSTED_PROXIES.  Otherwise the peer itself.
3. Single active session.  A successful login of account A while another (different) session of A is registered -> the old session is marked
   superseded: its next request is answered 401 `session_superseded` (before OE is asked), the OE session is ended best-effort (OE /Logout with the old
   cookie, kept in memory only), an admin alert (account, old IP, new IP, time) is posted to the DE api machine endpoint (fail-open).
   A login that CARRIES the registered session's own cookie (same browser signing in again) never counts as "elsewhere".
State: hashes only, in memory + atomically written JSON next to the audit key (/audit volume) -> survives a sidecar restart.
4. Account lockout (OWC1-03).  Failed logins are counted PER LOGIN NAME across every client IP (an unknown name is counted exactly like a known one, so the answer never says whether the
   account exists).  ACL_LOCKOUT_THRESHOLD failures within ACL_LOCKOUT_WINDOW_S lock the name for ACL_LOCKOUT_SECONDS: every login for that name is answered 403 `login_locked`
   (generic text, Retry-After) BEFORE OE is asked, so even the correct password does not log in while the lock lasts.  The lock is time-limited, failures during a lock are not counted and
   do not extend it (an attacker can not keep an administrator locked out for good), and an administrator can lift it at once: DE admin API (another administrator) or the gateway-local
   machine endpoint (/_acl/lockout/unlock, token) used by scripts/unlock_login.sh on the host.  When a lock is set an audit row (LOGIN_LOCKOUT) is written and an admin alert is posted
   to the same guard alert list as the session-superseded alerts - nothing is sent outside (no e-mail / SMS).
4b. Administrator / all-scope accounts (OWC3-04): the same counter, but reaching the threshold does NOT hard-lock the name.  It starts an escalation episode: the next attempt must wait
   ACL_ADMIN_DELAY_BASE_S (2 s), every further failed attempt doubles the wait up to ACL_ADMIN_DELAY_MAX_S (60 s).  An attempt inside the wait is answered locally with the SAME generic
   403 `login_locked` body + Retry-After as a lock (OE is not asked), the correct password after the wait logs in and clears the state.  The admin-vs-regular classification (DB lookup,
   case-insensitive, DEMO never privileged) happens only once per name, at the moment the threshold is reached, for known and unknown names alike - before that point every name looks and
   times identically.  One LOGIN_THROTTLE audit row + one admin alert per episode.  Residual: after >= threshold failures the Retry-After of a privileged name is short and escalating
   (2..60 s) while a regular name shows ~900 s - see DONE.md.
Flags: ACL_LOGIN_AUDIT (default true), ACL_SINGLE_SESSION (default true); both false = v1.6.1 behaviour.  Every hook is fail-open (never blocks a login).
"""
import hmac, ipaddress, json, os, queue, re, sys, threading, time, unicodedata, uuid

import httpx

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import audit
import audit_db
import guard_client

E = os.environ.get


def _flag(name, default):
    v = (E(name) or "").strip().lower()
    return default if not v else v in ("1", "true", "yes", "on")


LOGIN_AUDIT = _flag("ACL_LOGIN_AUDIT", True)
SINGLE_SESSION = _flag("ACL_SINGLE_SESSION", True)
UA_MAX = max(16, int(E("ACL_LOGIN_UA_MAX", "200")))
DEFAULT_TRUSTED = "127.0.0.0/8,::1/128,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,fc00::/7,169.254.0.0/16"
LOCKOUT = _flag("ACL_LOCKOUT", True)
LOCK_THRESHOLD = max(3, int(E("ACL_LOCKOUT_THRESHOLD", "10")))          # failed logins (any IP) within the window that lock the name
LOCK_WINDOW = max(60, int(E("ACL_LOCKOUT_WINDOW_S", "900")))
LOCK_SECONDS = max(30, int(E("ACL_LOCKOUT_SECONDS", "900")))            # fixed lock length (no escalation, no extension)
ADMIN_DELAY = _flag("ACL_ADMIN_DELAY", True)                            # OWC3-04: admin / all-scope accounts are never hard-locked by failed logins, they get a progressive delay instead
ADMIN_DELAY_BASE = max(1, int(E("ACL_ADMIN_DELAY_BASE_S", "2")))        # first wait after the threshold; doubles with every further failed attempt
ADMIN_DELAY_MAX = max(ADMIN_DELAY_BASE, int(E("ACL_ADMIN_DELAY_MAX_S", "60")))
SUP_TTL = max(1, int(E("ACL_SUPERSEDED_TTL_HOURS", "24"))) * 3600
MAX_ENTRIES = 5000
MSG_ZH, MSG_EN = "您的帳號已在其他地方登入", "Your account was signed in elsewhere"
# [superseded-ui:begin const]
SESSION_BASE = "/api/OpenELIS-Global/gw-session"
SHOW_SUP_IP = _flag("ACL_SUPERSEDED_SHOW_IP", True)         # show the IP of the sign-in that replaced the session (only ever to the holder of the replaced session cookie)
# [superseded-ui:end const]
STATE_FILE = E("ACL_SESSION_STATE_FILE", "")
ALERT_URL = E("ACL_ALERT_URL", "")
_A = None                                   # the app module (bound lazily: app.oe / app.OE / app.hkey are looked up at call time, tests replace them)
_lock = threading.RLock()
_users = {}                                 # login(lower) -> {sid, ip, ts, last, login}      (sid = HMAC hash)
_sup = {}                                   # sid hash -> {login, ts, old_ip, new_ip}
_raw = {}                                   # sid hash -> raw JSESSIONID, MEMORY ONLY (best-effort OE kill of the old session); never written anywhere
_fails = {}                                 # name hash -> {"t": [failure timestamps], "until": lock end, "login": name (only while locked)}
_alerts = queue.Queue(maxsize=1000)
_worker = []
_warned = set()


def bind(app_module):
    global _A
    _A = app_module


def _warn(once_key, *msg):
    if once_key in _warned:
        return
    _warned.add(once_key); print("login-audit:", *msg, file=sys.stderr, flush=True)


# ───────────── real client IP ─────────────
def _nets(spec):
    out = []
    for p in (spec or "").split(","):
        p = p.strip()
        if p:
            try: out.append(ipaddress.ip_network(p, strict=False))
            except ValueError: print("login-audit: ignoring invalid ACL_TRUSTED_PROXIES entry", file=sys.stderr, flush=True)
    return out


TRUSTED = _nets(E("ACL_TRUSTED_PROXIES") or DEFAULT_TRUSTED)


def _ip(s):
    s = (s or "").strip().strip("[]")
    if s.count(":") == 1:                    # a.b.c.d:port
        s = s.split(":")[0]
    try: return ipaddress.ip_address(s)
    except ValueError: return None


def is_trusted(ip):
    return any(ip in n for n in TRUSTED if n.version == ip.version)


def client_ip(headers, sock_peer=""):
    """Real client address (str, '' when unknown).  Forwarding headers are believed ONLY when the direct peer is a trusted proxy."""
    peer = _ip(headers.get("X-Real-IP")) or _ip(sock_peer)
    if peer is None:
        return ""
    if not is_trusted(peer):
        return str(peer)
    cf = _ip((headers.get("CF-Connecting-IP") or "").split(",")[0])
    if cf is not None:
        return str(cf)
    chain = [i for i in (_ip(x) for x in (headers.get("X-Forwarded-For") or "").split(",")) if i is not None] + [peer]
    for i in reversed(chain):
        if not is_trusted(i):
            return str(i)
    return str(chain[0])


def audit_client_ip(headers, sock_peer=""):
    """Hook for audit_event(): None = keep the v1.6.1 value (feature off)."""
    return client_ip(headers, sock_peer) or None if LOGIN_AUDIT else None


# ───────────── hashes / cookies ─────────────
def jsid(cookie):
    m = re.search(r"(?:^|;)\s*JSESSIONID=([^;\s]+)", cookie or "")
    return m.group(1) if m else ""


def shash(raw):
    return audit.qhash(_A.hkey(), "sid:" + raw) if raw else ""


def _set_cookie_sid(rh):
    for k, v in rh:
        if k.lower() == "set-cookie" and v.startswith("JSESSIONID="):
            val = v.split(";", 1)[0].split("=", 1)[1].strip()
            if val and "max-age=0" not in v.lower():
                return val
    return ""


# control characters (C0 / DEL / C1), Unicode format characters (zero-width, bidi overrides such as U+202E, BOM) and line / paragraph separators are removed from every client-supplied
# audit field (login name, User-Agent, request id): they can forge log lines or flip the visual order in a viewer.  HTML-special characters (<script>) are kept on purpose
# (the audit record is the original text, capped by UA_MAX) - any viewer / report MUST escape on output.
_UNSAFE_CHARS = re.compile("[\x00-\x1f\x7f-\x9f\u00ad\u061c\u180e\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff\ufff9-\ufffb]")


def _clean(s, n):
    return _UNSAFE_CHARS.sub("", str(s or ""))[:n]


def ascii_cookie(cookie):
    """T33-B1-09: httpx encodes header values as ASCII, so a Cookie header that carries a non-ASCII pair (another app on the same host set `zz=測試`) made EVERY /api request fail
    (UnicodeEncodeError -> `oe_session_unreachable` -> 503/500).  Only the ASCII-printable pairs are sent to OE's /session and /Logout (JSESSIONID is always ASCII); a normal Cookie header is returned unchanged."""
    if not cookie or (cookie.isascii() and cookie.isprintable()):
        return cookie
    return "; ".join(p.strip() for p in cookie.split(";") if p.strip() and p.isascii() and p.isprintable())


def too_many_headers(handler):
    """T33-B2-08: BaseHTTPRequestHandler.send_error(431) hook.  http.server refuses a request with more than 100 header lines with 431; nginx auth_request turns every status other than
    2xx / 401 / 403 into its own HTTP 500.  Answer a fail-closed 403 JSON instead; True when handled (the caller then returns)."""
    import json
    try:
        handler.close_connection = True
        handler.command = getattr(handler, "command", None) or "GET"
        handler._send(403, json.dumps({"error": "forbidden", "reason": "too_many_headers", "message": "Access denied by the access gateway."}).encode(), [("X-ACL-Reason", "too_many_headers")])
    except Exception:                                           # noqa: BLE001  (client already gone)
        pass
    return True


def forward_safe(hdrs):
    """NF-2: header values that cannot be sent upstream (httpx encodes values as ASCII: U+200B / U+202E / U+0085 in a User-Agent made ValidateLogin return 502 upstream_unreachable).
    Strip the unsafe characters (same set as _clean), then replace what is still non-ASCII with '?'.  Returns the same type as `hdrs`; ASCII values are untouched, so a normal login is unchanged."""
    try:
        items = list(hdrs.items())
        if all(str(v).isascii() for _k, v in items):
            return hdrs
        return type(hdrs)((k, v if str(v).isascii() else _UNSAFE_CHARS.sub("", str(v)).encode("ascii", "replace").decode("ascii")) for k, v in items)
    except Exception:
        return hdrs


# ───────────── state (hashes only) ─────────────
def _state_path():
    return STATE_FILE or os.path.join(os.path.dirname(_A.AUDIT_FILE), ".login_sessions_v1.json")


_plock = threading.Lock()                   # serialises state-file writes (ThreadingHTTPServer: several request threads persist at once)
_dirty = False                              # True = the in-memory state is not (known to be) on disk; stays True when a write fails, so the next call retries
_last_try = [0.0]
RETRY_EVERY = 5.0


def _persist():
    """Write the whole state (hashes only).  One writer at a time; the tmp name is unique per write (pid + thread + uuid) so even two processes sharing the
    directory can not trip over each other's tmp file.  The snapshot is taken INSIDE the write lock, so the last writer always writes the newest state.
    A failed write leaves _dirty set (state is never dropped): touch() retries at most every RETRY_EVERY seconds."""
    global _dirty
    with _lock:
        _dirty = True
    tmp = None
    try:
        with _plock:
            p = _state_path(); tmp = "%s.tmp%d.%d.%s" % (p, os.getpid(), threading.get_ident(), uuid.uuid4().hex[:8])
            with _lock:
                doc = {"v": 1, "users": {k: {x: v[x] for x in ("sid", "ip", "ts", "login")} for k, v in _users.items()}, "superseded": dict(_sup),
                       "locks": {k: {"until": v["until"], "login": v.get("login", ""), "adm": bool(v.get("adm")), "level": v.get("level", 0), "last": v.get("last", 0)} for k, v in _fails.items()
                         if v.get("until", 0) > time.time() or (v.get("adm") and time.time() - v.get("last", 0) <= LOCK_WINDOW)}}
                _dirty = False
            try:
                fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(doc, f, sort_keys=True)
                os.replace(tmp, p); tmp = None
            except BaseException:
                with _lock:
                    _dirty = True
                raise
    except Exception as e:      # noqa: BLE001
        _warn("persist", "state file not written:", type(e).__name__)
    finally:
        if tmp is not None:
            try: os.remove(tmp)
            except OSError: pass


def _retry_if_dirty():
    if _dirty and time.time() - _last_try[0] >= RETRY_EVERY:
        _last_try[0] = time.time(); _persist()


def _prune(now):
    for h in [h for h, v in _sup.items() if now - v.get("ts", 0) > SUP_TTL]:
        _sup.pop(h, None); _raw.pop(h, None)
    for d in (_sup, _users):
        if len(d) > MAX_ENTRIES:
            for k in sorted(d, key=lambda k: d[k].get("ts", 0))[:len(d) - MAX_ENTRIES]:
                d.pop(k, None); _raw.pop(k, None)
    while len(_raw) > MAX_ENTRIES:
        _raw.pop(next(iter(_raw)), None)


def load():
    try:
        with open(_state_path(), encoding="utf-8") as f:
            doc = json.load(f)
        now = time.time()
        with _lock:
            _users.clear(); _sup.clear()
            for k, v in (doc.get("users") or {}).items():
                _users[k] = dict(v, last=v.get("ts", now))
            _sup.update(doc.get("superseded") or {}); _prune(now)
            _fails.clear()
            for k, v in (doc.get("locks") or {}).items():
                if isinstance(v, dict) and (float(v.get("until", 0)) > now or (v.get("adm") and now - float(v.get("last", 0)) <= LOCK_WINDOW)):
                    _fails[k] = {"t": [], "until": float(v.get("until", 0)), "login": str(v.get("login", ""))[:128], "adm": bool(v.get("adm")), "level": int(v.get("level", 0)), "last": float(v.get("last", 0))}
    except FileNotFoundError:
        pass
    except Exception as e:      # noqa: BLE001
        _warn("load", "state file unreadable (starting empty):", type(e).__name__)


def start():
    """Called once from main()."""
    load()
    _ensure_worker()


def reset_for_tests():
    with _lock:
        _users.clear(); _sup.clear(); _raw.clear(); _fails.clear()
    _warned.clear()


# ───────────── audit rows ─────────────
def _db_event(ev):
    skip = {"source", "action", "path", "result", "reason_code", "who", "purpose", "client_ip", "request_id", "event_id", "ts", "seq", "prev_hash", "hash", "method"}
    who = ev.get("who") or {}
    return {"source": ev["source"], "action": ev["action"], "resource": ev.get("path", "")[:200], "result": ev["result"], "reason_code": ev.get("reason_code", ""),
            "user_id": str(who.get("user_id") or ""), "login_name": who.get("login_name") or "", "roles": who.get("roles") or [], "lab_unit": "", "patient_id": None,
            "purpose": "UNSPECIFIED", "client_ip": ev.get("client_ip", ""), "request_id": ev.get("request_id", ""), "rows_returned": None, "sample_ref_hash": None,
            "detail": {k: v for k, v in ev.items() if k not in skip}, "legacy_hash": ev.get("hash")}


def emit(ctx, action, result, reason, login, login_result, user_id="", roles=(), **detail):
    if not LOGIN_AUDIT:
        return None
    ev = {"source": "GATEWAY", "action": action, "result": result, "reason_code": reason, "method": "POST", "path": _A.API + "/ValidateLogin",
          "who": {"login_name": _clean(login, 128), "user_id": user_id, "roles": sorted(roles), "lab_units": []}, "purpose": "UNSPECIFIED",
          "client_ip": ctx["ip"], "peer_ip": ctx["peer"], "user_agent": ctx["ua"], "login_result": login_result, "request_id": ctx["rid"]}
    ev.update(detail)
    stored = audit.append(_A.AUDIT_FILE, ev)
    if stored:
        audit_db.submit(_db_event(stored))
    return stored


# ───────────── hooks called by app.py ─────────────
def begin(method, raw_uri, hdrs, login_name, client_address=None):
    """Per-request login context, or None when this is not POST /ValidateLogin (or both flags are off)."""
    try:
        if method != "POST" or not (LOGIN_AUDIT or SINGLE_SESSION):
            return None
        p = _A.normalize(raw_uri.partition("?")[0])
        if p != _A.API + _A.LOGIN_PATH:
            return None
        peer = (client_address or ("",))[0]
        return {"name": _clean(login_name, 128), "ip": client_ip(hdrs, peer), "peer": str(_ip(hdrs.get("X-Real-IP")) or peer or ""), "ua": _clean(hdrs.get("User-Agent"), UA_MAX),
                "req_sid": jsid(hdrs.get("Cookie", "")), "rid": _clean(hdrs.get("X-Request-Id"), 64) or uuid.uuid4().hex[:16]}
    except Exception as e:      # noqa: BLE001
        print("login-audit begin failed:", type(e).__name__, file=sys.stderr, flush=True); return None


def record_denied(ctx, d):
    try:
        susp = d.reason == "guard_suspended"
        emit(ctx, "LOGIN", "DENY", d.reason, ctx["name"], "suspended" if susp else "blocked", http_status=d.status,
             **({"suspended_until": str(d.ctx.get("until") or ""), "strike_count": d.ctx.get("strike_count")} if susp else {}))
    except Exception as e:      # noqa: BLE001
        print("login-audit record_denied failed:", type(e).__name__, file=sys.stderr, flush=True)


def _fetch_session(cookie):
    r = _A.oe.get(_A.OE + _A.API + "/session", headers={"Cookie": cookie, "Accept": "application/json"})
    s = r.json() if r.status_code == 200 else None
    return s if isinstance(s, dict) and s.get("authenticated") else None


def after_login(ctx, status, rh):
    """OE answered the login.  Decide success (a session cookie that OE itself reports authenticated), audit, and enforce the single-session rule."""
    try:
        sid_raw, sess = "", None
        if 200 <= status < 300:
            sid_raw = _set_cookie_sid(rh) or ctx["req_sid"]
            if sid_raw:
                try: sess = _fetch_session("JSESSIONID=" + sid_raw)
                except Exception as e:      # noqa: BLE001  (cannot verify -> do not guess)
                    _warn("verify", "login verification via OE /session failed:", type(e).__name__)
        if not sess:
            emit(ctx, "LOGIN", "DENY", "login_failed", ctx["name"], "failure", http_status=status)
            if status < 500:                                        # an OE outage is not a wrong password
                note_failure(ctx)
            return
        login = _clean(sess.get("loginName") or ctx["name"], 128)
        note_success(ctx["name"]); note_success(login)
        shs = shash(sid_raw)
        info = _register(login, sid_raw, shs, ctx) if SINGLE_SESSION else {"kind": "untracked"}
        emit(ctx, "LOGIN", "ALLOW", "login_success", login, "success", user_id=str(sess.get("userId") or ""), roles=[str(r) for r in (sess.get("roles") or [])],
             session_hash=shs, http_status=status, session_kind=info["kind"])
        if info["kind"] == "superseded":
            old = info["old"]
            emit(ctx, "SESSION_SUPERSEDED", "DENY", "session_superseded", login, "superseded", old_ip=old.get("ip", ""), new_ip=ctx["ip"], old_session_hash=old["sid"],
                 new_session_hash=shs)
            _enqueue(dict(login=login, old_ip=old.get("ip", ""), new_ip=ctx["ip"], old_sid=old["sid"], ctx=ctx))
    except Exception as e:      # noqa: BLE001  (a login is never blocked by its own audit)
        print("login-audit after_login failed:", type(e).__name__, str(e)[:120], file=sys.stderr, flush=True)


def _register(login, sid_raw, shs, ctx):
    key, now = login.lower(), time.time()
    with _lock:
        old = _users.get(key)
        kind = "new"
        if old and old["sid"] != shs:
            req_h = shash(ctx["req_sid"])
            if req_h and req_h == old["sid"]:
                kind = "relogin"                                  # same browser signs in again: its own session is replaced, nobody is kicked
            elif _A.IDLE_SECONDS and now - old.get("last", old["ts"]) > _A.IDLE_SECONDS:
                kind = "previous_idle"                            # the previous session had already idled out
            else:
                kind = "superseded"
        elif old:
            kind = "relogin"
        if kind == "superseded":
            _sup[old["sid"]] = {"login": login, "ts": now, "old_ip": old.get("ip", ""), "new_ip": ctx["ip"]}
        _users[key] = {"sid": shs, "ip": ctx["ip"], "ts": now, "last": now, "login": login}
        _raw[shs] = sid_raw
        if old and kind != "superseded": _raw.pop(old["sid"], None)       # (a superseded session's raw cookie is needed by the kill job)
        _prune(now)
    _persist()
    return {"kind": kind, "old": old}


def check_superseded(rel, cookie):
    """Hook in decide() BEFORE the OE session lookup: the stale session's entry, or None."""
    if not SINGLE_SESSION or rel in ("/Logout", _A.LOGIN_PATH):
        return None
    sid = jsid(cookie)
    if not sid:
        return None
    h = shash(sid)
    with _lock:
        e = _sup.get(h)
        if e and time.time() - e.get("ts", 0) > SUP_TTL:
            _sup.pop(h, None); _raw.pop(h, None); e = None
    return e


def touch(cookie, login, rel, interactive):
    """Hook in decide() for an authenticated, allowed request: last-activity of the registered session; /Logout clears the state of that session."""
    try:
        if not SINGLE_SESSION:
            return
        sid = jsid(cookie)
        if not sid:
            return
        h, key = shash(sid), (login or "").lower()
        with _lock:
            ent = _users.get(key)
            if ent and ent["sid"] == h:
                if rel == "/Logout":
                    _users.pop(key, None); _raw.pop(h, None); gone = True
                else:
                    gone = False
                    if interactive: ent["last"] = time.time()
            else:
                gone = bool(rel == "/Logout" and _sup.pop(h, None))
                _raw.pop(h, None) if rel == "/Logout" else None
        if gone:
            _persist()
        else:
            _retry_if_dirty()
    except Exception as e:      # noqa: BLE001
        print("login-audit touch failed:", type(e).__name__, file=sys.stderr, flush=True)


def superseded_audit_due(headers, sid_hash_hint=None):
    """audit_event() hook: write at most one session_superseded DENY row per stale session per 5 minutes (an open old tab polls every few seconds)."""
    h = shash(jsid((headers or {}).get("Cookie", ""))) or "-"
    now = time.time()
    with _lock:
        last = _deny_seen.get(h, 0)
        if now - last < 300:
            return False
        if len(_deny_seen) > MAX_ENTRIES: _deny_seen.clear()
        _deny_seen[h] = now
    return True


_deny_seen = {}


def superseded_fields(d):
    """_deny() hook: extra JSON fields for a session_superseded 401 (empty for every other reason)."""
    if d.reason != "session_superseded":
        return {}
    return {"message": MSG_ZH + " / " + MSG_EN, "message_zh": MSG_ZH, "message_en": MSG_EN}


# [superseded-ui:begin handler]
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
def _lkey(name):
    n = unicodedata.normalize("NFKC", _UNSAFE_CHARS.sub("", str(name or ""))).strip().casefold()
    return audit.qhash(_A.hkey(), "lk:" + n) if n else ""


def lock_state(name, now=None):
    """(locked, seconds left).  Same answer for a known and an unknown name: the state is keyed by the typed name only."""
    if not LOCKOUT:
        return False, 0
    k, now = _lkey(name), now or time.time()
    if not k:
        return False, 0
    with _lock:
        e = _fails.get(k)
        if not e:
            return False, 0
        if e.get("until", 0) > now:
            return True, int(e["until"] - now) + 1
        if e.get("until") and not e.get("adm"):                 # lock over: start clean (an admin escalation episode keeps its level until it decays or a login succeeds)
            _fails.pop(k, None)
    return False, 0


def admin_delay_s(level):
    return min(ADMIN_DELAY_MAX, ADMIN_DELAY_BASE * (2 ** min(level, 30)))


def _privileged(name):
    """admin / all-scope account?  DB lookup in app.py; any error -> False (the regular lockout then applies: fail to the stricter behaviour for the name)."""
    try:
        return bool(ADMIN_DELAY and _A.privileged_login(name))
    except Exception as e:      # noqa: BLE001
        _warn("priv", "privileged-account lookup failed (regular lockout applies):", type(e).__name__)
        return False


def note_failure(ctx):
    """One failed login for the typed name (any IP).  Reaching the threshold inside the window sets the lock (regular account) or starts / escalates the progressive delay (admin /
    all-scope account), writes the audit row and queues the admin alert."""
    try:
        if not LOCKOUT:
            return
        name, k, now = ctx["name"], _lkey(ctx["name"]), time.time()
        if not k:
            return
        reached = False
        with _lock:
            e = _fails.setdefault(k, {"t": [], "until": 0.0, "login": ""})
            if e.get("until", 0) > now:
                return                                          # already locked / inside the delay window: never extended
            if e.get("adm"):
                if now - e.get("last", 0) > LOCK_WINDOW:        # the episode decayed (quiet for a whole window): start clean
                    e.clear(); e.update(t=[], until=0.0, login="")
                else:                                           # escalation: the wait doubles with every further failed attempt
                    e["level"] = e.get("level", 0) + 1; e["last"] = now; e["until"] = now + admin_delay_s(e["level"])
            if not e.get("adm"):
                e["t"] = [t for t in e["t"] if now - t < LOCK_WINDOW] + [now]
                reached = len(e["t"]) >= LOCK_THRESHOLD
            if len(_fails) > MAX_ENTRIES:                       # unknown names must not grow memory without bound: drop the oldest quiet counters
                for kk in sorted((x for x in _fails if _fails[x].get("until", 0) <= now and not _fails[x].get("adm")), key=lambda x: (_fails[x]["t"] or [0])[-1])[:len(_fails) - MAX_ENTRIES]:
                    _fails.pop(kk, None)
        if e.get("adm") and not reached:
            _persist()
            return
        if not reached:
            return
        priv = _privileged(name)                                # ONE classification per name, at the threshold, for known and unknown names alike (uniform timing before it)
        with _lock:
            e = _fails.setdefault(k, {"t": [], "until": 0.0, "login": ""})
            if e.get("until", 0) > now:
                return                                          # a concurrent request already set it
            if priv:
                e.update(t=[], until=now + admin_delay_s(0), login=name, adm=True, level=0, last=now)
            else:
                e.update(t=[], until=now + LOCK_SECONDS, login=name, adm=False)
        _persist()
        if priv:
            emit(ctx, "LOGIN_THROTTLE", "DENY", "login_throttled", name, "throttled", threshold=LOCK_THRESHOLD, window_s=LOCK_WINDOW, base_s=ADMIN_DELAY_BASE, max_s=ADMIN_DELAY_MAX)
            _enqueue(dict(kind="login_throttle", login=name, new_ip=ctx["ip"], until=now + ADMIN_DELAY_MAX))
        else:
            emit(ctx, "LOGIN_LOCKOUT", "DENY", "account_locked", name, "locked", threshold=LOCK_THRESHOLD, window_s=LOCK_WINDOW, lock_s=LOCK_SECONDS)
            _enqueue(dict(kind="account_locked", login=name, new_ip=ctx["ip"], until=now + LOCK_SECONDS))
    except Exception as e:      # noqa: BLE001
        print("login-audit note_failure failed:", type(e).__name__, file=sys.stderr, flush=True)


def note_success(name):
    """A correct login clears the failure counter of that name (a lock that is still running is never cleared by it - login is refused before OE)."""
    k = _lkey(name)
    if k:
        with _lock:
            e = _fails.get(k)
            if e and e.get("until", 0) <= time.time():
                _fails.pop(k, None)


def lock_fields(d):
    """_deny() hook: generic body for login_locked.  Identical for every name."""
    if d.reason != "login_locked":
        return {}
    return {"message": "Too many failed sign-in attempts. Try again later or ask an administrator to unlock the account.",
            "message_zh": "登入失敗次數過多，請稍後再試，或請管理者解除鎖定。", "retry_after": d.ctx.get("retry_after")}


def locked_logins():
    now = time.time()
    with _lock:
        return sorted(({"login": v.get("login", ""), "seconds_left": int(v["until"] - now) + 1, "mode": "delay" if v.get("adm") else "lock"} for v in _fails.values() if v.get("until", 0) > now), key=lambda x: x["login"])


def unlock(name, by="local"):
    """Lift the lock (and the failure counter) of a name.  True when a lock was running."""
    k = _lkey(name)
    if not k:
        return False
    with _lock:
        e = _fails.pop(k, None)
    was = bool(e and e.get("until", 0) > time.time())
    _persist()
    try:
        if LOGIN_AUDIT:
            stored = audit.append(_A.AUDIT_FILE, {"source": "GATEWAY", "action": "LOGIN_UNLOCK", "result": "ALLOW", "reason_code": "account_unlocked", "method": "POST",
                                                  "path": _A.API + "/ValidateLogin", "who": {"login_name": _clean(name, 128), "roles": [], "lab_units": []}, "purpose": "UNSPECIFIED",
                                                  "unlocked_by": _clean(by, 64), "was_locked": was})
            if stored:
                audit_db.submit(_db_event(stored))
    except Exception as e:      # noqa: BLE001
        print("login-audit unlock audit failed:", type(e).__name__, file=sys.stderr, flush=True)
    return was


def admin_api(method, path, token, body):
    """Machine endpoint used by the DE admin API and scripts/unlock_login.sh (header X-Guard-Token = the guard token).  Returns (status, dict)."""
    tok = guard_client.TOKEN
    if not tok or not token or not hmac.compare_digest(str(token).encode(), tok.encode()):
        return 403, {"error": "forbidden"}
    if method == "GET" and path == "/_acl/lockout/list":
        return 200, {"locked": locked_logins(), "threshold": LOCK_THRESHOLD, "window_s": LOCK_WINDOW, "lock_s": LOCK_SECONDS}
    if method == "POST" and path == "/_acl/lockout/unlock":
        login = str((body or {}).get("login") or "").strip() if isinstance(body, dict) else ""
        if not login:
            return 422, {"error": "login_required"}
        return 200, {"login": login, "was_locked": unlock(login, by=str((body or {}).get("by") or "admin"))}
    return 404, {"error": "not_found"}


# ───────────── admin alert (DE api machine endpoint, fail-open) ─────────────
def _alert_url():
    if ALERT_URL:
        return ALERT_URL
    u = guard_client.URL or ""
    return u[:-len("/status")] + "/session-alert" if u.endswith("/status") else ""


_http = []


def _client():
    if not _http:
        c = httpx.Client(timeout=httpx.Timeout(3.0, connect=1.5))
        c.cookies.jar.set_policy(guard_client._NoCookies())      # never retreat from the v1.6.1 cookie-jar fix: a shared client carries no cookies
        _http.append(c)
    return _http[0]


def _ensure_worker():
    if not _worker:
        t = threading.Thread(target=_work, name="login-alert", daemon=True); _worker.append(t); t.start()


def _enqueue(job):
    try:
        _ensure_worker(); _alerts.put_nowait(job)
    except queue.Full:
        _warn("alertq", "alert queue full: alert dropped (the audit row exists)")


def _work():
    while True:
        process(_alerts.get())
        _alerts.task_done()


def process(job):
    """End the old OE session best-effort, then tell the admins.  Never raises."""
    try:
        if job.get("kind") in ("account_locked", "login_throttle", "mfa_throttle"):
            send_alert(job["login"], "", job.get("new_ip", ""), kind=job["kind"], until=job.get("until"))
            return
        raw = _raw.pop(job["old_sid"], None)
        alive = True
        if raw:
            cookie = "JSESSIONID=" + raw
            try:
                s = _fetch_session(cookie)
                alive = bool(s)
                if s: _A.kill_session(cookie, s)
            except Exception as e:      # noqa: BLE001
                _warn("kill", "old session check/kill failed:", type(e).__name__)
        if not alive:
            return                                   # the old session was already dead (logged out / expired in OE): nothing to tell the admins
        send_alert(job["login"], job["old_ip"], job["new_ip"])
    except Exception as e:      # noqa: BLE001
        print("login-audit alert job failed:", type(e).__name__, file=sys.stderr, flush=True)


def send_alert(login, old_ip, new_ip, kind="session_superseded", until=None):
    url = _alert_url()
    if not url or not guard_client.TOKEN:
        _warn("noalert", "admin alert not sent: GUARD_STATUS_URL / token not configured"); return False
    body = {"login": login, "old_ip": old_ip, "new_ip": new_ip, "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()) + "Z", "kind": kind}
    if until:
        body["until"] = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(until)) + "Z"
    for attempt in (0, 1):
        try:
            r = _client().post(url, json=body, headers={"X-Guard-Token": guard_client.TOKEN})
            if r.status_code == 200:
                return True
            raise RuntimeError("http %s" % r.status_code)
        except Exception as e:      # noqa: BLE001
            if attempt:
                print("login-audit: admin alert failed (login not affected):", type(e).__name__, str(e)[:80], file=sys.stderr, flush=True)
                try:
                    if LOGIN_AUDIT: audit.append(_A.AUDIT_FILE, {"source": "GATEWAY", "action": "SESSION_ALERT", "result": "ERROR", "reason_code": "alert_failed", "alert_kind": kind,
                                                                  "who": {"login_name": login, "roles": [], "lab_units": []}, "purpose": "UNSPECIFIED"})
                except Exception: pass
            else:
                time.sleep(0.5)
    return False


def drain(timeout=5.0):
    """Test helper: wait until queued alert jobs are processed."""
    t0 = time.time()
    while time.time() - t0 < timeout:
        if _alerts.unfinished_tasks == 0:
            return True
        time.sleep(0.02)
    return False
