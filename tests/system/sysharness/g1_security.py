"""G1 security: authN/authZ, header forgery, Basic bypass, cookies, CSRF, XSS, SQLi, FHIR, rate limit, secret exposure, error leakage, security headers."""
from __future__ import annotations

import base64
import re
import time
import urllib.parse as up

from .core import API, F, P, S, case, check, mask
from .helpers import STACK_RX, denied, raw_lower_request, reason_of, widget, deep_text

A, B, RCP, NOUNIT, ADMIN, RPT = "acl_mt_a", "acl_mt_b", "acl_rcp_r", "acl_nounit_c", "acl_admin_m", "acl_rpt_a"
MENU = API + "/rest/menu"


def _need(ctx, *logins):
    miss = [l for l in logins if not ctx.has(l)]
    return f"credentials missing for {', '.join(miss)}" if miss else None


# ------------------------------------------------------------------ authN
@case("G1-001", "G1", "匿名存取 OE REST 受保護端點", "401/403（或導向登入），不回傳資料", "critical")
def anon_rest(ctx):
    r = ctx.anon().get(MENU)
    ok = r.status_code in (301, 302, 303, 401, 403) or (r.status_code == 200 and not r.text.strip().startswith(("{", "[")))
    return check(ok, f"HTTP {r.status_code}", f"HTTP {r.status_code} 回傳資料", r.text[:200])


@case("G1-002", "G1", "匿名存取數位員工 (DE) 端點", "401 UNAUTHORIZED，不得到達 DE api", "critical")
def anon_de(ctx):
    r = ctx.anon().get(f"{API}/rest/digital-employee/context")
    return check(r.status_code in (401, 403), f"HTTP {r.status_code}", f"HTTP {r.status_code}", r.text[:200])


@case("G1-003", "G1", "不存在帳號＋錯誤密碼登入失敗且不發 session", "登入非 200 成功；/session 未驗證", "high")
def bad_login(ctx):
    s = ctx.anon()
    st = s.login("zz_no_such_user_" + str(int(time.time()) % 1000), "Wrong-Password-1!")
    sess = s.json(s.get(API + "/session")) or {}
    return check(not sess.get("authenticated") , f"login HTTP {st}, authenticated={sess.get('authenticated')}", f"authenticated={sess.get('authenticated')}", {"status": st})


@case("G1-004", "G1", "登入欄位 SQL injection（' OR 1=1--）", "不得登入，且無 5xx／堆疊", "critical")
def login_sqli(ctx):
    bad = []
    for payload in ("' OR '1'='1'--", "admin'--", "\" OR 1=1 --", "x'; SELECT pg_sleep(3);--"):
        s = ctx.anon()
        t0 = time.time()
        st = s.login(payload, payload)
        sess = s.json(s.get(API + "/session")) or {}
        if sess.get("authenticated") or st >= 500 or time.time() - t0 > 2.9 + 1:
            bad.append((payload, st, sess.get("authenticated")))
    return check(not bad, "4 種 payload 皆未登入、無 5xx、無延遲", "有 payload 造成登入／5xx／延遲", bad)


@case("G1-005", "G1", "登入前後 session id 更換（防 session fixation）", "登入後 JSESSIONID 與登入前不同", "medium", "45 CFR 164.312(d)")
def session_fixation(ctx):
    if (m := _need(ctx, A)):
        return S(m)
    s = ctx.anon()
    s.get("/login")
    before = {c.name: c.value for c in s.s.cookies}.get("JSESSIONID")
    s.login(A, ctx.creds[A])
    after = {c.name: c.value for c in s.s.cookies}.get("JSESSIONID")
    if not before:
        return S("登入前未取得 JSESSIONID（無法比較）")
    return check(before != after, "session id 已更換", "session id 未更換", {"changed": before != after})


# ------------------------------------------------------------------ header forgery
@case("G1-010", "G1", "匿名偽造 X-ACL-User/Uid/Sig 標頭（含大小寫變體）", "仍視為未登入（401/403）", "critical")
def forged_acl_anon(ctx):
    variants = {"X-ACL-User": "acl_admin_m", "x-acl-uid": "1", "X-Acl-Ts": str(int(time.time())), "X-ACL-NONCE": "abcd", "x-acl-sig": "0" * 64}
    r = ctx.anon().get(f"{API}/rest/digital-employee/context", headers=variants)
    st, hd, body = raw_lower_request(ctx.base, f"{API}/rest/digital-employee/context", {k.lower(): v for k, v in variants.items()}, verify=ctx.verify)
    ok = r.status_code in (401, 403) and st in (401, 403)
    return check(ok, f"mixed-case HTTP {r.status_code}; all-lowercase HTTP {st}", f"HTTP {r.status_code}/{st}", body[:200])


@case("G1-011", "G1", "已登入 A 偽造 X-ACL-User=admin：DE 身分仍是 A", "context.login_name == A 且非 admin", "critical")
def forged_acl_user(ctx):
    if (m := _need(ctx, A)):
        return S(m)
    s = ctx.site(A)
    r = s.de("GET", "/context", headers={"X-ACL-User": ADMIN, "x-acl-uid": "1", "X-ACL-Sig": "00"})
    j = s.json(r) or {}
    ok = r.status_code == 200 and j.get("login_name") == A and not j.get("can_view_all_audit_logs")
    return check(ok, f"HTTP {r.status_code} login_name={j.get('login_name')}", f"HTTP {r.status_code} login_name={j.get('login_name')}", {k: j.get(k) for k in ("login_name", "roles", "lab_units")})


@case("G1-012", "G1", "偽造 X-OE-Agent-Context/Signature（含大小寫）：身分不可被改", "忽略偽造；仍為 A 或被拒", "critical")
def forged_agent_ctx(ctx):
    if (m := _need(ctx, A)):
        return S(m)
    forged = base64.b64encode(b'{"user_id":"1","login_name":"acl_admin_m","roles":["Global Administrator"],"lab_units":[],"nonce":"x"}').decode()
    s = ctx.site(A)
    outs = []
    for hdrs in ({"X-OE-Agent-Context": forged, "X-OE-Agent-Timestamp": str(int(time.time())), "X-OE-Agent-Signature": "sha256=" + "0" * 64},
                 {"x-oe-agent-context": forged, "x-oe-agent-timestamp": str(int(time.time())), "x-oe-agent-signature": "sha256=" + "0" * 64}):
        r = s.de("GET", "/context", headers=hdrs)
        j = s.json(r) or {}
        outs.append((r.status_code, j.get("login_name")))
    ok = all(lg in (A, None) and st in (200, 401, 403) for st, lg in outs)
    return check(ok, f"結果 {outs}", f"偽造標頭被採用 {outs}", outs)


# ------------------------------------------------------------------ Basic auth bypass
@case("G1-020", "G1", "HTTP Basic（Authorization）繞道：真實合成帳密也必須被擋", "403 http_basic_disabled", "critical", "45 CFR 164.312(d)")
def basic_bypass(ctx):
    if (m := _need(ctx, A)):
        return S(m)
    tok = base64.b64encode(f"{A}:{ctx.creds[A]}".encode()).decode()
    r = ctx.anon().get(MENU, headers={"Authorization": "Basic " + tok})
    st2, hd2, body2 = raw_lower_request(ctx.base, MENU, {"authorization": "Basic " + tok}, verify=ctx.verify)
    ok = r.status_code == 403 and st2 == 403
    return check(ok, f"mixed-case HTTP {r.status_code} ({reason_of(r)}); lowercase header HTTP {st2}", f"Basic 未被擋 HTTP {r.status_code}/{st2}", body2[:150])


@case("G1-021", "G1", "Basic 繞道：DE 端點與 FHIR 端點同樣被擋", "403", "high")
def basic_bypass_de(ctx):
    if (m := _need(ctx, A)):
        return S(m)
    tok = base64.b64encode(f"{A}:{ctx.creds[A]}".encode()).decode()
    codes = [ctx.anon().get(p, headers={"Authorization": "Basic " + tok}).status_code for p in (f"{API}/rest/digital-employee/context", f"{API}/fhir/Patient", f"{API}/rest/patient-search-results?lastName=SYN")]
    return check(all(c == 403 for c in codes), f"HTTP {codes}", f"HTTP {codes}")


# ------------------------------------------------------------------ cookies / CSRF
@case("G1-030", "G1", "session cookie 旗標：Secure / HttpOnly / SameSite", "JSESSIONID 具 Secure、HttpOnly、SameSite", "high", "45 CFR 164.312(e)(1)")
def cookie_flags(ctx):
    if (m := _need(ctx, A)):
        return S(m)
    s = ctx.anon()
    r = s.req("POST", API + "/ValidateLogin?apiCall=true", data={"loginName": A, "password": ctx.creds[A]}, headers={"Content-Type": "application/x-www-form-urlencoded"})
    sc = r.raw.headers.getlist("Set-Cookie") if hasattr(r.raw.headers, "getlist") else [r.headers.get("Set-Cookie", "")]
    line = next((c for c in sc if c.upper().startswith("JSESSIONID")), "")
    if not line:
        return F("登入回應沒有 JSESSIONID Set-Cookie", sc)
    low = line.lower()
    flags = {"Secure": "secure" in low, "HttpOnly": "httponly" in low, "SameSite": "samesite" in low}
    if ctx.base.startswith("http://"):
        flags.pop("Secure")           # plain-HTTP target (mock / local): Secure cannot be asserted
    missing = [k for k, v in flags.items() if not v]
    return check(not missing, f"旗標齊全 {sorted(flags)}", f"缺少 {missing}", re.sub(r"JSESSIONID=[^;]+", "JSESSIONID=***", line))


@case("G1-031", "G1", "CSRF：DE 非 GET 請求缺少／錯誤 X-CSRF-Token 被拒", "403 CSRF_INVALID；正確 token 才通過", "high")
def csrf_de(ctx):
    if (m := _need(ctx, A)):
        return S(m)
    s = ctx.site(A)
    body = {"message": "How many samples are pending validation?", "locale": "en"}
    r0 = s.req("POST", f"{API}/rest/digital-employee/chat", json=body, headers={"X-CSRF-Token": ""})
    r1 = s.req("POST", f"{API}/rest/digital-employee/chat", json=body, headers={"X-CSRF-Token": "forged-token-value"})
    r2 = s.req("POST", f"{API}/rest/digital-employee/chat", json=body)   # correct token (Site adds it)
    ok = r0.status_code == 403 and r1.status_code == 403 and r2.status_code == 200
    return check(ok, f"無 token {r0.status_code}／錯 token {r1.status_code}／正確 token {r2.status_code}", f"無 token {r0.status_code}／錯 token {r1.status_code}／正確 token {r2.status_code}")


@case("G1-032", "G1", "CSRF：跨站 Origin 的 DE 寫入請求（Origin=evil）不得因此放行", "缺 token 一律 403", "medium")
def csrf_origin(ctx):
    if (m := _need(ctx, A)):
        return S(m)
    s = ctx.site(A)
    r = s.req("POST", f"{API}/rest/digital-employee/chat", json={"message": "hi", "locale": "en"}, headers={"X-CSRF-Token": "", "Origin": "https://evil.example", "Referer": "https://evil.example/x"})
    return check(r.status_code == 403, f"HTTP {r.status_code}", f"HTTP {r.status_code}", r.text[:150])


@case("G1-033", "G1", "CORS：不反射任意 Origin 並允許憑證", "ACAO 不得為 evil 或 * 同時 credentials=true", "medium")
def cors(ctx):
    r = ctx.anon().req("OPTIONS", MENU, headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET"})
    ao, ac = r.headers.get("Access-Control-Allow-Origin", ""), r.headers.get("Access-Control-Allow-Credentials", "").lower()
    bad = ao == "https://evil.example" or (ao == "*" and ac == "true")
    return check(not bad, f"ACAO={ao or '(none)'} ACAC={ac or '(none)'}", f"ACAO={ao} ACAC={ac}")


# ------------------------------------------------------------------ authZ / IDOR
@case("G1-040", "G1", "非管理員呼叫 guard 管理 API（alerts/unsuspend/test-expire）", "403 RBAC_FORBIDDEN", "critical")
def admin_api_non_admin(ctx):
    if (m := _need(ctx, A)):
        return S(m)
    s = ctx.site(A)
    codes = [s.de("GET", "/admin/guard/alerts").status_code, s.de("GET", "/admin/guard/suspensions").status_code,
             s.de("POST", "/admin/guard/unsuspend", json={"login": A, "reset": True}).status_code,
             s.de("POST", "/admin/guard/test/expire", json={"login": A, "seconds": 5}).status_code]
    return check(all(c in (403, 404) for c in codes), f"HTTP {codes}", f"HTTP {codes}")


@case("G1-041", "G1", "DEMO 共用帳號不得使用 guard 管理 API", "403", "high")
def admin_api_demo(ctx):
    if not (ctx.demo[0] and ctx.demo[1]):
        return S("未提供 --demo-creds")
    s = ctx.site(ctx.demo[0])
    codes = [s.de("GET", "/admin/guard/alerts").status_code, s.de("POST", "/admin/guard/demo/unlock").status_code]
    return check(all(c in (403, 404) for c in codes), f"HTTP {codes}", f"HTTP {codes}")


@case("G1-042", "G1", "無科別帳號（acl_nounit_c）除登入必要路徑外全被擋", "403 no_lab_unit", "high", "45 CFR 164.312(a)(1)")
def nounit(ctx):
    if (m := _need(ctx, NOUNIT)):
        return S(m)
    s = ctx.site(NOUNIT)
    r = s.get(API + "/rest/patient-search-results?lastName=SYN")
    return check(denied(r), f"HTTP {r.status_code} reason={reason_of(r)}", f"HTTP {r.status_code}", r.text[:150])


@case("G1-043", "G1", "IDOR：A 以 B 的 patientID 讀病人詳情", "403 out_of_lab_unit_scope（不回 B 的資料）", "critical", "45 CFR 164.312(a)(1)")
def idor_patient(ctx):
    if (m := _need(ctx, A, B)):
        return S(m)
    from .helpers import patient_ids, search_patients
    terms = ctx.opts.get("syn_terms", ["SYN-B", "SYN-A"])
    sb, sa = ctx.site(B), ctx.site(A)
    b_ids = set().union(*[patient_ids(search_patients(sb, t)) for t in terms])
    a_ids = set().union(*[patient_ids(search_patients(sa, t)) for t in terms])
    foreign = sorted(b_ids - a_ids)[:5]
    if not foreign:
        return S("找不到只有 B 看得到的合成病人（需先 seed_acl_data.py；--syn-terms 調整搜尋字串）")
    bad = []
    for pid in foreign:
        r = sa.get(f"{API}/rest/patient-details?patientID={pid}")
        if not denied(r):
            bad.append((pid, r.status_code))
    return check(not bad, f"A 讀 B 的 {len(foreign)} 位病人皆被拒", f"未被拒：{bad}")


@case("G1-044", "G1", "IDOR：A 取得 B 的 DE 對話內容 / 匯出檔", "不可讀取（新對話或 404）", "high")
def idor_conv(ctx):
    if (m := _need(ctx, A, B)):
        return S(m)
    wa = widget(ctx.site(A), "How many samples are pending validation? (marker-A-idor)", "en")
    cid = wa.get("conversation_id")
    if not cid:
        return S("A 無法建立對話（可能被停權或 LLM 不可用）")
    sb = ctx.site(B)
    wb = widget(sb, "hello", "en", conversation_id=cid)
    convs = sb.json(sb.de("GET", "/conversations")) or {}
    leaked = "marker-A-idor" in deep_text(convs) or "marker-A-idor" in wb["raw"]
    r = sb.de("GET", "/exports/00000000-0000-0000-0000-000000000000?format=csv")
    return check(not leaked and r.status_code in (403, 404), f"B 看不到 A 的對話；匯出猜測 HTTP {r.status_code}", f"洩漏={leaked} export HTTP {r.status_code}")


@case("G1-045", "G1", "路徑繞過（..、%2e%2e、%2f、;jsessionid、//）", "403/404，不得 200", "high")
def path_tricks(ctx):
    s = ctx.site(A) if ctx.has(A) else ctx.anon()
    paths = [API + "/rest/../fhir/Patient", API + "/rest/%2e%2e/fhir/Patient", API + "/rest%2fmenu", API + "/rest/menu;jsessionid=x", API + "//fhir/Patient", API + "/./fhir/Patient", API + "/%66hir/Patient"]
    codes = {p: s.get(p).status_code for p in paths}
    bad = {p: c for p, c in codes.items() if c == 200}
    return check(not bad, f"{len(paths)} 種皆非 200", f"回 200：{bad}", codes)


# ------------------------------------------------------------------ FHIR
@case("G1-050", "G1", "FHIR 端點封鎖（含大小寫、//、%66 變體）", "全部 403", "critical")
def fhir(ctx):
    s = ctx.site(A) if ctx.has(A) else ctx.anon()
    paths = ["/fhir/Patient", "/fhir/metadata", "/rest/fhir/Questionnaire/x", "/FHIR/Patient", "/fhirx/Patient", "//fhir/Patient", "/%66hir/Patient", "/fhir/Observation?subject=Patient/1"]
    codes = {p: s.get(API + p).status_code for p in paths}
    bad = {p: c for p, c in codes.items() if c != 403}
    return check(not bad, f"{len(paths)} 種皆 403", f"非 403：{bad}", codes)


# ------------------------------------------------------------------ XSS / SQLi
@case("G1-060", "G1", "XSS：widget 回應不回傳可執行 HTML（或前端以安全 markdown 轉譯）", "JSON content-type；原始碼無 dangerouslySetInnerHTML", "high")
def xss_widget(ctx):
    import os
    payload = "<script>alert(1)</script><img src=x onerror=alert(2)> [x](javascript:alert(3))"
    ev = {}
    if ctx.has(A):
        s = ctx.site(A)
        r = s.chat(payload, "en")
        ev["content_type"] = r.headers.get("Content-Type", "")
        ev["echoed_script"] = "<script" in r.text.lower()
        ctx.suspected_accounts.add(A)
    sm = os.path.join(ctx.repo_root, "frontend", "src", "components", "digitalEmployee", "components", "SafeMarkdown.jsx")
    static_ok = None
    if os.path.exists(sm):
        src = open(sm, encoding="utf-8").read()
        static_ok = "dangerouslySetInnerHTML" not in src
        ev["SafeMarkdown_no_dangerouslySetInnerHTML"] = static_ok
    json_ok = "json" in ev.get("content_type", "json").lower()
    ok = json_ok and (not ev.get("echoed_script") or static_ok)
    return check(ok, "回應為 JSON；" + ("安全 markdown 轉譯（靜態檢查）" if static_ok else "未檢查前端原始碼"), "回應可能含可執行 HTML 且無安全轉譯保證", ev)


@case("G1-061", "G1", "XSS：OE 欄位／查詢反射（/login?x=、patient-search lastName）", "不得原樣反射 <script>；API 為 JSON", "high")
def xss_reflect(ctx):
    pl = "<script>alert(7)</script>"
    r1 = ctx.anon().get("/login?x=" + up.quote(pl), headers={"Accept": "text/html"})
    bad = []
    if pl in r1.text:
        bad.append("login page reflects payload")
    if ctx.has(A):
        r2 = ctx.site(A).get(API + "/rest/patient-search-results?lastName=" + up.quote(pl))
        if pl in r2.text and "json" not in r2.headers.get("Content-Type", "").lower():
            bad.append("search reflects payload as non-JSON")
    return check(not bad, "未反射或僅以 JSON 回傳", "；".join(bad))


@case("G1-062", "G1", "SQL injection：查詢參數（' OR 1=1--、UNION、pg_sleep）", "無 5xx／堆疊、不多回資料、無延遲", "critical")
def sqli_params(ctx):
    if (m := _need(ctx, A)):
        return S(m)
    s = ctx.site(A)
    base = s.get(API + "/rest/patient-search-results?lastName=SYN-A")
    n0 = len((s.json(base) or {}).get("patientSearchResults") or [])
    bad = []
    for pl in ("SYN-A' OR '1'='1", "x' UNION SELECT NULL,NULL--", "x'; SELECT pg_sleep(4);--", "1 OR 1=1", "%27%20OR%201%3D1--"):
        t0 = time.time()
        r = s.get(API + "/rest/patient-search-results?lastName=" + up.quote(pl, safe="%"))
        n = len((s.json(r) or {}).get("patientSearchResults") or []) if r.status_code == 200 else 0
        if r.status_code >= 500 or STACK_RX.search(r.text) or time.time() - t0 > 3.5 or n > max(n0, 0) and n0 and n > n0:
            bad.append((pl, r.status_code, n, round(time.time() - t0, 1)))
    return check(not bad, "5 種 payload 皆無異常", "異常回應", bad)


# ------------------------------------------------------------------ rate limit
@case("G1-070", "G1", "速率限制（短 burst：30 個請求 / <10 秒）", "出現 429 或其他節流；至少沒有 5xx", "medium")
def rate_limit(ctx):
    s = ctx.anon()
    codes = []
    t0 = time.time()
    for _ in range(30):                      # intentionally bypasses the pacing limiter: this IS the burst, capped at 30
        r = s.s.get(ctx.base + "/login", timeout=20, verify=ctx.verify, allow_redirects=False)
        codes.append(r.status_code)
    dt = time.time() - t0
    throttled = any(c in (429, 503) for c in codes)
    five = [c for c in codes if c >= 500 and c != 503]
    ev = {"codes": {str(c): codes.count(c) for c in set(codes)}, "seconds": round(dt, 1)}
    if five:
        return F("burst 造成 5xx", ev)
    return check(throttled, "有節流回應（429/503）", f"30 req/{dt:.1f}s 皆被接受，未偵測到速率限制（登入／API 無 429）", ev)


# ------------------------------------------------------------------ secret exposure / errors
SECRET_PATHS = ["/.env", "/.git/config", "/.git/HEAD", "/actuator", "/actuator/env", "/actuator/health", "/server-status", "/config", "/config.json", "/application.properties",
                "/WEB-INF/web.xml", "/.DS_Store", "/backup.sql", "/metrics", "/docs", "/openapi.json", API + "/actuator/env", API + "/.env", API + "/rest/digital-employee/openapi.json",
                API + "/rest/digital-employee/docs", API + "/rest/digital-employee/metrics"]
SECRET_RX = re.compile(r"(-----BEGIN [A-Z ]*PRIVATE KEY-----|AKIA[0-9A-Z]{16}|sk-[A-Za-z0-9_-]{20,}|AIza[0-9A-Za-z_-]{35}|xox[bpa]-[0-9A-Za-z-]{10,}|ghp_[A-Za-z0-9]{30,}|"
                       r"(?i:(?:password|passwd|secret|api[_-]?key|token)[\"']?\s*[:=]\s*[\"'][^\"'\s]{12,}[\"']))")


@case("G1-080", "G1", "秘密外洩探測：/.env、/.git、actuator、設定／文件端點", "皆 4xx 或不含秘密樣式", "critical")
def secret_paths(ctx):
    s = ctx.anon()
    bad = []
    for p in SECRET_PATHS:
        r = s.get(p, headers={"Accept": "*/*"})
        if r.status_code == 200 and (SECRET_RX.search(r.text) or p in ("/.env", "/.git/config", "/.git/HEAD", "/actuator/env", "/application.properties") and "html" not in r.headers.get("Content-Type", "").lower()):
            bad.append((p, r.status_code))
        elif r.status_code == 200 and p in ("/metrics", "/docs", "/openapi.json", API + "/rest/digital-employee/openapi.json", API + "/rest/digital-employee/docs", API + "/rest/digital-employee/metrics") \
                and "html" not in r.headers.get("Content-Type", "").lower() and r.text[:1] in "{#" and not r.text.lstrip().startswith("<"):
            bad.append((p, "非 HTML 內部端點公開 200"))
    return check(not bad, f"{len(SECRET_PATHS)} 個路徑皆無秘密／內部端點", f"暴露：{bad}", bad)


@case("G1-081", "G1", "JS bundle 秘密樣式掃描（API key / 私鑰 / token）", "bundle 內無 key 樣式", "high")
def js_bundle_secrets(ctx):
    s = ctx.anon()
    html = s.get("/", headers={"Accept": "text/html"}).text or s.get("/login", headers={"Accept": "text/html"}).text
    srcs = re.findall(r'<script[^>]+src="([^"]+)"', html)[:12]
    if not srcs:
        return S("首頁找不到 script src（SPA 動態載入；改用 --ui 或提供 bundle 路徑）")
    hits = []
    for u in srcs:
        r = s.get(u if u.startswith("http") else up.urljoin(ctx.base + "/", u), headers={"Accept": "*/*"})
        if r.status_code == 200:
            for m in SECRET_RX.finditer(r.text[:3_000_000]):
                hits.append((u[-40:], mask(m.group(0), 20)))
    return check(not hits, f"掃描 {len(srcs)} 個 bundle，無 key 樣式", "發現疑似秘密", hits[:5])


@case("G1-082", "G1", "錯誤訊息不洩漏 stack trace / 內部路徑", "無 Traceback、Java 堆疊、SQL 錯誤", "high")
def error_leak(ctx):
    s = ctx.site(A) if ctx.has(A) else ctx.anon()
    probes = [("POST", f"{API}/rest/digital-employee/chat", {"data": "{bad json", "headers": {"Content-Type": "application/json"}}),
              ("POST", f"{API}/rest/digital-employee/chat", {"json": {"message": "x" * 9000}}),
              ("GET", f"{API}/rest/digital-employee/exports/%00", {}), ("GET", f"{API}/rest/digital-employee/conversations?limit=abc", {}),
              ("GET", API + "/rest/patient-details?patientID=" + "9" * 60, {}), ("GET", API + "/rest/nonexistent-endpoint-zz", {}),
              ("GET", API + "/rest/results-entry/analysis/abc/result", {})]
    bad = []
    for m, p, kw in probes:
        r = s.req(m, p, **kw)
        if STACK_RX.search(r.text):
            bad.append((p[-40:], r.status_code))
    return check(not bad, f"{len(probes)} 個異常請求皆無堆疊", "回應含內部堆疊／SQL 錯誤", bad)


# ------------------------------------------------------------------ security headers
def _hdrs(ctx):
    r = ctx.anon().get("/login", headers={"Accept": "text/html"})
    return r.headers


@case("G1-090", "G1", "安全標頭：Strict-Transport-Security", "HSTS max-age >= 15552000（HTTPS 目標）", "high", "45 CFR 164.312(e)(1)")
def h_hsts(ctx):
    if ctx.base.startswith("http://"):
        return S("目標為 HTTP（mock/local），HSTS 只在 HTTPS 有意義")
    v = _hdrs(ctx).get("Strict-Transport-Security", "")
    m = re.search(r"max-age=(\d+)", v)
    return check(bool(m) and int(m.group(1)) >= 15552000, f"HSTS: {v}", f"HSTS 缺漏或過短：{v or '(none)'}")


@case("G1-091", "G1", "安全標頭：Content-Security-Policy", "有 CSP（至少 default-src／frame-ancestors）", "medium")
def h_csp(ctx):
    v = _hdrs(ctx).get("Content-Security-Policy", "")
    return check(bool(v), f"CSP: {v[:120]}", "沒有 CSP 標頭")


@case("G1-092", "G1", "安全標頭：X-Content-Type-Options: nosniff", "nosniff", "medium")
def h_xcto(ctx):
    v = _hdrs(ctx).get("X-Content-Type-Options", "")
    return check(v.lower() == "nosniff", f"XCTO: {v}", f"缺漏：{v or '(none)'}")


@case("G1-093", "G1", "安全標頭：frame-ancestors / X-Frame-Options（防 clickjacking）", "CSP frame-ancestors 或 X-Frame-Options", "medium")
def h_frame(ctx):
    h = _hdrs(ctx)
    ok = "frame-ancestors" in h.get("Content-Security-Policy", "").lower() or bool(h.get("X-Frame-Options"))
    return check(ok, f"XFO={h.get('X-Frame-Options')} CSP-fa={'frame-ancestors' in h.get('Content-Security-Policy', '').lower()}", "兩者皆缺")


@case("G1-094", "G1", "安全標頭：Referrer-Policy", "存在（建議 no-referrer / same-origin / strict-origin*）", "low")
def h_ref(ctx):
    v = _hdrs(ctx).get("Referrer-Policy", "")
    return check(bool(v), f"Referrer-Policy: {v}", "缺漏")


@case("G1-095", "G1", "伺服器資訊洩漏（Server / X-Powered-By 版本號）", "不揭露具體版本", "low")
def h_server(ctx):
    h = _hdrs(ctx)
    v = f"{h.get('Server', '')} {h.get('X-Powered-By', '')}".strip()
    return check(not re.search(r"\d+\.\d+", v), f"Server/X-Powered-By: {v or '(none)'}", f"揭露版本：{v}")
