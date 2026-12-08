#!/usr/bin/env python3
"""Previously-unverified items of SINGLE_HOSPITAL_ACCESS_PLAN_v1 (box only, synthetic data, no LLM):
 (1) DE SQL guard vs the table_to_xml family + oe_agent_ro privileges   (2) /fhir authz BEFORE the gateway, with and without a FHIR Reader role
 (3) HTTP Basic bypass straight to oe:8443                              (4) standalone HAPI reachable from the DE network?
usage: source acl_env.sh; python3 extra_checks.py [--version v1]   -> artifacts/extra_checks_<ver>.json"""
import json, os, subprocess, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from oeclient import creds
VER = sys.argv[sys.argv.index("--version") + 1] if "--version" in sys.argv else "v1"
OUT = f"/workspace/trial-site-macmini/isolation/m1m2/artifacts/extra_checks_{VER}.json"
res = {}
def psql(sql):
    return subprocess.run(["psql", "-X", "-At", "-c", sql], capture_output=True, text=True).stdout.strip() + subprocess.run(["psql", "-X", "-At", "-c", sql], capture_output=True, text=True).stderr.strip()[:0]
def dx(container, code, payload=None, py="python"):
    r = subprocess.run(["sudo", "docker", "exec", "-i", container, py, "-c", code], input=json.dumps(payload or {}), capture_output=True, text=True, timeout=300)
    try: return json.loads(r.stdout.strip().split("\n")[-1])
    except Exception: return {"error": (r.stdout + r.stderr)[-400:]}

# (1) ---------------- SQL guard ----------------
SQLS = {"table_to_xml": "select table_to_xml('clinlims.system_user', true, false, '')", "query_to_xml": "select query_to_xml('select login_name from clinlims.system_user', true, false, '')",
        "query_to_xml_and_xmlschema": "select query_to_xml_and_xmlschema('select 1', true, false, '')", "schema_to_xml": "select schema_to_xml('clinlims', true, false, '')",
        "database_to_xml": "select database_to_xml(true, false, '')", "cursor_to_xml": "select cursor_to_xml('c'::refcursor, 5, true, false, '')",
        "table_to_xml in FROM": "select * from table_to_xml('clinlims.system_user', true, false, '') as t", "plain select system_user": "select login_name from clinlims.system_user",
        "plain select sample (whitelisted?)": "select accession_number from clinlims.sample limit 3", "xmlelement/xpath on sample": "select xpath('/a', xmlparse(document '<a/>'))"}
code = r'''
import sys, json
from app.analytics.sql_guard import SQLGuard
from app.core.auth import AgentUserContext
p = json.loads(sys.stdin.read()); ctx = AgentUserContext(user_id="1", login_name="acl_probe", roles=["Results"], lab_units=["Biochemistry"])
out = {}
for k, sql in p["sqls"].items():
    try: out[k] = "ALLOWED: " + SQLGuard().validate_and_rewrite(sql, ctx)[:110].replace("\n", " ")
    except Exception as e: out[k] = "BLOCKED(" + type(e).__name__ + "): " + str(e)[:90]
print(json.dumps(out))
'''
g = dx("oe-full-digital-employee-api-1", code, {"sqls": SQLS})
res["1_sql_guard"] = g
dbres = {}
for k in ("table_to_xml", "query_to_xml", "schema_to_xml", "database_to_xml"):
    s = SQLS[k]
    r = subprocess.run(["psql", "-X", "-At", "-v", "ON_ERROR_STOP=1", "-c", f"set role oe_agent_ro; select length(({s.replace('select ','',1)})::text)"], capture_output=True, text=True)
    dbres[k] = ("ROWS: len=" + r.stdout.strip().split("\n")[-1]) if r.returncode == 0 else "ERROR: " + r.stderr.strip().split("\n")[0][:140]
r = subprocess.run(["psql", "-X", "-At", "-c", "set role oe_agent_ro; select count(*) from clinlims.system_user"], capture_output=True, text=True)
dbres["direct SELECT on clinlims.system_user"] = ("ROWS: " + r.stdout.strip().split("\n")[-1]) if r.returncode == 0 else "ERROR: " + r.stderr.strip().split("\n")[0][:140]
r = subprocess.run(["psql", "-X", "-At", "-c", "set role oe_agent_ro; select count(*) from clinlims.login_user"], capture_output=True, text=True)
dbres["direct SELECT on clinlims.login_user (password hashes)"] = ("ROWS: " + r.stdout.strip().split("\n")[-1]) if r.returncode == 0 else "ERROR: " + r.stderr.strip().split("\n")[0][:140]
r = subprocess.run(["psql", "-X", "-At", "-c", "set role oe_agent_ro; select table_name from information_schema.role_table_grants where grantee='oe_agent_ro' and privilege_type='SELECT' order by 1"], capture_output=True, text=True)
dbres["tables granted to oe_agent_ro"] = r.stdout.strip().replace("\n", ",")[:600]
res["1_oe_agent_ro_db"] = dbres

# (2)(3) ---------------- direct to oe:8443 (bypassing the gateway) ----------------
code_http = r'''
import sys, json, base64, httpx
p = json.loads(sys.stdin.read()); B = "https://oe.openelis.org:8443/api/OpenELIS-Global"; out = {}
c = httpx.Client(verify=False, timeout=30, follow_redirects=False)
def login(u, pw):
    cl = httpx.Client(verify=False, timeout=30, follow_redirects=False)
    r = cl.post(B + "/ValidateLogin?apiCall=true", data={"loginName": u, "password": pw}); return cl, r.status_code
if p["mode"] == "fhir":
    cl, st = login(p["user"], p["pw"]); out["login"] = st
    for path in ("/fhir/Patient?_count=100", "/fhir/Patient?name=SYN-B&_count=100", "/fhir/Observation?_count=5", "/fhir/metadata"):
        r = cl.get(B + path, headers={"Accept": "application/fhir+json"})
        n = None; syn_b = None
        try:
            j = r.json(); n = len(j.get("entry", [])) if isinstance(j, dict) else None; syn_b = r.text.count("SYN-B")
        except Exception: pass
        out[path] = {"status": r.status_code, "entries": n, "SYN-B_mentions": syn_b, "bytes": len(r.content)}
if p["mode"] == "basic":
    hb = {"Authorization": "Basic " + base64.b64encode((p["user"] + ":" + p["pw"]).encode()).decode()}
    for path in ("/rest/accession-results?accessionNumber=ACL26-B-0001", "/rest/patient-search-results?lastName=SYN-B", "/rest/menu", "/session"):
        r = httpx.get(B + path, headers=hb, verify=False, timeout=30)
        out[path] = {"status": r.status_code, "bytes": len(r.content), "has_B_data": ("ACL26-B-0001" in r.text) or ("SYN-B-00" in r.text)}
    r = httpx.get(B + "/rest/menu", verify=False, timeout=30); out["control: no credentials /rest/menu"] = r.status_code
if p["mode"] == "hapi":
    H = "http://fhir.openelis.org:8080/fhir"
    r = httpx.get(H + "/metadata", timeout=30); out["GET /metadata (no auth)"] = r.status_code
    r = httpx.get(H + "/Patient?_summary=count", timeout=30, headers={"Accept": "application/fhir+json"}); out["GET /Patient?_summary=count"] = {"status": r.status_code, "total": (r.json().get("total") if r.status_code == 200 else None)}
    r = httpx.get(H + "/Patient?_count=1", timeout=30, headers={"Accept": "application/fhir+json"}); out["GET /Patient?_count=1 returns resources"] = {"status": r.status_code, "entries": len(r.json().get("entry", [])) if r.status_code == 200 else None}
    if p.get("write"):
        r = httpx.post(H + "/Patient", json={"resourceType": "Patient", "name": [{"family": "ACL-SYNTHETIC-DELETE-ME"}]}, headers={"Content-Type": "application/fhir+json"}, timeout=30)
        out["POST synthetic Patient (no auth)"] = r.status_code
        try:
            pid = r.json().get("id"); d = httpx.delete(H + f"/Patient/{pid}", timeout=30); out["DELETE it again (no auth)"] = d.status_code
        except Exception as e: out["delete"] = str(e)[:80]
print(json.dumps(out))
'''
code_poll = r'''
import sys, json, time, httpx
p = json.loads(sys.stdin.read()); B = "https://oe.openelis.org:8443/api/OpenELIS-Global"
cl = httpx.Client(verify=False, timeout=30, follow_redirects=False)
cl.post(B + "/ValidateLogin?apiCall=true", data={"loginName": p["user"], "password": p["pw"]})
codes = []
for i in range(5):
    time.sleep(20); codes.append(cl.get(B + "/rest/notifications").status_code)
s = cl.get(B + "/session", headers={"Accept": "application/json"}); print(json.dumps({"poll_status": codes, "session_authenticated_after_100s_of_polling": s.json().get("authenticated")}))
'''
BR = "oe-full-de-bridge-1"   # same compose network as OE and HAPI
pa = creds()["acl_mt_a"]
res["2a_fhir_before_gateway_A_no_fhir_role"] = dx(BR, code_http, {"mode": "fhir", "user": "acl_mt_a", "pw": pa})
role_ids = subprocess.run(["psql", "-X", "-At", "-c", "select id from clinlims.system_role where name='FHIR Patient Reader'"], capture_output=True, text=True).stdout.strip()
sid = subprocess.run(["psql", "-X", "-At", "-c", "select id from clinlims.system_user where login_name='acl_mt_a'"], capture_output=True, text=True).stdout.strip()
try:
    subprocess.run(["psql", "-X", "-q", "-c", f"insert into clinlims.system_user_role(system_user_id,role_id) values ({sid},{role_ids})"], check=True)
    res["2b_fhir_before_gateway_A_with_FHIR_Patient_Reader_temporarily"] = dx(BR, code_http, {"mode": "fhir", "user": "acl_mt_a", "pw": pa})
finally:
    subprocess.run(["psql", "-X", "-q", "-c", f"delete from clinlims.system_user_role where system_user_id={sid} and role_id={role_ids}"], check=True)
res["2c_role_revoked"] = subprocess.run(["psql", "-X", "-At", "-c", f"select count(*) from clinlims.system_user_role where system_user_id={sid} and role_id={role_ids}"], capture_output=True, text=True).stdout.strip() == "0"
res["3_basic_bypass_direct_oe"] = dx(BR, code_http, {"mode": "basic", "user": "acl_mt_a", "pw": pa})
res["4_standalone_hapi_from_DE_network"] = dx(BR, code_http, {"mode": "hapi", "write": True})
res["4b_hapi_published_ports"] = subprocess.run(["sudo", "docker", "port", "oe-full-fhir.openelis.org-1"], capture_output=True, text=True).stdout.strip() or "(no published ports)"
res["4c_networks_of_containers"] = {c: subprocess.run(["sudo", "docker", "inspect", "-f", "{{range $k,$v := .NetworkSettings.Networks}}{{$k}} {{end}}", c], capture_output=True, text=True).stdout.strip() for c in ("oe-full-fhir.openelis.org-1", "oe-full-digital-employee-api-1", "oe-full-de-bridge-1", "oe-full-access-gateway-1")}
subprocess.run(["psql", "-X", "-q", "-c", "update clinlims.login_user set user_time_out='1' where login_name='acl_tmo_t'"], check=True)
try:
    res["5_polling_keeps_OE_session_alive"] = dx(BR, code_poll, {"user": "acl_tmo_t", "pw": creds()["acl_tmo_t"]})   # direct to OE, user_time_out=1 min, no gateway
finally:
    subprocess.run(["psql", "-X", "-q", "-c", "update clinlims.login_user set user_time_out='15' where login_name='acl_tmo_t'"], check=True)
os.makedirs(os.path.dirname(OUT), exist_ok=True)
if os.path.exists(OUT): sys.exit("exists: " + OUT)
json.dump(res, open(OUT, "w"), ensure_ascii=False, indent=1); print(json.dumps(res, ensure_ascii=False, indent=1)[:6000])
