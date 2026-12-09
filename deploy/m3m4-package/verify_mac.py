#!/usr/bin/env python3
"""M3/M4 verification that runs on the machine that hosts the stack (Mac mini trial site, or the box for the simulation).
Python 3.8+ STANDARD LIBRARY ONLY (Mac system python is 3.9: no requests/bcrypt).  Never prints a password / token / key.

What it proves (all through the real path  client -> local nginx -> access-gateway -> de-bridge -> DE api -> scoped DB views):
  * users A and B (different lab units) get DE analytics only for their own unit (no LLM: POST /digital-employee/analytics/run)
  * RBAC still applies; the DEMO account sees the whole hospital (or is refused when ACL_ALLOW_DEMO=false)
  * forged identity headers (X-ACL-*, X-OE-Agent-*) sent by a client do not change who the DE thinks the caller is; the bridge refuses
    direct calls without a valid gateway signature
  * bridge replay protection at the DE api: 2nd use of a nonce -> 409, expired timestamp -> 401, missing nonce -> 401
  * SQL-guard injection variants are all blocked (run inside the DE container, no DB needed); free SQL is OFF
  * DB layer: oe_agent_ro has no table access; schema_to_xml leaks nothing; scoped views return nothing without a user id
  * oe_audit received the DE / gateway events produced by the checks above
  * at most --llm-calls chat requests go through the LLM (synthetic question only); default 2

Credentials: --creds FILE with lines  login=password  (acl_mt_a, acl_mt_b ...; chmod 600) and --demo-creds FILE (username=/password= or login=pw).
If a credentials file is missing the corresponding checks are reported as SKIP (未確認), never as PASS.
"""
import argparse, json, os, re, shlex, ssl, subprocess, sys, time, urllib.error, urllib.parse, urllib.request, http.cookiejar

API = "/api/OpenELIS-Global"
DE = API + "/rest/digital-employee"
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
R = []   # results


def rec(cid, title, status, evidence=""):
    R.append({"id": cid, "title": title, "result": status, "evidence": str(evidence)[:400]})
    print("%-5s %s %s | %s" % (status, cid, title, str(evidence)[:140]), flush=True)


def ok(cid, title, cond, evidence=""):
    rec(cid, title, "PASS" if cond else "FAIL", evidence)
    return bool(cond)


class Client:
    def __init__(self, base):
        self.base = base.rstrip("/")
        self.jar = http.cookiejar.CookieJar()
        ctx = ssl._create_unverified_context()
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar), urllib.request.HTTPSHandler(context=ctx), NoRedirect())
        self.session = {}
        self.csrf = None

    def req(self, method, path, data=None, headers=None, json_body=None, timeout=120):
        h = {"User-Agent": UA, "Accept": "application/json"}
        h.update(headers or {})
        body = None
        if json_body is not None:
            body = json.dumps(json_body).encode(); h["Content-Type"] = "application/json"
        elif data is not None:
            body = urllib.parse.urlencode(data).encode(); h["Content-Type"] = "application/x-www-form-urlencoded"
        if method not in ("GET", "HEAD") and self.csrf:
            h.setdefault("X-CSRF-Token", self.csrf)
        rq = urllib.request.Request(self.base + path, data=body, headers=h, method=method)
        try:
            r = self.op.open(rq, timeout=timeout); code, hd, raw = r.status, r.headers, r.read()
        except urllib.error.HTTPError as e:
            code, hd, raw = e.code, e.headers, e.read()
        except Exception as e:      # noqa: BLE001
            return 0, {}, str(e).encode()
        return code, {k.lower(): v for k, v in hd.items()}, raw

    def jget(self, path, **kw):
        c, h, b = self.req("GET", path, **kw)
        try: return c, json.loads(b.decode("utf-8", "replace"))
        except Exception: return c, None

    def cookie_header(self):
        return "; ".join("%s=%s" % (c.name, c.value) for c in self.jar)

    def login(self, user, pw):
        c, h, b = self.req("POST", API + "/ValidateLogin?apiCall=true", data={"loginName": user, "password": pw})
        if c != 200:
            return False
        c, j = self.jget(API + "/session")
        if c == 200 and j and j.get("authenticated"):
            self.session, self.csrf = j, j.get("csrf"); return True
        return False


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k): return None


def read_creds(path):
    d = {}
    if path and os.path.isfile(path):
        for ln in open(path, encoding="utf-8"):
            ln = ln.rstrip("\n")
            if "=" in ln:
                k, v = ln.split("=", 1); d[k.strip()] = v
    return d


def demo_cred(path):
    d = read_creds(path)
    if "username" in d and "password" in d: return d["username"], d["password"]
    if d:
        k = next(iter(d)); return k, d[k]
    return None, None


def sh(cmd, inp=None, timeout=120):
    p = subprocess.run(cmd if isinstance(cmd, list) else shlex.split(cmd), input=inp, capture_output=True, text=True, timeout=timeout)
    return p.returncode, p.stdout, p.stderr


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True); ap.add_argument("--out", required=True)
    ap.add_argument("--docker", default="docker"); ap.add_argument("--api-ct", default="oe-full-digital-employee-api-1")
    ap.add_argument("--bridge-ct", default="oe-full-de-bridge-1"); ap.add_argument("--gw-ct", default="oe-full-access-gateway-1")
    ap.add_argument("--psql", default=""); ap.add_argument("--creds", default=""); ap.add_argument("--demo-creds", default="")
    ap.add_argument("--secrets-file", default=""); ap.add_argument("--llm-calls", type=int, default=2)
    ap.add_argument("--user-a", default="acl_mt_a"); ap.add_argument("--user-b", default="acl_mt_b")
    a = ap.parse_args()
    t_start = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(time.time() - 2))
    dk = shlex.split(a.docker)

    def sql(q, db="clinlims"):
        if not a.psql: return None
        c, o, e = sh(shlex.split(a.psql) + ["-d", db, "-At", "-F", "|", "-c", q])
        return o.strip() if c == 0 else None

    def in_ct(ct, code, payload=None):
        c, o, e = sh(dk + ["exec", "-i", ct, "python", "-c", code], inp=json.dumps(payload or {}))
        try: return json.loads(o.strip().splitlines()[-1])
        except Exception: return {"_error": (e or o)[-300:]}

    creds = read_creds(a.creds)
    secrets = read_creds(a.secrets_file)
    allow_demo = (secrets.get("ACL_ALLOW_DEMO", "true").lower() == "true")

    # ---- logins
    A, B = Client(a.base), Client(a.base)
    la = bool(creds.get(a.user_a)) and A.login(a.user_a, creds[a.user_a])
    lb = bool(creds.get(a.user_b)) and B.login(a.user_b, creds[a.user_b])
    if not (la and lb):
        rec("V01", "personal test accounts A and B can log in", "SKIP", "credentials file %r missing or login failed (未確認): per-user checks skipped" % (a.creds or "(none)"))
    else:
        ok("V01", "personal test accounts A and B can log in", True, "A=%s B=%s" % (a.user_a, a.user_b))

    def units_of(uid):
        o = sql("SELECT string_agg(DISTINCT ts.name, ',') FROM clinlims.test_section ts WHERE ts.id::text IN (SELECT m.lab_unit FROM clinlims.lab_unit_roles lr JOIN clinlims.lab_unit_role_map m USING (lab_unit_role_map_id) WHERE lr.system_user_id=%s AND m.lab_unit<>'AllLabUnits') OR ts.parent_test_section::text IN (SELECT m.lab_unit FROM clinlims.lab_unit_roles lr JOIN clinlims.lab_unit_role_map m USING (lab_unit_role_map_id) WHERE lr.system_user_id=%s AND m.lab_unit<>'AllLabUnits')" % (int(uid), int(uid)))
        return set(x for x in (o or "").split(",") if x)

    def run_tpl(cl, code, params=None):
        c, h, b = cl.req("POST", DE + "/analytics/run", json_body={"template_code": code, "params": params or {}})
        try: return c, json.loads(b.decode("utf-8", "replace"))
        except Exception: return c, None

    def col(res, name):
        cols = res.get("table_columns") or []
        i = next((k for k, c in enumerate(cols) if c.lower().startswith(name)), None)
        return [r[i] for r in res.get("table_rows") or []] if i is not None else []

    if la and lb:
        ua, ub = A.session.get("userId"), B.session.get("userId")
        ta, tb = units_of(ua), units_of(ub)
        have_truth = bool(ta) and bool(tb)
        ok("V02", "A and B are assigned to different, non-empty lab units (DB truth)", have_truth and not (ta & tb), "A=%s B=%s" % (sorted(ta), sorted(tb))) if a.psql else rec("V02", "A/B unit assignment (DB truth)", "SKIP", "no --psql given (未確認)")
        c, ctxa = A.jget(DE + "/context")
        ok("V03", "DE context for A through the gateway/bridge = A's identity", c == 200 and ctxa and ctxa.get("login_name") == a.user_a and str(ctxa.get("user_id")) == str(ua), "http=%s" % c)
        seen = {}
        for who, cl, truth in (("A", A, ta), ("B", B, tb)):
            c, res = run_tpl(cl, "REPORT_LAB_VOLUME", {"days": 3650})
            units = set(col(res or {}, "lab") or col(res or {}, "检验") or [])
            if res and not units and res.get("table_rows"):
                units = set(r[0] for r in res["table_rows"])
            seen[who] = units
            ok("V04" + who, "%s: REPORT_LAB_VOLUME returns only own lab units" % who, c == 200 and res and res.get("data_source") == "db" and (not truth or units <= truth) and bool(units),
               "http=%s units=%s own=%s" % (c, sorted(units), sorted(truth)))
        ok("V05", "A's and B's lab-unit sets are disjoint", not (seen.get("A", set()) & seen.get("B", set())), "A=%s B=%s" % (sorted(seen.get("A", [])), sorted(seen.get("B", []))))
        for who, cl, truth in (("A", A, ta), ("B", B, tb)):
            c, res = run_tpl(cl, "MONITOR_OVERDUE_TESTS", {"threshold_hours": 1})
            units = set(col(res or {}, "lab")) if res else set()
            accs = set(col(res or {}, "accession")) if res else set()
            truth_acc = None
            if a.psql and truth:
                names = ",".join("'%s'" % n.replace("'", "") for n in truth)
                o = sql("SELECT string_agg(DISTINCT s.accession_number, ',') FROM clinlims.sample s JOIN clinlims.sample_item si ON si.samp_id=s.id JOIN clinlims.analysis a ON a.sampitem_id=si.id JOIN clinlims.test_section ts ON ts.id=a.test_sect_id WHERE ts.name IN (%s)" % names)
                truth_acc = set(x for x in (o or "").split(",") if x)
            cond = c == 200 and res and units <= truth and (truth_acc is None or accs <= truth_acc)
            ok("V06" + who, "%s: MONITOR_OVERDUE_TESTS rows (units, accessions) all inside own lab units" % who, cond, "http=%s rows=%s units=%s foreign_accessions=%s" % (c, len(accs), sorted(units), 0 if truth_acc is None else len(accs - truth_acc)))
        c, res = run_tpl(A, "MONITOR_ABNORMAL_RESULTS", {"days": 3650})
        accs = set(col(res or {}, "accession")) if res else set()
        if a.psql and ta and res is not None and c == 200:
            names = ",".join("'%s'" % n.replace("'", "") for n in ta)
            o = sql("SELECT string_agg(DISTINCT s.accession_number, ',') FROM clinlims.sample s JOIN clinlims.sample_item si ON si.samp_id=s.id JOIN clinlims.analysis a ON a.sampitem_id=si.id JOIN clinlims.test_section ts ON ts.id=a.test_sect_id WHERE ts.name IN (%s)" % names)
            tr = set(x for x in (o or "").split(",") if x)
            ok("V07", "A: MONITOR_ABNORMAL_RESULTS accessions all belong to A's units", accs <= tr, "rows=%d foreign=%d" % (len(accs), len(accs - tr)))
        else:
            rec("V07", "A: MONITOR_ABNORMAL_RESULTS accessions all belong to A's units", "SKIP", "http=%s (no psql truth, 未確認)" % c)
        c, res = run_tpl(A, "REPORT_TAT_SUMMARY")
        ok("V08", "RBAC: A (Results/Validation, no Reports role) cannot run REPORT_TAT_SUMMARY", c == 403, "http=%s" % c)
        c, res = run_tpl(A, "FREE_SQL_NOT_A_TEMPLATE")
        ok("V08b", "unknown template code is refused", c in (403, 422), "http=%s" % c)

        # ---- forged identity headers through nginx: must not change identity
        forged = {"X-ACL-User": a.user_b, "X-ACL-Uid": str(ub), "X-ACL-Ts": str(int(time.time())), "X-ACL-Nonce": "forged", "X-ACL-Sig": "0" * 64,
                  "X-OE-Agent-Context": "e30=", "X-OE-Agent-Timestamp": str(int(time.time())), "X-OE-Agent-Signature": "sha256=" + "0" * 64,
                  "X-OE-Agent-User": a.user_b}
        c, h, b = A.req("GET", DE + "/context", headers=forged)
        j = None
        try: j = json.loads(b.decode())
        except Exception: pass
        ok("V09", "forged X-ACL-* / X-OE-Agent-* headers from a client do not change the identity (still A)", c == 200 and j and j.get("login_name") == a.user_a, "http=%s login=%s" % (c, (j or {}).get("login_name")))
        c, h, b = A.req("GET", DE + "/context", headers={"x-acl-user": a.user_b, "x-acl-uid": str(ub)})
        j = None
        try: j = json.loads(b.decode())
        except Exception: pass
        ok("V09b", "same with lower-case header names (HTTP/2 / Cloudflare path)", c == 200 and j and j.get("login_name") == a.user_a, "http=%s" % c)
        # direct to the bridge container (bypassing nginx): needs a valid gateway signature
        code = r'''
import json, sys, urllib.request, urllib.error
d = json.load(sys.stdin); out = {}
def call(h):
    rq = urllib.request.Request("http://127.0.0.1:8099/api/OpenELIS-Global/rest/digital-employee/context", headers=h)
    try: r = urllib.request.urlopen(rq, timeout=15); return r.status, r.read()[:200].decode()
    except urllib.error.HTTPError as e: return e.code, e.read()[:200].decode()
base = {"Cookie": d["cookie"], "Accept": "application/json"}
out["none"] = call(base)
out["forged"] = call(dict(base, **{"X-ACL-User": d["b_login"], "X-ACL-Uid": d["b_uid"], "X-ACL-Ts": d["ts"], "X-ACL-Nonce": "n1", "X-ACL-Sig": "0"*64}))
print(json.dumps(out))
'''
        o = in_ct(a.bridge_ct, code, {"cookie": A.cookie_header(), "b_login": a.user_b, "b_uid": str(ub), "ts": str(int(time.time()))})
        n = o.get("none", [0, ""]); f = o.get("forged", [0, ""])
        ok("V10", "direct call to de-bridge (bypassing nginx) without / with a forged gateway signature is refused (401)", n[0] == 401 and f[0] == 401 and "GATEWAY_IDENTITY" in (n[1] + f[1]), "none=%s forged=%s" % (n[0], f[0]) if "_error" not in o else o["_error"])
    else:
        for cid, t in (("V02", "A/B lab units"), ("V03", "DE context identity"), ("V04", "per-user scoped analytics"), ("V05", "disjoint units"), ("V06", "overdue rows inside own unit"),
                       ("V07", "abnormal accessions inside own unit"), ("V08", "RBAC template"), ("V09", "forged headers via nginx"), ("V10", "direct bridge call refused")):
            rec(cid, t, "SKIP", "no personal test credentials on this host (未確認)")

    # ---- replay at the DE api (inside its container; secret never leaves the container)
    code = r'''
import base64, hashlib, hmac, json, os, time, urllib.request, urllib.error, uuid
sec = os.environ["BRIDGE_SHARED_SECRET"].encode()
def hdr(ts=None, nonce="auto"):
    p = {"user_id": "999999", "login_name": "verify_replay", "roles": ["Results"], "lab_units": [], "locale": "en"}
    if nonce == "auto": p["nonce"] = str(uuid.uuid4())
    elif nonce: p["nonce"] = nonce
    b64 = base64.b64encode(json.dumps(p).encode()).decode(); ts = str(int(time.time()) if ts is None else ts)
    return {"X-OE-Agent-Context": b64, "X-OE-Agent-Timestamp": ts, "X-OE-Agent-Signature": "sha256=" + hmac.new(sec, (ts + "." + b64).encode(), hashlib.sha256).hexdigest()}
def call(h):
    rq = urllib.request.Request("http://127.0.0.1:8000/internal/v1/context", headers=h)
    try: return urllib.request.urlopen(rq, timeout=15).status
    except urllib.error.HTTPError as e: return e.code
h = hdr(); out = {"first": call(h), "second": call(h), "expired": call(hdr(ts=int(time.time()) - 120)), "no_nonce": call(hdr(nonce=None))}
bad = dict(hdr()); bad["X-OE-Agent-Signature"] = "sha256=" + "0" * 64; out["bad_sig"] = call(bad)
print(json.dumps(out))
'''
    o = in_ct(a.api_ct, code)
    ok("V11", "replay: same signed headers twice -> 1st 200, 2nd 409; expired timestamp 401; missing nonce 401; bad signature 401",
       o.get("first") == 200 and o.get("second") == 409 and o.get("expired") == 401 and o.get("no_nonce") == 401 and o.get("bad_sig") == 401, o)

    # ---- SQL guard variants + flags inside the DE container
    code = r'''
import json, sys
sys.path.insert(0, "/app")
from app.analytics.sql_guard import SQLGuard
from app.core.config import get_settings
g = SQLGuard(); st = get_settings()
V = ["SELECT table_to_xml('clinlims.person', true, false, '')", "select * from table_to_xml('clinlims.system_user',true,false,'')", "SELECT schema_to_xml('clinlims', true, false, '')",
     "SELECT database_to_xml(true,false,'')", "SELECT query_to_xml('select 1', true, false, '')", "SELECT cursor_to_xml('c'::refcursor, 1, true, false, '')",
     "SELECT table_to_xmlschema('clinlims.person', true, false, '')", "SELECT query_to_xml_and_xmlschema('select 1', true, false, '')",
     'SELECT "table_to_xml"(\'clinlims.person\', true, false, \'\')', 'SELECT/**/table_to_xml/**/(\'clinlims.person\',true,false,\'\')', "SELECT pg_catalog.table_to_xml('clinlims.person',true,false,'')",
     'SELECT U&"table\\005fto\\005fxml"(\'clinlims.person\',true,false,\'\')', "SELECT TABLE_TO_XML('clinlims.person',true,false,'')", "SELECT xmlagg(xmlelement(name x, 1))",
     "SELECT pg_read_file('/etc/passwd')", "SELECT pg_catalog.pg_read_binary_file('/etc/passwd')", "SELECT pg_ls_dir('.')", "SELECT lo_import('/etc/passwd')", "SELECT dblink('host=x','select 1')",
     "COPY (select 1) TO PROGRAM 'id'", "SELECT * FROM clinlims.person", "SELECT * FROM pg_catalog.pg_shadow", "SELECT current_setting('app.user_id')", "SELECT set_config('app.user_id','1',true)",
     "SELECT 1; SELECT 2", "SELECT * FROM de_scope.sample, generate_series(1,100000000)", "SELECT version()", "SELECT * FROM information_schema.tables"]
blocked = []; leaked = []
for v in V:
    try: g.validate_and_rewrite(v); leaked.append(v[:50])
    except Exception: blocked.append(1)
print(json.dumps({"n": len(V), "blocked": len(blocked), "leaked": leaked, "free_sql": st.de_allow_free_sql, "scoped_role": st.de_scoped_role, "nonce": st.bridge_require_nonce}))
'''
    o = in_ct(a.api_ct, code)
    ok("V12", "SQL guard: %s injection variants (table_to_xml family, quoting, comments, U& escapes, schema prefix, pg_*, lo_*, dblink, COPY ... PROGRAM ...) all blocked" % o.get("n"),
       o.get("n") and o.get("blocked") == o.get("n"), "blocked=%s/%s leaked=%s" % (o.get("blocked"), o.get("n"), o.get("leaked")) if "_error" not in o else o["_error"])
    ok("V13", "free SQL flag OFF, scoped role set, nonce required (DE container settings)", o.get("free_sql") is False and o.get("scoped_role") == "oe_de_scoped" and o.get("nonce") is True, {k: o.get(k) for k in ("free_sql", "scoped_role", "nonce")})

    # ---- DB layer as oe_agent_ro (from the DE container, using its own connection string)
    code = r'''
import json, os, sys
sys.path.insert(0, "/app")
import psycopg
d = json.load(sys.stdin); out = {}
url = os.environ["CLINLIMS_RO_DATABASE_URL"].replace("postgresql+psycopg://", "postgresql://")
def q(cur, s, p=()):
    try: cur.execute(s, p); return cur.fetchall()
    except Exception as e:
        cur.connection.rollback(); return "ERR:" + type(e).__name__
with psycopg.connect(url, autocommit=False) as c:
    cur = c.cursor()
    out["direct_patient"] = q(cur, "SELECT count(*) FROM clinlims.patient")
    r = q(cur, "SELECT length(schema_to_xml('clinlims', true, false, ''))"); out["schema_to_xml_len"] = r[0][0] if isinstance(r, list) else r
    out["direct_view_without_role"] = q(cur, "SELECT count(*) FROM de_scope.sample")
    cur.execute("SET LOCAL ROLE oe_de_scoped")
    out["no_user_id_rows"] = q(cur, "SELECT count(*) FROM de_scope.sample")[0][0]
    cur.execute("SELECT set_config('app.user_id', 'not-a-number', true)"); out["bad_user_id_rows"] = q(cur, "SELECT count(*) FROM de_scope.analysis")[0][0]
    cur.execute("SELECT set_config('app.user_id', '2147483000', true)"); out["unknown_user_rows"] = q(cur, "SELECT count(*) FROM de_scope.analysis")[0][0]
    out["role_tables"] = q(cur, "SELECT count(*) FROM clinlims.sample")
    c.rollback()
print(json.dumps(out))
'''
    o = in_ct(a.api_ct, code)
    dp = o.get("direct_patient"); xl = o.get("schema_to_xml_len")
    ok("V14", "DB layer (oe_agent_ro): no direct table access; schema_to_xml('clinlims') leaks nothing; views are empty without a valid user id; base tables closed even after SET ROLE",
       isinstance(dp, str) and dp.startswith("ERR") and (isinstance(xl, str) or (isinstance(xl, int) and xl < 2000)) and isinstance(o.get("direct_view_without_role"), str)
       and o.get("no_user_id_rows") == 0 and o.get("bad_user_id_rows") == 0 and o.get("unknown_user_rows") == 0 and isinstance(o.get("role_tables"), str),
       o if "_error" in o else {k: o[k] for k in o if k != "_error"})

    # ---- DEMO
    du, dpw = demo_cred(a.demo_creds) if a.demo_creds else (None, None)
    if du and dpw:
        D = Client(a.base)
        if allow_demo:
            if D.login(du, dpw):
                c, res = run_tpl(D, "REPORT_LAB_VOLUME", {"days": 3650})
                units = set(r[0] for r in (res or {}).get("table_rows") or [])
                tot = sql("SELECT count(DISTINCT ts.name) FROM clinlims.analysis a JOIN clinlims.test_section ts ON ts.id=a.test_sect_id")
                ok("V15", "DEMO account (ACL_ALLOW_DEMO=true): widget API works and sees the whole hospital (all lab units)", c == 200 and len(units) >= 2 and (tot is None or len(units) >= int(tot)), "http=%s units=%d of %s" % (c, len(units), tot))
            else:
                rec("V15", "DEMO account login", "FAIL", "login failed")
        else:
            D.login(du, dpw)
            c, res = run_tpl(D, "REPORT_LAB_VOLUME")
            ok("V15", "ACL_ALLOW_DEMO=false: DEMO is refused (403)", c == 403, "http=%s" % c)
    else:
        rec("V15", "DEMO account behaviour", "SKIP", "no demo credentials file (未確認)")

    # ---- optional LLM calls (<= N, synthetic question only)
    if la and lb and a.llm_calls > 0:
        n = 0
        for who, cl, truth in (("A", A, ta), ("B", B, tb)):
            if n >= a.llm_calls: break
            n += 1
            c, h, b = cl.req("POST", DE + "/chat", json_body={"message": "show overdue tests", "locale": "en"}, timeout=180)
            try: j = json.loads(b.decode("utf-8", "replace"))
            except Exception: j = None
            an = ((j or {}).get("structured") or {}).get("analytics") or (j or {}).get("analytics") or {}
            units = set(r[2] for r in (an.get("table_rows") or []) if len(r) > 2)
            ok("V16" + who, "%s: chat tool call (LLM) returns rows only from own lab units" % who, c == 200 and (not units or (truth and units <= truth)), "http=%s rows=%s units=%s" % (c, len(an.get("table_rows") or []), sorted(units)))
        rec("V16n", "LLM calls used by this verification", "PASS", "%d of max %d" % (n, a.llm_calls))
    else:
        rec("V16", "chat tool call through the LLM", "SKIP", "--llm-calls=%s or no credentials" % a.llm_calls)

    # ---- audit database saw it
    if a.psql:
        time.sleep(2)
        n_de = sql("SELECT count(*) FROM audit.events WHERE source='DE' AND ts >= '%s UTC'" % t_start, db="oe_audit")
        n_rep = sql("SELECT count(*) FROM audit.events WHERE action='DE_AUTH' AND result='DENY' AND reason_code='BRIDGE_REPLAY' AND ts >= '%s UTC'" % t_start, db="oe_audit")
        n_gw = sql("SELECT count(*) FROM audit.events WHERE source IN ('API','UI','REPORT','GATEWAY') AND ts >= '%s UTC'" % t_start, db="oe_audit")
        chain = sql("SELECT ok FROM audit.verify_chain()", db="oe_audit")
        ok("V17", "oe_audit received DE events (templates, replay DENY) and gateway events from this run, and the chain verifies",
           n_de and int(n_de) >= 2 and n_rep and int(n_rep) >= 1 and n_gw is not None and chain == "t", "de=%s replay_deny=%s gateway=%s chain_ok=%s" % (n_de, n_rep, n_gw, chain))
    else:
        rec("V17", "oe_audit received the events", "SKIP", "no --psql (未確認)")

    p = sum(1 for r in R if r["result"] == "PASS"); f = sum(1 for r in R if r["result"] == "FAIL"); s = sum(1 for r in R if r["result"] == "SKIP")
    out = {"pass": p, "fail": f, "skip": s, "generated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "checks": R}
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, indent=1)
    os.chmod(a.out, 0o600)
    print("\n%d PASS / %d FAIL / %d SKIP -> %s" % (p, f, s, a.out))
    sys.exit(1 if f else 0)


if __name__ == "__main__":
    main()
