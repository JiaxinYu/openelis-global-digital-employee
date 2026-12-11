"""Second authentication factor (TOTP, RFC 6238) at the access gateway.  New module; app.py calls the small hooks marked `# [mfa:begin ..]`.

Policy (env, default OFF so an existing deployment does not change until it is enabled):
  ACL_MFA=on|off                 master switch (default off)
  ACL_MFA_REQUIRED_ROLES         comma list of who MUST have MFA; tokens: `admin` (login_user.is_admin / OE role Global Administrator), `all-scope` (AllLabUnits), or any OE role name.
                                 Default `admin,all-scope`  (same definition as the admin delay: app.is_privileged).  Everybody else may opt in on /gw-mfa/.
  ACL_MFA_EXEMPT_LOGINS          extra exempt logins (the DEMO logins, ACL_DEMO_LOGINS, are ALWAYS exempt: shared account, no enrollment page)
  ACL_MFA_KEY                    base64 of 32 random bytes (AES-256-GCM key for the TOTP secrets + HMAC key for the recovery codes).  Missing / invalid = MFA cannot work: accounts that
                                 need it are refused (fail CLOSED, reason mfa_unavailable, one log line); the gateway never crashes and other accounts are not affected.
  ACL_MFA_ISSUER                 label shown in the authenticator app (default "astai trial")
  ACL_MFA_MAX_FAILS (5) / ACL_MFA_DELAY_BASE_S (5) / ACL_MFA_DELAY_MAX_S (300) / ACL_MFA_FAIL_WINDOW_S (900)   wrong-code throttle (per account, any IP; progressive delay)
  ACL_MFA_VERIFIED_TTL_HOURS (24) how long a verified session stays verified;  ACL_MFA_STATE_FILE  state file (default: next to the audit key, /audit volume)

Enforcement = WHITELIST on every request (decide() -> gate()): a session of an account that needs MFA is usable only when its session hash (HMAC, same as login_audit) is in the verified set.
A fresh OE login always has a new JSESSIONID, so it starts unverified; a gateway restart loses nothing (the verified set is persisted, hashes only).  Only /Logout is let through while pending.
Storage: atomically written JSON in the /audit volume (like the single-session state) - the gateway's DB role is read-only by design and a new table would need a DB migration + a new
write role on every box; the secrets in the file are AES-GCM encrypted (AAD = account hash), recovery codes are HMAC-SHA256(salt) hashes.
Nothing secret (code, secret, otpauth URI, recovery code, CSRF token, cookie) is ever written to audit rows or logs.
"""
import base64, hashlib, hmac, html, json, os, re, secrets, struct, sys, threading, time, urllib.parse, uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import audit
import audit_db
import guard_client
import login_audit

E = os.environ.get
try:                                                    # pinned in requirements.txt; a base image without them must not crash the gateway -> MFA unusable (fail closed)
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    import segno
    LIBS_OK = True
except Exception:       # noqa: BLE001
    AESGCM = segno = None
    LIBS_OK = False

_A = None
_clock = time.time                                   # tests replace this
_lock = threading.RLock()
_warned = set()
BASE = "/api/OpenELIS-Global/gw-mfa"
SECRET_BYTES, STEP, DIGITS, WINDOW = 20, 30, 6, 1
RECOVERY_COUNT, RECOVERY_LEN = 10, 10
RC_ALPHABET = "ABCDEFGHJKMNPQRSTVWXYZ"                  # letters only (never a 6-digit string -> unambiguous with a TOTP code), no I/L/O/U


def _flag(name, default=False):
    v = (E(name) or "").strip().lower()
    return default if not v else v in ("1", "true", "yes", "on")


def _int(name, d, lo):
    try: return max(lo, int(E(name, str(d))))
    except ValueError: return d


ENABLED = False
ISSUER = "astai trial"
REQUIRED = ("admin", "all-scope")
EXEMPT = frozenset()
MAX_FAILS = DELAY_BASE = DELAY_MAX = FAIL_WINDOW = VERIFIED_TTL = 0
_KEY = None
_KEY_ERR = "missing"


def configure():
    """(Re)read the environment.  Called at import; tests call it after changing env."""
    global ENABLED, ISSUER, REQUIRED, EXEMPT, MAX_FAILS, DELAY_BASE, DELAY_MAX, FAIL_WINDOW, VERIFIED_TTL, _KEY, _KEY_ERR
    ENABLED = _flag("ACL_MFA", False)
    ISSUER = (E("ACL_MFA_ISSUER") or "astai trial").strip()[:60] or "astai trial"
    REQUIRED = tuple(x.strip() for x in (E("ACL_MFA_REQUIRED_ROLES") or "admin,all-scope").split(",") if x.strip())
    EXEMPT = frozenset(x.strip().casefold() for x in (E("ACL_MFA_EXEMPT_LOGINS") or "").split(",") if x.strip())
    MAX_FAILS = _int("ACL_MFA_MAX_FAILS", 5, 3)
    DELAY_BASE = _int("ACL_MFA_DELAY_BASE_S", 5, 1)
    DELAY_MAX = max(DELAY_BASE, _int("ACL_MFA_DELAY_MAX_S", 300, 1))
    FAIL_WINDOW = _int("ACL_MFA_FAIL_WINDOW_S", 900, 60)
    VERIFIED_TTL = _int("ACL_MFA_VERIFIED_TTL_HOURS", 24, 1) * 3600
    _KEY, _KEY_ERR = None, "missing"
    raw = (E("ACL_MFA_KEY") or "").strip()
    if raw:
        _KEY_ERR = "invalid"
        for dec in (base64.b64decode, base64.urlsafe_b64decode):
            try:
                k = dec(raw + "=" * (-len(raw) % 4))
                if len(k) == 32:
                    _KEY, _KEY_ERR = k, ""
                    break
            except Exception:       # noqa: BLE001
                pass
    with _lock:
        _st["loaded"] = False


def bind(app_module):
    global _A
    _A = app_module


def _warn(once_key, *msg):
    if once_key in _warned:
        return
    _warned.add(once_key); print("mfa:", *msg, file=sys.stderr, flush=True)


def usable():
    """MFA can really be enforced / verified: switch on, libraries present, key valid.  Logs the reason once when it is on but not usable."""
    if not ENABLED:
        return False
    if not LIBS_OK:
        _warn("libs", "ACL_MFA=on but the cryptography / segno libraries are missing: accounts that need MFA are refused (fail closed)"); return False
    if _KEY is None:
        _warn("key", "ACL_MFA=on but ACL_MFA_KEY is %s (needs base64 of 32 bytes): accounts that need MFA are refused (fail closed)" % _KEY_ERR); return False
    return True


# ───────────── TOTP (RFC 6238 / RFC 4226) ─────────────
def hotp(secret, counter, digits=DIGITS):
    h = hmac.new(secret, struct.pack(">Q", counter), hashlib.sha1).digest()
    o = h[-1] & 0x0F
    return "%0*d" % (digits, (struct.unpack(">I", h[o:o + 4])[0] & 0x7FFFFFFF) % (10 ** digits))


def totp(secret, t=None, step=STEP, digits=DIGITS):
    return hotp(secret, int((_clock() if t is None else t) // step), digits)


def verify_totp(secret, code, now=None, last_step=-1):
    """-> (step | None, reason).  +-1 step of clock skew; a time step that was already accepted for the account (step <= last_step) is a replay.  Every candidate is compared in constant time."""
    code = re.sub(r"[\s-]", "", str(code or ""))
    if not re.fullmatch(r"\d{%d}" % DIGITS, code):
        return None, "format"
    cur = int((_clock() if now is None else now) // STEP)
    hit = None
    for off in range(-WINDOW, WINDOW + 1):
        if hmac.compare_digest(hotp(secret, cur + off).encode(), code.encode()) and hit is None:
            hit = cur + off
    if hit is None:
        return None, "mismatch"
    if hit <= last_step:
        return None, "replay"
    return hit, ""


def new_secret():
    return secrets.token_bytes(SECRET_BYTES)


def b32(secret):
    return base64.b32encode(secret).decode().rstrip("=")


def otpauth_uri(login, secret, issuer=None):
    iss = issuer or ISSUER
    return "otpauth://totp/%s:%s?secret=%s&issuer=%s&algorithm=SHA1&digits=%d&period=%d" % (urllib.parse.quote(iss, safe=""), urllib.parse.quote(login, safe=""), b32(secret),
                                                                                         urllib.parse.quote(iss, safe=""), DIGITS, STEP)


def qr_svg(text):
    """Server-side inline SVG (segno, pure Python, no network)."""
    return segno.make(text, error="m").svg_inline(scale=5, border=2, dark="#161616", light="#ffffff", title="QR", desc="TOTP enrollment")


# ───────────── encryption / hashing ─────────────
def _ukey(login):
    return login_audit._lkey(login)


def encrypt_secret(secret, ukey):
    nonce = os.urandom(12)
    return base64.b64encode(nonce + AESGCM(_KEY).encrypt(nonce, secret, b"mfa-v1:" + ukey.encode())).decode()


def decrypt_secret(blob, ukey):
    raw = base64.b64decode(blob)
    return AESGCM(_KEY).decrypt(raw[:12], raw[12:], b"mfa-v1:" + ukey.encode())


def _rc_hash(salt, code):
    return hmac.new(hmac.new(_KEY, b"mfa-recovery-v1", hashlib.sha256).digest(), salt + code.encode(), hashlib.sha256).hexdigest()


def norm_recovery(code):
    return re.sub(r"[\s-]", "", str(code or "")).upper()


def new_recovery_codes():
    """-> (plain codes shown ONCE as XXXXX-XXXXX, records to store: salt + hash + used flag)."""
    plain, recs = [], []
    for _ in range(RECOVERY_COUNT):
        c = "".join(secrets.choice(RC_ALPHABET) for _ in range(RECOVERY_LEN))
        salt = os.urandom(8)
        plain.append(c[:5] + "-" + c[5:]); recs.append({"s": salt.hex(), "h": _rc_hash(salt, c), "u": 0})
    return plain, recs


# ───────────── state (JSON, atomic) ─────────────
_st = {"loaded": False, "users": {}, "verified": {}}
_enroll = {}                                        # session hash -> {"login", "secret", "ts"}; MEMORY ONLY (an unconfirmed secret is never persisted)
_tf = {}                                            # account hash -> {"n", "last", "until", "level"}: wrong-code throttle (memory; a restart only resets a delay, never a secret)
ENROLL_TTL = 15 * 60
_plock = threading.Lock()


def _path():
    return E("ACL_MFA_STATE_FILE") or os.path.join(os.path.dirname(_A.AUDIT_FILE), ".mfa_v1.json")


def _load():
    with _lock:
        if _st["loaded"]:
            return
        _st.update(users={}, verified={}, loaded=True)
        try:
            with open(_path(), encoding="utf-8") as f:
                doc = json.load(f)
            _st["users"] = dict(doc.get("users") or {}); _st["verified"] = dict(doc.get("verified") or {})
        except FileNotFoundError:
            pass
        except Exception as e:      # noqa: BLE001
            _warn("load", "state file unreadable (starting empty - enrolled accounts must re-enroll):", type(e).__name__)


def _save():
    tmp = None
    try:
        with _plock:
            p = _path(); tmp = "%s.tmp%d.%d.%s" % (p, os.getpid(), threading.get_ident(), uuid.uuid4().hex[:8])
            with _lock:
                doc = {"v": 1, "users": json.loads(json.dumps(_st["users"])), "verified": dict(_st["verified"])}
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(doc, f, sort_keys=True)
            os.replace(tmp, p); tmp = None
        return True
    except Exception as e:      # noqa: BLE001
        _warn("save", "state file not written:", type(e).__name__); return False
    finally:
        if tmp is not None:
            try: os.remove(tmp)
            except OSError: pass


def start():
    _load()


def reset_for_tests():
    with _lock:
        _st.update(users={}, verified={}, loaded=False); _enroll.clear(); _tf.clear()
    _warned.clear()


def _record(login):
    _load()
    with _lock:
        return _st["users"].get(_ukey(login))


def has_record(login):
    return _record(login) is not None


def _prune_verified(now):
    for h in [h for h, v in _st["verified"].items() if now - v.get("ts", 0) > VERIFIED_TTL]:
        _st["verified"].pop(h, None)
    if len(_st["verified"]) > 5000:
        for h in sorted(_st["verified"], key=lambda h: _st["verified"][h].get("ts", 0))[:len(_st["verified"]) - 5000]:
            _st["verified"].pop(h, None)


def _mark_verified(shs, login):
    now = _clock()
    with _lock:
        _st["verified"][shs] = {"ts": now, "u": _ukey(login)}; _prune_verified(now)
    return _save()


def is_verified(shs, login):
    _load()
    with _lock:
        v = _st["verified"].get(shs)
        if not v:
            return False
        if _clock() - v.get("ts", 0) > VERIFIED_TTL:
            _st["verified"].pop(shs, None); return False
        return hmac.compare_digest(str(v.get("u", "")).encode(), _ukey(login).encode())


def forget(shs):
    _load()
    with _lock:
        had = _st["verified"].pop(shs, None) is not None
        _enroll.pop(shs, None)
    if had:
        _save()


# ───────────── policy ─────────────
def is_exempt(login):
    return (login or "").casefold() in EXEMPT or (login or "") in _A.DEMO_LOGINS


def required_by_policy(ident, roles):
    roles = roles or ()
    for tok in REQUIRED:
        if tok == "admin" and (bool(ident and ident.get("is_admin")) or _A.ADMIN_ROLE in roles):
            return True
        if tok == "all-scope" and bool(ident and ident.get("has_all")):
            return True
        if tok not in ("admin", "all-scope") and tok in roles:
            return True
    return False


def classify(login, ident, roles):
    """exempt | required | enrolled (opt-in, active) | optional (not enrolled)."""
    if is_exempt(login):
        return "exempt"
    if required_by_policy(ident, roles):
        return "required"
    return "enrolled" if has_record(login) else "optional"


def gate(cookie, login, ident, roles, rel):
    """decide() hook (every request of an authenticated session): a Decision to refuse, or None.  Only /Logout passes while the second factor is pending."""
    if not ENABLED:
        return None
    shs = login_audit.shash(login_audit.jsid(cookie))
    if rel == "/Logout":
        forget(shs); return None
    cls = classify(login, ident, roles)
    if cls in ("exempt", "optional"):
        return None
    if not usable():
        return _A.Decision(False, 403, "mfa_unavailable", ident=ident, roles=roles)
    if shs and is_verified(shs, login):
        return None
    return _A.Decision(False, 401, "mfa_required", ident=ident, roles=roles)


def deny_fields(d):
    if d.reason != "mfa_required":
        return {}
    return {"mfa_url": BASE + "/", "message": "A second authentication step is required."}


# ───────────── wrong-code throttle (per account, any IP) ─────────────
def _delay_s(level):
    return min(DELAY_MAX, DELAY_BASE * (2 ** min(level, 30)))


def throttle_wait(ukey, now=None):
    now = now or _clock()
    with _lock:
        e = _tf.get(ukey)
        return int(e["until"] - now) + 1 if e and e.get("until", 0) > now else 0


def throttle_fail(ukey, now=None):
    """-> True when this failure started the delay episode (audit + alert once)."""
    now = now or _clock(); first = False
    with _lock:
        e = _tf.get(ukey)
        if not e or now - e.get("last", 0) > FAIL_WINDOW:
            e = _tf[ukey] = {"n": 0, "last": now, "until": 0.0, "level": -1}
        e["n"] += 1; e["last"] = now
        if e["n"] >= MAX_FAILS:
            first = e["level"] < 0
            e["level"] += 1; e["until"] = now + _delay_s(e["level"])
        if len(_tf) > 5000:
            for k in sorted(_tf, key=lambda k: _tf[k]["last"])[:len(_tf) - 5000]:
                _tf.pop(k, None)
    return first


def throttle_ok(ukey):
    with _lock:
        _tf.pop(ukey, None)


# ───────────── i18n ─────────────
LANGS = ("zh-TW", "en", "ja")
S = {
    "zh-TW": dict(
        title="二階段驗證", enter_title="輸入驗證碼", enter_intro="請輸入驗證器 App 顯示的 6 位數驗證碼，或一組復原碼。", code="驗證碼或復原碼", submit="驗證",
        invalid="驗證碼不正確，請再試一次。", wait="嘗試次數過多，請稍候再試。", enroll_title="設定二階段驗證", enroll_intro="用 Google Authenticator 或 Microsoft Authenticator 掃描下方 QR code，再輸入 App 顯示的 6 位數驗證碼完成設定。此畫面只顯示一次。",
        manual="無法掃描時，請手動輸入金鑰：", uri="或在 App 內使用此 otpauth 連結：", confirm="確認並啟用", rc_title="請保存您的復原碼",
        rc_intro="以下 10 組復原碼只會顯示這一次，每組只能使用一次；手機遺失時可用來登入。請妥善保存。", cont="我已保存，繼續", status_title="二階段驗證設定",
        on_required="您的帳號必須使用二階段驗證（已啟用）。", on_optional="二階段驗證已啟用。", off_optional="二階段驗證未啟用（選用）。", enable="啟用二階段驗證", disable="停用二階段驗證",
        disable_intro="停用需輸入目前的驗證碼或一組復原碼。", disable_required="管理者帳號不可自行停用。", back="返回系統", exempt="此帳號不適用二階段驗證。", unavailable="二階段驗證目前無法使用，請聯絡管理者。",
        signin="請先登入。", signin_link="前往登入頁", off="二階段驗證未啟用。", error="發生錯誤，請重新操作。", expired="畫面已逾時，請重新整理。", done="二階段驗證已停用。", logout="登出"),
    "en": dict(
        title="Two-step verification", enter_title="Enter your code", enter_intro="Enter the 6-digit code from your authenticator app, or one of your recovery codes.", code="Code or recovery code", submit="Verify",
        invalid="That code is not valid. Please try again.", wait="Too many attempts. Please wait and try again.", enroll_title="Set up two-step verification",
        enroll_intro="Scan the QR code with Google Authenticator or Microsoft Authenticator, then enter the 6-digit code it shows to finish. This screen is shown only once.",
        manual="Can't scan? Enter this key manually:", uri="Or use this otpauth link in the app:", confirm="Confirm and enable", rc_title="Save your recovery codes",
        rc_intro="These 10 recovery codes are shown only now. Each works once and lets you sign in if you lose your phone. Store them safely.", cont="I have saved them, continue", status_title="Two-step verification settings",
        on_required="Two-step verification is required for your account (active).", on_optional="Two-step verification is on.", off_optional="Two-step verification is off (optional).", enable="Turn on two-step verification",
        disable="Turn off two-step verification", disable_intro="Enter your current code or a recovery code to turn it off.", disable_required="Administrator accounts cannot turn this off themselves.",
        back="Back to the system", exempt="Two-step verification does not apply to this account.", unavailable="Two-step verification is not available right now. Please contact an administrator.",
        signin="Please sign in first.", signin_link="Go to sign in", off="Two-step verification is not enabled.", error="Something went wrong. Please start again.", expired="This page expired. Please reload.",
        done="Two-step verification is turned off.", logout="Sign out"),
    "ja": dict(
        title="二段階認証", enter_title="認証コードの入力", enter_intro="認証アプリに表示される6桁のコード、またはリカバリーコードを入力してください。", code="認証コードまたはリカバリーコード", submit="確認",
        invalid="コードが正しくありません。もう一度お試しください。", wait="試行回数が多すぎます。しばらくしてからお試しください。", enroll_title="二段階認証の設定",
        enroll_intro="Google Authenticator または Microsoft Authenticator で下の QR コードを読み取り、表示された6桁のコードを入力して完了します。この画面は一度だけ表示されます。",
        manual="読み取れない場合は、次のキーを手入力してください：", uri="またはアプリでこの otpauth リンクを使用：", confirm="確認して有効化", rc_title="リカバリーコードを保存してください",
        rc_intro="次の10個のリカバリーコードは今回だけ表示されます。各コードは1回のみ使用でき、スマートフォンを紛失したときにログインできます。安全に保管してください。", cont="保存しました。続行", status_title="二段階認証の設定",
        on_required="このアカウントでは二段階認証が必須です（有効）。", on_optional="二段階認証は有効です。", off_optional="二段階認証は無効です（任意）。", enable="二段階認証を有効にする", disable="二段階認証を無効にする",
        disable_intro="無効にするには、現在のコードまたはリカバリーコードを入力してください。", disable_required="管理者アカウントは自分で無効にできません。", back="システムに戻る", exempt="このアカウントには二段階認証は適用されません。",
        unavailable="二段階認証は現在利用できません。管理者に連絡してください。", signin="先にサインインしてください。", signin_link="サインインへ", off="二段階認証は有効になっていません。", error="エラーが発生しました。最初からやり直してください。",
        expired="ページの有効期限が切れました。再読み込みしてください。", done="二段階認証を無効にしました。", logout="サインアウト"),
}


def pick_lang(headers, query_lang=""):
    q = (query_lang or "").strip()
    for L in LANGS:
        if q.lower() == L.lower():
            return L
    if q.lower().startswith("zh"):
        return "zh-TW"
    if q.lower().startswith("ja"):
        return "ja"
    best, bq = "en", -1.0
    for part in (headers.get("Accept-Language") or "").split(","):
        tag, _, qs = part.strip().partition(";q=")
        tag = tag.strip().lower()
        try: w = float(qs) if qs else 1.0
        except ValueError: w = 0.0
        pl = "zh-TW" if tag.startswith("zh") else "ja" if tag.startswith("ja") else "en" if tag.startswith("en") else ""
        if pl and w > bq:
            best, bq = pl, w
    return best


CSS = ("body{font:16px/1.5 'IBM Plex Sans',system-ui,sans-serif;background:#f4f4f4;color:#161616;margin:0}main{max-width:30rem;margin:4rem auto;background:#fff;padding:2rem;border-top:3px solid #0f62fe}"
       "h1{font-size:1.5rem;font-weight:400;margin:0 0 1rem}input[type=text]{width:100%;box-sizing:border-box;padding:.7rem;font-size:1.1rem;border:0;border-bottom:1px solid #8d8d8d;background:#f4f4f4;letter-spacing:.15em}"
       "button,a.btn{display:inline-block;margin-top:1rem;padding:.8rem 1.5rem;background:#0f62fe;color:#fff;border:0;font-size:1rem;cursor:pointer;text-decoration:none}button.sec{background:#393939}"
       ".err{background:#fff1f1;border-left:4px solid #da1e28;padding:.6rem .8rem;margin-bottom:1rem}.ok{background:#defbe6;border-left:4px solid #24a148;padding:.6rem .8rem;margin-bottom:1rem}"
       "code{word-break:break-all;background:#f4f4f4;padding:.1rem .3rem}.qr{text-align:center}.qr svg{max-width:14rem;height:auto}ol.rc{columns:2;font:1rem monospace}label{display:block;margin:1rem 0 .3rem}")


def _page(L, body, status=200, extra=(), tk="title"):
    s = S[L]
    doc = ("<!doctype html><html lang=\"%s\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\"><meta name=\"robots\" content=\"noindex\">"
           "<title>%s</title><style>%s</style></head><body><main><h1>%s</h1>%s</main></body></html>") % (L, html.escape(s["title"]), CSS, html.escape(s[tk]), body)
    hd = [("Content-Type", "text/html; charset=utf-8"), ("Cache-Control", "no-store"), ("Pragma", "no-cache"), ("X-Content-Type-Options", "nosniff"), ("X-Frame-Options", "DENY"),
          ("Referrer-Policy", "no-referrer"), ("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; img-src data:; form-action 'self'; base-uri 'none'; frame-ancestors 'none'")]
    return status, hd + list(extra), doc.encode("utf-8")


def _form(L, action, csrf, fields, button, secondary=False):
    return ("<form method=\"post\" action=\"%s\"><input type=\"hidden\" name=\"csrf\" value=\"%s\"><input type=\"hidden\" name=\"lang\" value=\"%s\">%s<button type=\"submit\"%s>%s</button></form>"
            % (html.escape(action), html.escape(csrf), html.escape(L), fields, " class=\"sec\"" if secondary else "", html.escape(button)))


def _code_field(L):
    return "<label for=\"code\">%s</label><input id=\"code\" name=\"code\" type=\"text\" inputmode=\"text\" autocomplete=\"one-time-code\" maxlength=\"24\" autofocus required>" % html.escape(S[L]["code"])


# ───────────── request handling ─────────────
def csrf_token(shs):
    return audit.qhash(_A.hkey(), "mfa-csrf:" + shs)


def _ctx(headers, peer):
    return {"ip": login_audit.client_ip(headers, peer), "peer": str(login_audit._ip(headers.get("X-Real-IP")) or peer or ""), "ua": login_audit._clean(headers.get("User-Agent"), login_audit.UA_MAX),
            "rid": login_audit._clean(headers.get("X-Request-Id"), 64) or uuid.uuid4().hex[:16]}


_SAFE_DETAIL = {"why", "step_used", "recovery_left", "by", "was_enrolled", "kind", "fails", "wait_s", "cls"}


def audit_event(ctx, action, result, reason, login, **detail):
    """MFA audit row (hash chain JSONL + oe_audit DB).  Only whitelisted, non-secret detail keys; never a code / secret / URI / recovery code."""
    try:
        if not login_audit.LOGIN_AUDIT:
            return
        ctx = ctx or {"ip": "", "peer": "", "ua": "", "rid": ""}
        ev = {"source": "GATEWAY", "action": action, "result": result, "reason_code": reason, "method": "POST", "path": BASE, "purpose": "UNSPECIFIED",
              "who": {"login_name": login_audit._clean(login, 128), "roles": [], "lab_units": []}, "client_ip": ctx["ip"], "peer_ip": ctx["peer"], "user_agent": ctx["ua"], "request_id": ctx["rid"]}
        ev.update({k: v for k, v in detail.items() if k in _SAFE_DETAIL})
        stored = audit.append(_A.AUDIT_FILE, ev)
        if stored:
            audit_db.submit(login_audit._db_event(stored))
    except Exception as e:      # noqa: BLE001
        print("mfa audit failed:", type(e).__name__, file=sys.stderr, flush=True)


def _session(headers):
    """-> (cookie, shs, login, ident, roles) for a signed-in, enabled account, or None when nobody is signed in."""
    cookie = headers.get("Cookie", "")
    if not login_audit.jsid(cookie):
        return None
    sess = _A.get_session(cookie)
    if not sess:
        return None
    login = sess.get("loginName") or ""
    ident = _A.identity(login)
    roles = {str(r) for r in (sess.get("roles") or [])}
    if ident is None or ident["disabled"]:
        return None
    if login in _A.DEMO_LOGINS:
        ident = _A.bind_demo(ident); roles = {r for r in roles if r != _A.ADMIN_ROLE}
    ident["roles"] = roles
    return cookie, login_audit.shash(login_audit.jsid(cookie)), login, ident, roles


def _redirect(url):
    return 303, [("Location", url), ("Cache-Control", "no-store"), ("Content-Type", "text/plain; charset=utf-8")], b""


def _enroll_page(L, shs, login, err="", status=200):
    en = _enroll.get(shs)
    uri = otpauth_uri(login, en["secret"])
    s = S[L]
    body = ("<p>%s</p>%s<div class=\"qr\">%s</div><p>%s<br><code>%s</code></p><p>%s<br><code>%s</code></p>" % (html.escape(s["enroll_intro"]), ("<div class=\"err\">%s</div>" % html.escape(err)) if err else "",
            qr_svg(uri), html.escape(s["manual"]), html.escape(b32(en["secret"])), html.escape(s["uri"]), html.escape(uri)))
    body += _form(L, BASE + "/enroll", csrf_token(shs), _code_field(L).replace("maxlength=\"24\"", "maxlength=\"7\" pattern=\"[0-9 ]*\""), s["confirm"])
    return _page(L, body, status, tk="enroll_title")


def _start_enroll(shs, login, ctx):
    now = _clock()
    with _lock:
        for k in [k for k, v in _enroll.items() if now - v["ts"] > ENROLL_TTL]:
            _enroll.pop(k, None)
        en = _enroll.get(shs)
        fresh = en is None
        if fresh:
            _enroll[shs] = {"login": login, "secret": new_secret(), "ts": now}
    if fresh:
        audit_event(ctx, "MFA_ENROLL_START", "ALLOW", "mfa_enroll_start", login)


def _verify_input(rec, ukey, raw):
    """Check a TOTP code or a recovery code against the account record.  -> (ok, kind, step, reason).  Does NOT save."""
    code = re.sub(r"[\s-]", "", str(raw or ""))
    if re.fullmatch(r"\d{%d}" % DIGITS, code):
        try: secret = decrypt_secret(rec["secret"], ukey)
        except Exception:       # noqa: BLE001
            _warn("decrypt", "a stored TOTP secret can not be decrypted (wrong ACL_MFA_KEY?)"); return False, "totp", None, "decrypt"
        step, why = verify_totp(secret, code, last_step=int(rec.get("last_step", -1)))
        return step is not None, "totp", step, why
    rc = norm_recovery(raw)
    hit = -1
    for i, r in enumerate(rec.get("rc") or []):                          # no early exit: same work for every code
        ok = hmac.compare_digest(_rc_hash(bytes.fromhex(r["s"]), rc).encode(), r["h"].encode()) and not r.get("u")
        if ok and hit < 0:
            hit = i
    return hit >= 0 and len(rc) == RECOVERY_LEN, "recovery", hit, ("" if hit >= 0 else "mismatch")


def _attempt(L, shs, login, rec, ukey, raw, ctx):
    """Shared by verify / disable: throttle, check, bookkeeping.  -> (ok, kind, response-or-None)."""
    wait = throttle_wait(ukey)
    if wait:
        return False, "", _page(L, "<div class=\"err\">%s</div>" % html.escape(S[L]["wait"]), 429, [("Retry-After", str(wait))])
    with _lock:                                                          # check + mark used atomically: two parallel requests can not both spend one code / time step
        ok, kind, val, why = _verify_input(rec, ukey, raw)
        if ok:
            if kind == "totp":
                rec["last_step"] = val
            else:
                rec["rc"][val]["u"] = 1
    if ok:
        throttle_ok(ukey)
        return True, kind, None
    first = throttle_fail(ukey)
    audit_event(ctx, "MFA_FAIL", "DENY", "mfa_code_rejected", login, kind=kind, why="replay" if why == "replay" else "invalid")
    if first:
        audit_event(ctx, "MFA_THROTTLE", "DENY", "mfa_throttled", login, fails=MAX_FAILS)
        login_audit._enqueue(dict(kind="mfa_throttle", login=login, new_ip=ctx["ip"], until=_clock() + DELAY_MAX))
    wait = throttle_wait(ukey)
    return False, kind, (_page(L, "<div class=\"err\">%s</div>" % html.escape(S[L]["wait"]), 429, [("Retry-After", str(wait))]) if wait else None)


def handle(method, path, headers, body, client_address=None):
    """Pages under /api/OpenELIS-Global/gw-mfa/ (nginx passes them to the sidecar).  Returns (status, headers, body bytes).  Never raises."""
    L = "en"
    try:
        u = urllib.parse.urlsplit(path)
        sub = u.path[len(BASE):].strip("/") if u.path.startswith(BASE) else ""
        form = {k: v[0] for k, v in urllib.parse.parse_qs((body or b"").decode("utf-8", "replace"), keep_blank_values=True).items()} if method == "POST" else {}
        qs = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        L = pick_lang(headers, form.get("lang") or qs.get("lang") or "")
        if not ENABLED:
            return _page(L, "<p>%s</p>" % html.escape(S[L]["off"]), 404)
        peer = (client_address or ("",))[0]
        sess = _session(headers)
        if not sess:
            return _page(L, "<p>%s</p><a class=\"btn\" href=\"/login\">%s</a>" % (html.escape(S[L]["signin"]), html.escape(S[L]["signin_link"])), 401)
        cookie, shs, login, ident, roles = sess
        ctx = _ctx(headers, peer)
        cls = classify(login, ident, roles)
        if cls == "exempt":
            return _page(L, "<p>%s</p><a class=\"btn\" href=\"/\">%s</a>" % (html.escape(S[L]["exempt"]), html.escape(S[L]["back"])), 403)
        if not usable():
            return _page(L, "<div class=\"err\">%s</div>" % html.escape(S[L]["unavailable"]), 503)
        ukey, rec, csrf = _ukey(login), _record(login), csrf_token(shs)
        verified = is_verified(shs, login)
        s = S[L]
        if method == "POST":
            if not hmac.compare_digest(str(form.get("csrf", "")).encode(), csrf.encode()):
                return _page(L, "<div class=\"err\">%s</div>" % html.escape(s["expired"]), 403)
            if sub == "verify":
                if rec is None or verified:
                    return _redirect(BASE + "/?lang=" + L)
                ok, kind, resp = _attempt(L, shs, login, rec, ukey, form.get("code"), ctx)
                if ok:
                    _mark_verified(shs, login); _save()
                    left = sum(1 for r in rec.get("rc") or [] if not r.get("u"))
                    audit_event(ctx, "MFA_RECOVERY_USED" if kind == "recovery" else "MFA_OK", "ALLOW", "mfa_recovery_used" if kind == "recovery" else "mfa_ok", login, recovery_left=left)
                    return _redirect("/")
                return resp or _verify_page(L, shs, csrf, s["invalid"], 401)
            if sub == "start":                                           # opt-in (accounts that do not need MFA) - required accounts are enrolled through the GET page
                if rec is not None or cls == "required" or not verified and cls == "enrolled":
                    return _redirect(BASE + "/?lang=" + L)
                _start_enroll(shs, login, ctx)
                return _enroll_page(L, shs, login)
            if sub == "enroll":
                en = _enroll.get(shs)
                if rec is not None or en is None or _clock() - en["ts"] > ENROLL_TTL:
                    return _redirect(BASE + "/?lang=" + L)
                wait = throttle_wait(ukey)
                if wait:
                    return _page(L, "<div class=\"err\">%s</div>" % html.escape(s["wait"]), 429, [("Retry-After", str(wait))])
                step, why = verify_totp(en["secret"], form.get("code"))
                if step is None:
                    if throttle_fail(ukey):
                        audit_event(ctx, "MFA_THROTTLE", "DENY", "mfa_throttled", login, fails=MAX_FAILS)
                        login_audit._enqueue(dict(kind="mfa_throttle", login=login, new_ip=ctx["ip"], until=_clock() + DELAY_MAX))
                    audit_event(ctx, "MFA_FAIL", "DENY", "mfa_enroll_code_rejected", login, kind="totp", why="invalid")
                    return _enroll_page(L, shs, login, s["invalid"], 401)
                plain, recs = new_recovery_codes()
                with _lock:
                    _st["users"][ukey] = {"login": login_audit._clean(login, 128), "secret": encrypt_secret(en["secret"], ukey), "enrolled": int(_clock()), "last_step": step, "rc": recs}
                    _enroll.pop(shs, None)
                throttle_ok(ukey)
                _mark_verified(shs, login); _save()
                audit_event(ctx, "MFA_ENROLLED", "ALLOW", "mfa_enrolled", login, cls=cls)
                body_html = "<p>%s</p><ol class=\"rc\">%s</ol><a class=\"btn\" href=\"/\">%s</a>" % (
                    html.escape(s["rc_intro"]), "".join("<li>%s</li>" % html.escape(c) for c in plain), html.escape(s["cont"]))
                return _page(L, body_html, tk="rc_title")
            if sub == "disable":
                if rec is None or cls == "required" or not verified:
                    return _redirect(BASE + "/?lang=" + L)
                ok, kind, resp = _attempt(L, shs, login, rec, ukey, form.get("code"), ctx)
                if not ok:
                    return resp or _status_page(L, shs, login, cls, rec, csrf, s["invalid"], 401)
                with _lock:
                    _st["users"].pop(ukey, None)
                _save()
                audit_event(ctx, "MFA_DISABLED", "ALLOW", "mfa_self_disabled", login)
                return _page(L, "<div class=\"ok\">%s</div><a class=\"btn\" href=\"/\">%s</a>" % (html.escape(s["done"]), html.escape(s["back"])))
            return _page(L, "<div class=\"err\">%s</div>" % html.escape(s["error"]), 404)
        # GET
        if cls == "required" and not verified:
            if rec is not None:
                return _verify_page(L, shs, csrf)
            _start_enroll(shs, login, ctx)
            return _enroll_page(L, shs, login)
        if cls == "enrolled" and not verified:
            return _verify_page(L, shs, csrf)
        return _status_page(L, shs, login, cls, rec, csrf)
    except Exception as e:      # noqa: BLE001
        print("mfa handle failed:", type(e).__name__, str(e)[:120], file=sys.stderr, flush=True)
        return _page(L, "<div class=\"err\">%s</div>" % html.escape(S[L]["error"]), 503)


def _verify_page(L, shs, csrf, err="", status=200):
    s = S[L]
    body = "<p>%s</p>%s" % (html.escape(s["enter_intro"]), ("<div class=\"err\">%s</div>" % html.escape(err)) if err else "")
    return _page(L, body + _form(L, BASE + "/verify", csrf, _code_field(L), s["submit"]), status, tk="enter_title")


def _status_page(L, shs, login, cls, rec, csrf, err="", status=200):
    s = S[L]
    if cls == "required":
        body = "<div class=\"ok\">%s</div>" % html.escape(s["on_required"]) + "<p>%s</p>" % html.escape(s["disable_required"])
    elif rec is not None:
        body = "<div class=\"ok\">%s</div><p>%s</p>%s" % (html.escape(s["on_optional"]), html.escape(s["disable_intro"]), ("<div class=\"err\">%s</div>" % html.escape(err)) if err else "")
        body += _form(L, BASE + "/disable", csrf, _code_field(L), s["disable"], True)
    else:
        body = "<p>%s</p>" % html.escape(s["off_optional"]) + _form(L, BASE + "/start", csrf, "", s["enable"])
    return _page(L, body + "<p><a class=\"btn\" href=\"/\">%s</a></p>" % html.escape(s["back"]), status, tk="status_title")


# ───────────── admin (machine endpoint, guard token) ─────────────
def reset(login, by="admin", ctx=None):
    """Remove the account's MFA (secret + recovery codes) and drop its verified sessions; the account re-enrolls on its next sign-in.  True when it was enrolled."""
    _load()
    uk = _ukey(login)
    if not uk:
        return False
    with _lock:
        was = _st["users"].pop(uk, None) is not None
        for h in [h for h, v in _st["verified"].items() if v.get("u") == uk]:
            _st["verified"].pop(h, None)
        for h in [h for h, v in _enroll.items() if _ukey(v["login"]) == uk]:
            _enroll.pop(h, None)
    throttle_ok(uk)
    _save()
    audit_event(ctx, "MFA_RESET", "ALLOW", "mfa_reset", login, by=login_audit._clean(by, 64), was_enrolled=was)
    return was


def admin_api(method, path, token, body):
    tok = guard_client.TOKEN
    if not tok or not token or not hmac.compare_digest(str(token).encode(), tok.encode()):
        return 403, {"error": "forbidden"}
    if method == "POST" and path == "/_acl/mfa/reset":
        login = str((body or {}).get("login") or "").strip() if isinstance(body, dict) else ""
        if not login:
            return 422, {"error": "login_required"}
        return 200, {"login": login, "was_enrolled": reset(login, by=str((body or {}).get("by") or "admin"))}
    if method == "GET" and path == "/_acl/mfa/list":
        _load()
        with _lock:
            logins = sorted(v.get("login", "") for v in _st["users"].values())
        return 200, {"enabled": ENABLED, "usable": usable(), "enrolled": logins}
    return 404, {"error": "not_found"}


configure()
