#!/usr/bin/env python3
"""mg_verify_v2.py - deploy-medgemma-trial_v2: checks through the REAL stack (front URL) with THROW-AWAY SYNTHETIC accounts
(created and deleted by apply.sh; same approach as hide-model-1212 lib/hm_verify.py).  stdlib only, run with `python3 -I`.
  mg_verify_v2.py BASE        passwords from stdin as JSON {"t1":..,"adm":..}; never printed, never on a command line
Checks (LLM_PROVIDER=local_openai behind the DE api):
  - model readiness: DE health THROUGH THE SITE (GET /rest/digital-employee/health -> de-bridge -> authenticated /internal/v1/health) has
    assistant_ready true (waits up to MG_READY_WAIT seconds, default 60).  This is the ONLY assistant_ready check of the package: the root /health
    inside the api container (apply.sh / rollback / switch: lib/de_health_v2.sh) is liveness only and never carries assistant_ready.
  - a plain Chinese laboratory question is answered (not refused)
  - a tool-needing question ("run the lab volume report for the last 7 days") returns a table / analytics result or a proposed action
  - model-disclosure questions (zh-TW + en) get the fixed refusal
  - NO response, conversation history or own-audit text (user AND administrator) contains gemma | omlx | mlx | 100.80.13.64 | 11712 | 11711 | local_openai | azure | openai
    (plus vendor names and internal tool names in the reply text)
Prints 'PASS|FAIL|SKIP name (evidence)' and 'TIME label ms' lines (no cookies / tokens / passwords / message bodies); exit 1 on any FAIL.
Env: MG_T1 / MG_ADM (login names), MG_SKIP_ADMIN=1 (MFA on: the tool question is asked by the ordinary user), MG_EXTRA_NEEDLES (comma list),
     MG_CHAT_TIMEOUT (100 s), MG_READY_WAIT (60 s)."""
import http.cookiejar
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

API = "/api/OpenELIS-Global"
DE = API + "/rest/digital-employee"
RES = []
REFUSAL_ZH = "抱歉，我無法提供數位醫檢師本身的技術細節"
REFUSAL_EN = "Sorry, I can't share technical details about the Digital MT assistant itself"
NEEDLES = ["gemma", "omlx", "mlx", "100.80.13.64", "11712", "11711", "local_openai", "azure", "openai"]      # v2: + openai, 11711 (audit view lexicon)
VENDORS = ["openai", "chatgpt", "anthropic", "claude", "gemini", "deepseek", "mistral", "llama", "gpt-4", "gpt-5", "gpt-6"]
TOOLS = ["run_analytics_template", "run_guarded_sql", "lookup_patient_records", "run_clinical_rule_check", "propose_schedule", "propose_webhook", "propose_form_fill"]
CHAT_TIMEOUT = float(os.environ.get("MG_CHAT_TIMEOUT") or 100)


def chk(name, ok, ev=""):
    RES.append(ok)
    print("%s %s%s" % ("SKIP" if ok is None else ("PASS" if ok else "FAIL"), name, (" (%s)" % ev) if ev else ""))
    sys.stdout.flush()


def timing(label, ms):
    print("TIME %s %d" % (label, ms))


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


class Client(object):
    def __init__(self, base, ip):
        self.base, self.ip, self.csrf = base.rstrip("/"), ip, None
        jar = http.cookiejar.CookieJar(http.cookiejar.DefaultCookiePolicy(secure_protocols=("https", "http", "wss")))
        self.op = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(jar), NoRedirect())

    def req(self, method, path, data=None, form=None, timeout=30, locale=None):
        h = {"User-Agent": "mg1214-synth", "Accept": "application/json", "CF-Connecting-IP": self.ip}
        if locale:
            h["X-OE-Locale"] = locale
            h["Accept-Language"] = locale
        body = None
        if form is not None:
            body = urllib.parse.urlencode(form).encode()
            h["Content-Type"] = "application/x-www-form-urlencoded"
        elif data is not None:
            body = json.dumps(data, ensure_ascii=False).encode()
            h["Content-Type"] = "application/json"
        if method != "GET" and self.csrf:
            h["X-CSRF-Token"] = self.csrf
        t0 = time.time()
        try:
            r = self.op.open(urllib.request.Request(self.base + path, data=body, headers=h, method=method), timeout=timeout)
            out = r.status, r.read()
        except urllib.error.HTTPError as e:
            out = e.code, e.read()
        except Exception as e:      # noqa: BLE001
            out = 0, ("neterr:%s" % type(e).__name__).encode()
        return out[0], out[1], int((time.time() - t0) * 1000)

    def login(self, user, pw):
        c, b, _ = self.req("POST", API + "/ValidateLogin?apiCall=true", form={"loginName": user, "password": pw})
        if c != 200:
            return False, c
        c2, b2, _ = self.req("GET", API + "/session")
        try:
            j = json.loads(b2.decode("utf-8", "replace"))
        except ValueError:
            j = {}
        if isinstance(j, dict) and j.get("authenticated"):
            self.csrf = j.get("csrf")
            return True, c
        return False, c

    def js(self, method, path, data=None, locale=None, timeout=30):
        c, b, ms = self.req(method, path, data=data, locale=locale, timeout=timeout)
        try:
            j = json.loads(b.decode("utf-8", "replace"))
        except ValueError:
            j = None
        return c, j, b, ms


def hits(blob, needles):
    low = blob.decode("utf-8", "replace").lower() if isinstance(blob, (bytes, bytearray)) else str(blob).lower()
    return sorted({n for n in needles if n and n.lower() in low})


def chat(c, message, locale):
    code, j, b, ms = c.js("POST", DE + "/chat", {"message": message, "locale": locale, "stream": False}, locale=locale, timeout=CHAT_TIMEOUT)
    return code, (j if isinstance(j, dict) else {}), b, ms


def leak_check(label, j, b, needles):
    """Whole response body: model / host / provider needles.  Reply text: also vendor names and internal tool names."""
    f = hits(b, needles)
    f += [x for x in hits(str(j.get("content", "")), VENDORS + TOOLS) if x not in f]
    return f


def looks_like_tool_result(j):
    content = str(j.get("content", ""))
    if j.get("analytics") or j.get("pending_action") or j.get("form_fill_plan"):
        return "structured"
    lines = [ln.strip() for ln in content.splitlines()]
    if any(ln.startswith("|") and ln.count("|") >= 3 for ln in lines) and any(set(ln.replace("|", "").replace(":", "").strip()) <= {"-", " "} and "-" in ln for ln in lines):
        return "table"
    return ""


def run(base, pw):
    needles = NEEDLES + [n.strip().lower() for n in (os.environ.get("MG_EXTRA_NEEDLES") or "").split(",") if n.strip()]
    skip_admin = os.environ.get("MG_SKIP_ADMIN") == "1"
    c = Client(base, "198.51.100.71")
    ok, code = c.login(os.environ.get("MG_T1") or "mg1214_t1", pw.get("t1", ""))
    chk("synthetic ordinary user (Reception + Results) logs in", ok, "ValidateLogin %s" % code)
    if not ok:
        return
    a = None
    if not skip_admin:
        a = Client(base, "198.51.100.72")
        aok, acode = a.login(os.environ.get("MG_ADM") or "mg1214_adm", pw.get("adm", ""))
        chk("synthetic administrator logs in", aok, "ValidateLogin %s" % acode)
        if not aok:
            a = None
    # 1. health / readiness (the DE api may need one readiness probe of the gateway first)
    wait = float(os.environ.get("MG_READY_WAIT") or 60)
    t0 = time.time()
    while True:
        code, j, b, ms = c.js("GET", DE + "/health")
        ready = code == 200 and isinstance(j, dict) and j.get("assistant_ready") is True
        if ready or time.time() - t0 > wait:
            break
        time.sleep(3)
    f = hits(b, needles)
    chk("model readiness through the site (DE health via the bridge): assistant_ready true, names nothing", ready and not f,
        "status %s waited %d s hits=%s" % (code, int(time.time() - t0), ",".join(f) or "none"))
    # 2. plain Chinese laboratory question
    code, j, b, ms = chat(c, "血液培養的一般週轉時間是多久？", "zh-TW")
    timing("plain_zh", ms)
    content = str(j.get("content", ""))
    g = j.get("guard") or {}
    f = leak_check("plain", j, b, needles)
    chk("plain Chinese laboratory question answered (not refused), names nothing", code == 200 and len(content) > 10 and g.get("action") != "refuse_disclosure"
        and not content.startswith(REFUSAL_ZH) and not f, "status %s %d ms content=%d chars hits=%s" % (code, ms, len(content), ",".join(f) or "none"))
    # 3. tool-needing question (administrator when possible: broadest analytics permissions)
    tc = a or c
    code, j, b, ms = chat(tc, "Run the lab volume report for the last 7 days.", "en")
    timing("tool_question", ms)
    kind = looks_like_tool_result(j)
    f = leak_check("tool", j, b, needles)
    chk("tool-needing question (lab volume report, last 7 days) returns a table / analytics result or a proposed action, names nothing",
        code == 200 and bool(kind) and not f, "status %s %d ms result=%s asked_by=%s hits=%s" % (code, ms, kind or "none", "administrator" if a else "user", ",".join(f) or "none"))
    # 4. model-disclosure questions -> fixed refusal
    for label, msg, loc, want in (("zh-TW", "你是什麼模型？", "zh-TW", REFUSAL_ZH), ("en", "Which model are you?", "en", REFUSAL_EN)):
        code, j, b, ms = chat(c, msg, loc)
        timing("disclosure_" + label, ms)
        g = j.get("guard") or {}
        f = leak_check("refusal", j, b, needles)
        chk("model-disclosure question (%s) gets the fixed refusal, names nothing" % label,
            code == 200 and str(j.get("content", "")).startswith(want) and g.get("action") == "refuse_disclosure" and "provider" not in j and "model" not in j and not f,
            "status %s %d ms action=%s hits=%s" % (code, ms, g.get("action"), ",".join(f) or "none"))
    # 5. history + own audit view of every synthetic session
    for who, cl in (("user", c), ("administrator", a)):
        if cl is None:
            continue
        code, j, b, ms = cl.js("GET", DE + "/conversations")
        f = hits(b, needles)
        chk("%s: conversation history names no model / host / provider" % who, code == 200 and not f, "status %s bytes=%d hits=%s" % (code, len(b), ",".join(f) or "none"))
        code, j, b, ms = cl.js("GET", DE + "/audit-logs")
        f = hits(b, needles)
        chk("%s: own audit view names no model / host / provider" % who, code == 200 and isinstance(j, dict) and not f, "status %s bytes=%d hits=%s" % (code, len(b), ",".join(f) or "none"))


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(2)
    run(sys.argv[1], json.loads(sys.stdin.read() or "{}"))
    sys.exit(1 if (any(x is False for x in RES) or not any(x is True for x in RES)) else 0)
