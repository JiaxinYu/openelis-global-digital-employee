"""oe-full 數位員工 Bridge sidecar（取代 repo 的 Java DigitalEmployeeBridgeController，因官方 OE 映像不含它）。

路徑：/api/OpenELIS-Global/rest/digital-employee/<sub>  →  DE_API_URL/internal/v1/<sub>
與 Java bridge 相同的安全不變式：
  * 以瀏覽器帶來的 OE session cookie 向 OE /session 查詢；未登入/逾時 → 401 JSON（UNAUTHORIZED）
  * user_id / login_name / 姓名 / roles / lab_units 一律由 OE 伺服器端決定（/session 回應），不信任瀏覽器送來的 X-OE-Agent-*
  * 非 GET 請求須帶與 session 相同的 X-CSRF-Token
  * API 離線 → 503 JSON（AGENT_UNAVAILABLE）；SSE 串流直通
  * M3：設定 ACL_GATEWAY_HMAC_KEY 時，必須帶 nginx 由 access-gateway auth_request 複製來的 X-ACL-Uid/User/Ts/Nonce/Sig（HMAC 簽章，
    nonce 去重），且身分須與 OE /session 回傳的 userId／loginName 完全相同；否則 401 GATEWAY_IDENTITY_*（客戶端自己送的 X-ACL-* 會被 nginx 覆寫／清除）。
    bridge → DE api 仍以 BRIDGE_SHARED_SECRET HMAC 簽章（含每請求 nonce，DE 端去重）。
bridge secret 只從環境變數讀，不輸出。
"""
import base64, hashlib, hmac, http.cookiejar, json, os, re, threading, time, uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import httpx

SECRET = os.environ["BRIDGE_SHARED_SECRET"].encode()
GW_KEY = os.environ.get("ACL_GATEWAY_HMAC_KEY", "").encode()
GW_REQUIRED = bool(GW_KEY) and os.environ.get("ACL_REQUIRE_GATEWAY", "true").lower() != "false"
GW_SKEW = int(os.environ.get("ACL_GATEWAY_SKEW_SECONDS", "60"))
_gw_seen, _gw_lock = {}, threading.Lock()
SESSION_URL = os.environ.get("OE_SESSION_URL", "https://oe.openelis.org:8443/api/OpenELIS-Global/session")
API = os.environ.get("DE_API_URL", "http://digital-employee-api:8000").rstrip("/")
PREFIXES = ("/api/OpenELIS-Global/rest/digital-employee", "/rest/digital-employee")


class NoCookies(http.cookiejar.CookiePolicy):
    """Defensive: the shared `oe` client must never keep a cookie jar (cookies are sent explicitly per request; a jar would leak one user's JSESSIONID into another user's call)."""
    netscape, rfc2965, hide_cookie2 = True, False, False
    def set_ok(self, cookie, request): return False
    def return_ok(self, cookie, request): return False
    def domain_return_ok(self, domain, request): return False
    def path_return_ok(self, path, request): return False


# F2-22 / P-08: intermittent 503 "upstream send failed: ReadError".  Most likely cause = keep-alive race: httpx keeps an idle upstream connection for 5 s (its default keepalive_expiry) and uvicorn
# closes idle connections after --timeout-keep-alive 5 s (its default); a request sent at the instant the server closes fails with ReadError / RemoteProtocolError.  The root cause was NOT reproduced
# against the box (44 retries); this is the standard remedy: expire pooled connections BEFORE the server does (< 5 s) and retry once, for idempotent methods only.
API_KEEPALIVE_EXPIRY = float(os.environ.get("API_KEEPALIVE_EXPIRY", "2.0"))
_IDEMPOTENT = ("GET", "HEAD", "OPTIONS")


def send_upstream(client, method, url, headers, content):
    """client.send(stream=True) with ONE retry on a stale pooled connection (ReadError / RemoteProtocolError).  Non-idempotent methods (chat POST) are never replayed: a request that may have been
    processed must not be sent twice - for those the shorter keepalive_expiry is the protection."""
    try:
        return client.send(client.build_request(method, url, headers=headers, content=content), stream=True)
    except (httpx.ReadError, httpx.RemoteProtocolError):
        if method.upper() not in _IDEMPOTENT:
            raise
        return client.send(client.build_request(method, url, headers=headers, content=content), stream=True)


oe = httpx.Client(verify=False, timeout=15.0)
oe.cookies.jar.set_policy(NoCookies())
# 一般請求共用連線池；pool timeout 要短：池子滿了就快速回 503，不要讓 chat 卡到 tunnel 先回 504。
api = httpx.Client(timeout=httpx.Timeout(120.0, connect=5.0, pool=5.0),
                   limits=httpx.Limits(max_connections=200, max_keepalive_connections=20, keepalive_expiry=API_KEEPALIVE_EXPIRY))
api.cookies.jar.set_policy(NoCookies())
# SSE（/notifications/stream）不走共用池：每條串流自己開 client，並有三道上限，避免長連線耗盡連線池
# （2026-12-08 事故：經 tunnelmole 的 SSE 永遠不會被關閉，累積 100 條把 httpx 預設池占滿 → 所有請求 503/504、Widget 顯示離線）
#  - SSE_MAX_STREAMS：同時最多幾條串流，超過直接 503（前端會改用 30 秒輪詢）
#  - SSE_READ_TIMEOUT：上游超過這麼久沒有任何資料（API 每 20 秒送 heartbeat）就斷
#  - SSE_MAX_SECONDS：每條串流最長存活時間，到期主動結束（瀏覽器會自己重連）
SSE_MAX_STREAMS = int(os.environ.get("SSE_MAX_STREAMS", "20"))
SSE_READ_TIMEOUT = float(os.environ.get("SSE_READ_TIMEOUT", "60"))
SSE_MAX_SECONDS = float(os.environ.get("SSE_MAX_SECONDS", "300"))
_sse_slots = threading.BoundedSemaphore(SSE_MAX_STREAMS)
_cache, _lock = {}, threading.Lock()
# AI guardrails: a suspended account is refused here too (defence in depth; the DE api and the access gateway enforce it as well).  Empty URL/token = off.
GUARD_URL = os.environ.get("GUARD_STATUS_URL", os.environ.get("DE_API_URL", "http://digital-employee-api:8000").rstrip("/") + "/internal/guard/status")
GUARD_TOKEN = os.environ.get("GUARD_STATUS_TOKEN", "")
GUARD_TTL = min(10, int(os.environ.get("GUARD_CACHE_SECONDS", "5")))
_guard_cache = {}


# P-12: OE /session answers are cached ONLY when positive and for at most 2 s (was 10 s, positive AND negative).  A logout / revoke / suspension is therefore honoured here
# within <= 2 s; a failed validation drops the cache entry at once.  Trade-off: up to one /session call per cookie per 2 s to OE (the widget polls every 30 s, a chat turn
# is several seconds), instead of one per 10 s.  Hard cap: SESSION_CACHE_SECONDS cannot be raised above 2.
SESSION_TTL = max(0.0, min(2.0, float(os.environ.get("SESSION_CACHE_SECONDS", "2"))))


def drop_session(cookie):
    """Forget a cached session (called on failed validation; usable by any logout hook)."""
    with _lock:
        _cache.pop(cookie, None)


def get_session(cookie, now=None):
    if not cookie:
        return None
    now = time.time() if now is None else now
    with _lock:
        hit = _cache.get(cookie)
        if hit and 0 <= now - hit[0] < SESSION_TTL and hit[1] is not None:
            return hit[1]
    try:
        r = oe.get(SESSION_URL, headers={"Cookie": cookie, "Accept": "application/json"})
        s = r.json() if r.status_code == 200 else None
    except Exception:
        s = None
    if s is not None and not s.get("authenticated"):
        s = None
    if s is None:                                       # negative / failed validation is never cached and clears any older positive entry
        drop_session(cookie)
        return None
    with _lock:
        _cache[cookie] = (now, s)
        if len(_cache) > 500:
            _cache.clear()
    return s


def guard_status(login, now=None):
    """Suspension status from the DE api (cached <=10 s).  Lookup failure -> None (fail-open: the DE api itself still refuses a suspended account)."""
    if not (GUARD_TOKEN and login):
        return None
    now = time.time() if now is None else now
    with _lock:
        hit = _guard_cache.get(login)
        if hit and now - hit[0] < GUARD_TTL:
            return hit[1]
    try:
        r = api.get(GUARD_URL, params={"login": login}, headers={"X-Guard-Token": GUARD_TOKEN}, timeout=3.0)
        st = r.json() if r.status_code == 200 else None
    except Exception:
        st = None
    with _lock:
        _guard_cache[login] = (now, st)
        if len(_guard_cache) > 2000:
            _guard_cache.clear()
    return st


_LOCALE_RE = re.compile(r"^[a-z]{2,3}(?:[-_][a-z0-9]{2,8}){0,2}$")


def request_locale(header_value, body, content_type=""):
    """P-09: the locale of the JSON request body (chat sends `locale`) wins over X-OE-Locale / Accept-Language.

    Returns the user's OpenELIS locale as a validated lowercase-language code ('en', 'fr', 'fr-MG', 'zh-TW', 'zh-CN', ...).
    Traditional-Chinese variants (zh-TW / zh-HK / zh-MO / zh-Hant) are 'zh-TW'; a bare 'zh' (OpenELIS "zh" is Simplified)
    and zh-CN / zh-SG / zh-Hans are 'zh-CN'.  A malformed value (anything that is not a language
    code) becomes 'en', so the string that is signed into the identity can never carry free text.  The DE API reduces it
    to the coarse zh-TW/en switch for canned texts and uses the full code only to pick the LLM reply language."""
    loc = None
    if body and "json" in (content_type or "").lower():
        try:
            j = json.loads(body)
            loc = j.get("locale") if isinstance(j, dict) else None
        except (ValueError, UnicodeDecodeError, RecursionError):      # T33-BR5-3-07: a 20000-level nested body raised RecursionError (not a ValueError) -> 502
            loc = None
    loc = str(loc or header_value or "en").strip().lower().split(",")[0].split(";")[0].strip()
    if not _LOCALE_RE.match(loc):
        return "en"
    parts = loc.replace("_", "-").split("-")
    if parts[0] == "zh":
        return "zh-TW" if any(p in ("tw", "hk", "mo", "hant") for p in parts[1:]) else "zh-CN"
    return "-".join([parts[0]] + [p.upper() if len(p) == 2 else p for p in parts[1:]])


_B64URL_STRICT = re.compile(r"[A-Za-z0-9_-]+={0,2}")


def _unmask(tok):
    """Spring Security 6 的 XorCsrfTokenRequestAttributeHandler 每次回傳的 CSRF 字串都重新遮罩 → 解遮罩後比對原始 token。
    T33-B4-07: base64.urlsafe_b64decode silently drops characters outside the alphabet (whitespace, '+', '/', '.'), so a masked token with junk inserted still unmasked to the real one.  Only a strict base64url string is decoded."""
    if not _B64URL_STRICT.fullmatch(tok or ""):
        return (tok or "").encode()
    try:
        raw = base64.urlsafe_b64decode(tok + "=" * (-len(tok) % 4))
        n = len(raw) // 2
        if n and len(raw) == 2 * n:
            return bytes(a ^ b for a, b in zip(raw[:n], raw[n:]))
    except Exception:
        pass
    return tok.encode()


def gateway_identity_ok(headers, sess, now=None):
    """Return (ok, code).  headers: case-insensitive mapping (BaseHTTPRequestHandler.headers)."""
    uid, login, ts, nonce, sig = (headers.get(k, "") or "" for k in ("X-ACL-Uid", "X-ACL-User", "X-ACL-Ts", "X-ACL-Nonce", "X-ACL-Sig"))
    if not (uid and login and ts and nonce and sig):
        return False, "GATEWAY_IDENTITY_MISSING"
    now = time.time() if now is None else now
    if not (uid.isascii() and uid.isdigit() and ts.isascii() and ts.isdigit() and re.fullmatch(r"[0-9A-Fa-f]{8,64}", nonce)):
        return False, "GATEWAY_IDENTITY_INVALID"     # RT-WB-09: fixed-format fields => the '.'-joined signature input is unambiguous
    try:
        if abs(now - int(ts)) > GW_SKEW:
            return False, "GATEWAY_IDENTITY_EXPIRED"
    except ValueError:
        return False, "GATEWAY_IDENTITY_INVALID"
    want = hmac.new(GW_KEY, f"{ts}.{nonce}.{uid}.{login}".encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig.strip().lower(), want):
        return False, "GATEWAY_IDENTITY_INVALID"
    if str(sess.get("userId") or "") != uid or (sess.get("loginName") or "") != login:
        return False, "GATEWAY_IDENTITY_MISMATCH"
    with _gw_lock:
        for k in [k for k, v in _gw_seen.items() if v < now]:
            _gw_seen.pop(k, None)
        if nonce in _gw_seen:
            return False, "GATEWAY_IDENTITY_REPLAY"
        if len(_gw_seen) > 100000:
            return False, "GATEWAY_IDENTITY_BUSY"
        _gw_seen[nonce] = now + 2 * GW_SKEW
    return True, ""


def csrf_ok(expected, got):
    """非 GET 請求的 CSRF 檢查；fail-closed：session 沒有 CSRF token（欄位名稱對不上或 session 異常）一律拒絕。"""
    if not expected or not got:
        return False
    a = hmac.compare_digest(got.encode(), expected.encode())
    b = hmac.compare_digest(_unmask(got), _unmask(expected))      # RT-WB-08: always evaluate both (no short-circuit timing difference)
    return a or b


def sign(sess, locale):
    roles = sorted({str(r).strip() for r in (sess.get("roles") or []) if str(r).strip()})
    labs = sess.get("userLabRolesMap") or {}
    lab_units = sorted(labs.keys()) if isinstance(labs, dict) else []
    payload = {"user_id": str(sess.get("userId") or ""), "login_name": sess.get("loginName") or "",
               "first_name": sess.get("firstName") or "", "last_name": sess.get("lastName") or "",
               "roles": roles, "lab_units": lab_units, "locale": locale, "nonce": str(uuid.uuid4())}
    b64 = base64.b64encode(json.dumps(payload, ensure_ascii=False).encode()).decode()
    ts = str(int(time.time()))
    sig = hmac.new(SECRET, f"{ts}.{b64}".encode(), hashlib.sha256).hexdigest()
    return {"X-OE-Agent-Context": b64, "X-OE-Agent-Timestamp": ts, "X-OE-Agent-Signature": f"sha256={sig}"}


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 130  # 瀏覽器端 socket 讀寫逾時（避免半死連線讓 handler 執行緒永遠卡住）

    def log_message(self, fmt, *args):
        print("%s %s" % (self.command, self.path.split("?")[0]), flush=True)

    def _err(self, status, code, msg, zh, rid):
        body = json.dumps({"error": {"code": code, "message": msg, "localized_message": zh, "request_id": rid}},
                          ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _handle(self):
        rid = "req_" + uuid.uuid4().hex[:16]
        path, _, query = self.path.partition("?")
        sub = None
        for p in PREFIXES:
            if path == p or path.startswith(p + "/"):
                sub = path[len(p):] or "/health"
        if sub is None or any(seg in ("..", ".") for seg in sub.split("/")) or "%" in sub or "\\" in sub:
            return self._err(404, "NOT_FOUND", "Not found", "找不到", rid)  # 不允許 ../、百分比編碼、反斜線跳出 /internal/v1
        try:
            n = max(0, int(self.headers.get("Content-Length") or 0))
        except ValueError:
            return self._err(400, "VALIDATION_ERROR", "Invalid Content-Length.", "請求格式錯誤。", rid)
        body = self.rfile.read(n) if n else b""
        sess = get_session(self.headers.get("Cookie", ""))
        if not sess:
            return self._err(401, "UNAUTHORIZED", "Authentication is required to access Digital MT endpoints.",
                             "需要登入 OpenELIS 才能使用數位醫檢師服務。", rid)
        if GW_REQUIRED:
            ok, code = gateway_identity_ok(self.headers, sess)
            if not ok:
                return self._err(401, code, "Gateway identity verification failed.", "閘道身分驗證失敗。", rid)
        gst = guard_status(sess.get("loginName") or "")
        if gst and gst.get("suspended"):
            zh_user = request_locale(self.headers.get("X-OE-Locale") or self.headers.get("Accept-Language"), body, self.headers.get("Content-Type", "")).startswith("zh")
            msg_zh = gst.get("message_zh") or "帳號因濫用提示詞停權中。"
            msg_en = gst.get("message_en") or "Account suspended for prompt abuse."
            body = json.dumps({"error": {"code": "GUARD_SUSPENDED", "message": msg_zh if zh_user else msg_en,    # message follows the user's language (P-09)
                                         "localized_message": msg_zh, "request_id": rid,
                                         "details": {"suspended_until": gst.get("suspended_until"), "strike_count": gst.get("strike_count"),
                                                     "remaining_seconds": gst.get("remaining_seconds")}}}, ensure_ascii=False).encode()
            self.send_response(403)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.command not in ("GET", "HEAD"):
            csrf = sess.get("csrf") or sess.get("CSRF") or ""
            if not csrf_ok(csrf, self.headers.get("X-CSRF-Token", "")):
                return self._err(403, "CSRF_INVALID", "CSRF token missing or invalid.", "CSRF 驗證失敗，請重新整理頁面。", rid)
        if body and "json" in (self.headers.get("Content-Type", "") or "").lower():
            try:                                            # P-08: a malformed JSON body is the CLIENT's error -> 400 here, never forwarded (and never reported as "service unavailable")
                json.loads(body)
            except (ValueError, UnicodeDecodeError, RecursionError):      # T33-BR5-3-07
                return self._err(400, "VALIDATION_ERROR", "Request body is not valid JSON.", "請求內容不是有效的 JSON。", rid)
        locale = request_locale(self.headers.get("X-OE-Locale") or self.headers.get("Accept-Language"), body, self.headers.get("Content-Type", ""))
        headers = {"X-Request-Id": rid, **sign(sess, locale)}
        for k in ("Content-Type", "Accept"):
            if self.headers.get(k):
                headers[k] = self.headers[k]
        if self.headers.get("X-Real-IP"):
            headers["X-Forwarded-For"] = self.headers["X-Real-IP"]
        url = f"{API}/internal/v1{sub}" + (f"?{query}" if query else "")
        sse = "/notifications/stream" in sub
        stream_client = None
        if sse:
            if not _sse_slots.acquire(blocking=False):
                return self._err(503, "SSE_LIMIT", "Too many notification streams; the widget falls back to polling.",
                                 "通知串流連線數已達上限，Widget 會改用輪詢。", rid)
            stream_client = httpx.Client(timeout=httpx.Timeout(SSE_READ_TIMEOUT, connect=5.0, pool=5.0))
        try:
            client = stream_client or api
            r = send_upstream(client, self.command, url, headers, body or None)
        except Exception as exc:
            print("upstream send failed: %s" % type(exc).__name__, flush=True)        # class only (no body / header content): makes a 503 diagnosable
            if stream_client is not None:
                stream_client.close()
                _sse_slots.release()
            return self._err(503, "AGENT_UNAVAILABLE",
                             "Digital MT service is currently unavailable. OpenELIS core workflows remain unaffected.",
                             "數位醫檢師服務目前無法連線，OpenELIS 主系統功能不受影響，請稍後重試。", rid)
        try:
            ct = r.headers.get("content-type", "")
            streaming = sse or "text/event-stream" in ct
            if not streaming:
                try:
                    data = r.read()  # 先讀完上游；失敗時還沒送 header，可以回 503
                except httpx.HTTPError as exc:
                    print("upstream read failed: %s" % type(exc).__name__, flush=True)
                    return self._err(503, "AGENT_UNAVAILABLE",
                                     "Digital MT service is currently unavailable. OpenELIS core workflows remain unaffected.",
                                     "數位醫檢師服務目前無法連線，OpenELIS 主系統功能不受影響，請稍後重試。", rid)
            self.send_response(r.status_code)
            for k in ("content-type", "content-disposition", "x-request-id", "retry-after", "cache-control"):      # OWC1-15 Retry-After and OWC1-14 Cache-Control must reach the browser
                if k in r.headers:
                    self.send_header(k, r.headers[k])
            if streaming:
                self.send_header("Cache-Control", "no-cache")
                self.send_header("X-Accel-Buffering", "no")
                self.send_header("Connection", "close")
                self.end_headers()
                self.connection.settimeout(30)  # 對瀏覽器端寫入逾時：對端半死時不會永遠卡在 write，名額會被釋放
                deadline = time.monotonic() + SSE_MAX_SECONDS
                for chunk in r.iter_raw():
                    self.wfile.write(chunk)
                    self.wfile.flush()
                    if time.monotonic() > deadline:
                        break
                self.close_connection = True
            else:
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(data)
        except (OSError, httpx.HTTPError):
            # 瀏覽器斷線 / 寫入逾時（OSError 含 BrokenPipe、ConnectionReset、socket.timeout）、
            # SSE 上游逾時（無 heartbeat）都視為串流結束
            self.close_connection = True
        finally:
            r.close()
            if stream_client is not None:
                stream_client.close()
                _sse_slots.release()

    do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = _handle

    def do_OPTIONS(self):
        """OWC1-17 / T33-BR5-4-09: a preflight-style OPTIONS is answered here (204 + Allow, no CORS grant, no session needed, nothing forwarded) instead of http.server's 501."""
        self.send_response(204)
        self.send_header("Allow", "GET, POST, PUT, PATCH, DELETE, HEAD, OPTIONS")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", "0")
        self.end_headers()


if __name__ == "__main__":
    pass
    import warnings
    warnings.filterwarnings("ignore")
    print("de-bridge listening on :8099 ->", API, flush=True)
    ThreadingHTTPServer(("0.0.0.0", 8099), H).serve_forever()
