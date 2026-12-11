#!/usr/bin/env python3
"""End-to-end ACL acceptance tests on the box test environment (synthetic data only).  Writes test_results_vN.json / .md (never overwrites).
usage: source /workspace/acl-env/acl_env.sh; python3 run_acl_tests.py [--version v1] [--skip-redeploy]"""
import glob, json, os, subprocess, sys, time, hashlib, shutil, re
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from oeclient import Client, creds, API, BASE
HERE = os.path.dirname(os.path.abspath(__file__)); DEP = os.path.abspath(os.path.join(HERE, ".."))
ISO = "/workspace/trial-site-macmini/isolation/m1m2"; ART = ISO + "/artifacts"; AUD = "/workspace/trial-site-full/logs/acl/acl_audit_v1.jsonl"
VER = sys.argv[sys.argv.index("--version") + 1] if "--version" in sys.argv else "v1"
R = API + "/rest/"; results = []; T0 = time.time()


def psql(sql):
    r = subprocess.run(["psql", "-X", "-At", "-F", "|", "-c", sql], capture_output=True, text=True); return r.stdout.strip()


def rec(tid, title, ok, evidence):
    results.append({"id": tid, "title": title, "result": "PASS" if ok else "FAIL", "evidence": evidence}); print(("PASS" if ok else "FAIL"), tid, title, "|", evidence[:150], flush=True)


def reason(r):
    return r.headers.get("X-ACL-Reason") or (r.json().get("reason") if r.headers.get("content-type", "").startswith("application/json") and r.text.startswith("{") and '"reason"' in r.text else None)


def gw_denied(r, why=None):
    rs = r.headers.get("X-ACL-Reason")
    return r.status_code in (401, 403) and rs is not None and (why is None or rs == why)


def redeploy(*kv):
    subprocess.run(["bash", DEP + "/scripts/redeploy_box_sidecar.sh", *kv], capture_output=True, text=True, check=True); time.sleep(2)


def audit_lines():
    return [json.loads(l) for l in open(AUD)] if os.path.exists(AUD) else []


def checksum(analysis_ids):
    ids = ",".join(analysis_ids)
    return psql(f"select md5(coalesce(string_agg(a.id||':'||coalesce(a.status_id::text,'')||':'||coalesce(a.lastupdated::text,'')||':'||coalesce(r.value,''),'|' order by a.id,r.id),'')) from clinlims.analysis a left join clinlims.result r on r.analysis_id=a.id where a.id in ({ids})")


def lc_request(path, headers, base=None, method="GET"):
    """Raw request with ALL header names lower-case (what Cloudflare -> front_proxy.mjs / HTTP/2 deliver).  Returns (status, headers_lc, text)."""
    import http.client, ssl, urllib.parse as up
    u = up.urlparse(base or BASE); ctx = ssl._create_unverified_context()
    c = http.client.HTTPSConnection(u.hostname, u.port, context=ctx, timeout=60) if u.scheme == "https" else http.client.HTTPConnection(u.hostname, u.port, timeout=60)
    c.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
    c.putheader("host", f"{u.hostname}:{u.port}"); c.putheader("accept", "application/json"); c.putheader("accept-encoding", "identity")
    for k, v in headers.items(): c.putheader(k.lower(), v)
    c.endheaders(); r = c.getresponse(); body = r.read().decode("utf-8", "replace"); hd = {k.lower(): v for k, v in r.getheaders()}; c.close()
    return r.status, hd, body


def ck(cl):
    """session cookie header value of a logged-in test Client (never printed)"""
    return "; ".join(f"{c.name}={c.value}" for c in cl.s.cookies)


def lc_denied(res, why=None):
    st, hd, _ = res
    return st in (401, 403) and hd.get("x-acl-reason") is not None and (why is None or hd["x-acl-reason"] == why)


def lc_suite(tag, base, A, Rc, pw):
    """Run (a)(b)(c)(d) with lower-case header names against `base` (direct gateway or via the Node front proxy)."""
    import base64
    ba = {"authorization": "Basic " + base64.b64encode(f"acl_mt_a:{pw}".encode()).decode()}
    out = []
    rs = [lc_request(R + p, ba, base) for p in ("accession-results?accessionNumber=ACL26-B-0001", "menu", "accession-results?accessionNumber=ACL26-A-0001")]
    out.append(("a", "lower-case 'authorization: Basic' with A's correct credentials -> 403 http_basic_disabled (B accession, menu, own accession)", all(lc_denied(x, "http_basic_disabled") for x in rs), str([(x[0], x[1].get("x-acl-reason")) for x in rs])))
    cA = {"cookie": ck(A)}
    rb = [lc_request(R + p, cA, base) for p in ("accession-results?accessionNumber=ACL26-B-0001", "LogbookResults?labNumber=ACL26-B-0001&doRange=false&finished=false", "AccessionValidation?accessionNumber=ACL26-B-0001&unitType=&doRange=false")]
    ro = lc_request(R + "accession-results?accessionNumber=ACL26-A-0001", cA, base)
    out.append(("b", "lower-case 'cookie' A session: B accession (accession-results / LogbookResults / AccessionValidation) -> 403 out_of_lab_unit_scope; own accession -> 200", all(lc_denied(x, "out_of_lab_unit_scope") for x in rb) and ro[0] == 200 and "ACL26-A-0001" in ro[2], f"B={[(x[0], x[1].get('x-acl-reason')) for x in rb]} own={ro[0]}"))
    return out


def lc_tests(A, Rc, pw):
    """T130-T135: header-name case must never matter (public URL path lower-cases every header name)."""
    import base64, socket
    ba = lc_suite("direct", BASE, A, Rc, pw)
    rec("T130", "[lower-case headers, direct 18443] " + ba[0][1], ba[0][2], ba[0][3])
    rec("T131", "[lower-case headers, direct 18443] " + ba[1][1], ba[1][2], ba[1][3])
    # (c) Reception search with lower-case cookie: capped at 20 and audited (client_ip taken from lower-case x-forwarded-for)
    n0 = len([e for e in audit_lines() if e.get("reason_code") == "patient_search" and (e.get("who") or {}).get("login_name") == "acl_rcp_r"])
    st, hd, body = lc_request(R + "patient-search-results?lastName=%E6%A8%A1%E6%93%AC", {"cookie": ck(Rc), "x-forwarded-for": "203.0.113.77"})
    n = len(json.loads(body)["patientSearchResults"]) if st == 200 else -1
    ev = [e for e in audit_lines() if e.get("reason_code") == "patient_search" and (e.get("who") or {}).get("login_name") == "acl_rcp_r"]
    rec("T132", "[lower-case headers] R patient search (cookie lower-case) is capped at 20 and a new audit event is written (client_ip from lower-case x-forwarded-for)", st == 200 and n == 20 and len(ev) == n0 + 1 and ev[-1].get("rows_returned") == 20 and ev[-1].get("truncated") is True and ev[-1].get("client_ip") == "203.0.113.77", f"HTTP {st} rows={n} audit events {n0}->{len(ev)} client_ip={ev[-1].get('client_ip') if ev else None}")
    # (d) anonymous behaves as before
    ra = lc_request(R + "menu", {}); rb = lc_request(R + "accession-results?accessionNumber=ACL26-B-0001", {}); rg = Client().get(R + "menu"); rf = lc_request("/api/OpenELIS-Global/fhir/Patient", {})
    rec("T133", "[lower-case headers] anonymous requests unchanged: same status as with capitalised headers; no data; /fhir still 403", ra[0] == rg.status_code and rb[0] in (302, 401, 403) and "ACL26-B" not in rb[2] and rf[0] == 403, f"menu={ra[0]} (capitalised: {rg.status_code}) B-accession={rb[0]} fhir={rf[0]}")
    # via the Node front proxy (same logic as the public URL path: all header names lower-cased by Node)
    port = "18972"; fp = "/workspace/trial-site-full/front_proxy.mjs"
    env = dict(os.environ, FULL_FRONT_PORT=port, FULL_OE_HTTPS_PORT=BASE.rsplit(":", 1)[1], FULL_URL_FILE="/dev/null", FULL_PUBLIC_HOST="")
    pr = subprocess.Popen(["node", fp], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(30):
            try: socket.create_connection(("127.0.0.1", int(port)), 1).close(); break
            except OSError: time.sleep(0.3)
        nb = f"http://127.0.0.1:{port}"
        via = lc_suite("node", nb, A, Rc, pw)
        rec("T134", "[via Node front_proxy.mjs, public path] " + via[0][1], via[0][2], via[0][3])
        rec("T135", "[via Node front_proxy.mjs, public path] " + via[1][1], via[1][2], via[1][3])
        st, hd, body = lc_request(R + "patient-search-results?lastName=%E6%A8%A1%E6%93%AC", {"cookie": ck(Rc)}, nb)
        rec("T136", "[via Node front_proxy.mjs, public path] R patient search capped at 20", st == 200 and len(json.loads(body)["patientSearchResults"]) == 20, f"HTTP {st}")
    finally:
        pr.terminate()
        try: pr.wait(10)
        except Exception: pr.kill()


def main():
    os.makedirs(ART, exist_ok=True)
    if os.path.exists(ISO + f"/test_results_{VER}.json"):
        sys.exit(f"test_results_{VER}.json exists - pass --version v2 (never overwrite)")
    units = json.load(open(ISO + "/test_units.json"))
    pa = psql("select sh.patient_id||'|'||s.id from clinlims.sample s join clinlims.sample_human sh on sh.samp_id=s.id where s.accession_number='ACL26-A-0001'").split("|")
    pb = psql("select sh.patient_id||'|'||s.id from clinlims.sample s join clinlims.sample_human sh on sh.samp_id=s.id where s.accession_number='ACL26-B-0001'").split("|")
    ana_b = psql("select a.id from clinlims.analysis a join clinlims.sample_item si on si.id=a.sampitem_id where si.samp_id=%s" % pb[1]).split()
    ana_a = psql("select a.id from clinlims.analysis a join clinlims.sample_item si on si.id=a.sampitem_id where si.samp_id=%s" % pa[1]).split()
    pn = psql("select p.id from clinlims.patient p join clinlims.person pe on pe.id=p.person_id where pe.last_name='SYN-N-001'")
    A, B, Rc, C, M, D, RP = (Client(x) for x in ("acl_mt_a", "acl_mt_b", "acl_rcp_r", "acl_nounit_c", "acl_admin_m", "acl_demo", "acl_rpt_a"))
    rec("T00", "all 7 test accounts can log in (200)", all(c.login_status == 200 for c in (A, B, Rc, C, M, D, RP)), str([c.login_status for c in (A, B, Rc, C, M, D, RP)]))
    # ---------- M1 accounts ----------
    rows = psql("select login_name||'='||user_time_out||'/'||(password_expired_dt-current_date)||'d' from clinlims.login_user where login_name like 'acl\\_%' order by 1").split("\n")
    rec("T01", "personal accounts: user_time_out=15, password expiry ~90 days", all("=15/" in x and re.search(r"/(8\d|9[0-1])d", x) for x in rows if x), "; ".join(rows))
    # ---------- (f) isolation A<->B, REST ----------
    def hits(cl, qs, key):
        r = cl.get(R + "patient-search-results?" + qs); j = r.json() if r.status_code == 200 else {}
        return r, [x for x in j.get("patientSearchResults", [])]
    nm = lambda l: sorted(x["lastName"] for x in l)
    r, lst = hits(A, "lastName=SYN-B", ""); rec("T10", "A patient-search for SYN-B (U2): no U2-only patient in the answer (OE matches all 7 'SYN' rows, gateway keeps only patients with U1 samples)", r.status_code == 200 and not any(n.startswith("SYN-B") for n in nm(lst)) and len(lst) == 3, f"HTTP {r.status_code} rows={nm(lst)}")
    r, lst = hits(A, "lastName=SYN-A", ""); rec("T11", "A patient-search for SYN-A (U1) returns own patients (3)", r.status_code == 200 and len(lst) == 3, f"rows={len(lst)}")
    r = A.get(R + "patient-search?lastName=SYN-B"); l2 = r.json() if r.status_code == 200 else [None]; rec("T12", "A /patient-search (list variant) for SYN-B: no U2-only patient", r.status_code == 200 and not any(x["lastName"].startswith("SYN-B") for x in l2) and len(l2) == 3, f"HTTP {r.status_code} rows={nm(l2)}")
    r, lst = hits(B, "lastName=SYN-A", ""); rec("T13", "B patient-search for SYN-A: no U1-only patient (symmetry)", r.status_code == 200 and not any(n.startswith("SYN-A") for n in nm(lst)) and len(lst) == 3, f"rows={nm(lst)}")
    r, lst = hits(A, "lastName=%E6%A8%A1%E6%93%AC", ""); rec("T14", "A searching shared (seed) patients: only patients having U1 samples (30 seed patients all have U1 samples)", r.status_code == 200 and len(lst) == 30, f"rows={len(lst)}")
    reads = [("accession-results?accessionNumber=ACL26-B-0001", "accession-results (B accession)"), ("LogbookResults?labNumber=ACL26-B-0001&doRange=false&finished=false", "LogbookResults (B accession)"),
             ("AccessionValidation?accessionNumber=ACL26-B-0001&unitType=&doRange=false", "AccessionValidation (B accession)"), (f"patient-details?patientID={pb[0]}", "patient-details (B patient)"),
             (f"test-result-tree?patientId={pb[0]}", "test-result-tree (B patient)"), (f"result-tree?patientId={pb[0]}", "result-tree (B patient)"),
             (f"results-entry/analysis/{ana_b[0]}/history", "results-entry history (B analysis id)"), (f"AccessionValidation/auto-validated?accessionNumber=ACL26-B-0001", "auto-validated (B)"),
             (f"qa-checklist/by-lab-number/ACL26-B-0001", "qa-checklist (B)"), (f"reportQueue/orders/{pb[1]}", "reportQueue orders (B sample id)")]
    for i, (p, name) in enumerate(reads):
        r = A.get(R + p); rec(f"T2{i}", f"A reads {name} -> blocked", gw_denied(r), f"HTTP {r.status_code} reason={r.headers.get('X-ACL-Reason')}")
    r = A.get(R + "accession-results?accessionNumber=ACL26-A-0001"); rec("T30", "positive control: A reads own accession-results -> 200 with data", r.status_code == 200 and "ACL26-A-0001" in r.text, f"HTTP {r.status_code}")
    r = A.get(R + f"patient-details?patientID={pa[0]}"); rec("T31", "positive control: A reads own patient-details -> not gateway-denied", r.status_code == 200, f"HTTP {r.status_code}")
    r = B.get(R + "accession-results?accessionNumber=ACL26-A-0001"); rec("T32", "B reads A accession-results -> blocked (symmetry)", gw_denied(r), f"HTTP {r.status_code}")
    r = B.get(R + "accession-results?accessionNumber=ACL26-B-0001"); rec("T33", "positive control: B reads own", r.status_code == 200 and "ACL26-B-0001" in r.text, f"HTTP {r.status_code}")
    # ---------- writes ----------
    before = checksum(ana_b)
    w = [("POST", f"results-entry/analysis/{ana_b[0]}/result", {"value": "999"}), ("POST", f"AccessionValidation/analysis/{ana_b[0]}/release", {}),
         ("PUT", "GenericSampleOrder/ACL26-B-0001", {"accessionNumber": "ACL26-B-0001"}),
         ("POST", "LogbookResults", {"testResult": [{"analysisId": ana_b[0], "accessionNumber": "ACL26-B-0001", "resultValue": "999"}]}),
         ("POST", "AccessionValidation", {"resultList": [{"analysisId": ana_b[0], "accessionNumber": "ACL26-B-0001", "isAccepted": True}]}),
         ("POST", "SampleEdit", {"accessionNumber": "ACL26-B-0001"})]
    for i, (m, p, body) in enumerate(w):
        r = A.req(m, R + p, json=body); rec(f"T4{i}", f"A {m} {p.split('/')[0]} on B data (body/path ids) -> blocked", gw_denied(r), f"HTTP {r.status_code} reason={r.headers.get('X-ACL-Reason')}")
    rec("T46", "B-unit data unchanged after all A write attempts (checksum of analysis+result rows)", checksum(ana_b) == before, f"{before[:12]} == {checksum(ana_b)[:12]}")
    r = A.post(R + "LogbookResults", json={"testResult": [{"analysisId": ana_a[0], "accessionNumber": "ACL26-A-0001"}]}); rec("T47", "positive control: A write to own analysis is NOT gateway-denied (OE answers)", not gw_denied(r), f"HTTP {r.status_code} (OE decides)")
    # ---------- FHIR (c) ----------
    fh = ["/api/OpenELIS-Global/fhir/Patient", "/api/OpenELIS-Global/fhir/Observation?subject=Patient/1", "/fhir/Patient", "/fhir", "/api/OpenELIS-Global/fhir/metadata", "/api/OpenELIS-Global/FHIR/Patient",
          "/api/OpenELIS-Global//fhir/Patient", "/api/OpenELIS-Global/./fhir/Patient", "/api/OpenELIS-Global/%66hir/Patient", "/api/OpenELIS-Global/rest/fhir/Questionnaire/x", "/api/OpenELIS-Global/fhirx/Patient"]
    for who, cl in (("A", A), ("anonymous", Client())):
        bad = [(p, cl.get(p).status_code) for p in fh]; rec(f"T5{'0' if who=='A' else '1'}", f"FHIR paths closed for {who} (11 variants incl. encoded/dot/double-slash)", all(s in (403, 404, 400) for _, s in bad) and sum(1 for _, s in bad if s == 403) >= 9, str(bad)[:260])
    # ---------- C (no unit) ----------
    r1 = C.get(R + "menu"); r2 = C.get(API + "/session"); r3 = C.get(R + "accession-results?accessionNumber=ACL26-A-0001"); r4 = C.post(API + "/Logout")
    rec("T60", "C (no lab unit): everything 403 except session/logout", r1.status_code == 403 and r1.headers.get("X-ACL-Reason") == "no_lab_unit" and r3.status_code == 403 and r2.status_code == 200 and r4.status_code != 403, f"menu={r1.status_code}/{r1.headers.get('X-ACL-Reason')} session={r2.status_code} data={r3.status_code} logout={r4.status_code}")
    # ---------- R (Reception) ----------
    q = "patient-search-results?lastName=%E6%A8%A1%E6%93%AC"
    r = Rc.get(R + q); j = r.json(); n = len(j["patientSearchResults"]); direct = psql("select count(*) from clinlims.person where last_name like '%（模擬）%'")
    rec("T70", "R searches whole hospital but result is capped at 20", r.status_code == 200 and n == 20 and int(direct) > 20, f"returned={n}, matching patients in DB={direct}")
    r2 = Rc.get(R + q + "&page=2"); rec("T71", "R cannot bypass the cap via ?page=2", r2.status_code == 200 and len(r2.json()["patientSearchResults"]) == 0, f"page2 rows={len(r2.json()['patientSearchResults'])}")
    r3 = Rc.get(R + "patient-search-results?lastName=SYN-B"); rec("T72", "R finds U2 patients (SYN-B) although R is assigned to U1 only (whole-hospital demographics search)", r3.status_code == 200 and sum(1 for x in r3.json()["patientSearchResults"] if x["lastName"].startswith("SYN-B")) == 3, f"rows={nm(r3.json()['patientSearchResults'])}")
    r4 = Rc.get(R + "patient-search-results?lastName=%25"); rec("T73", "R wildcard-only search refused", gw_denied(r4, "search_too_broad"), f"HTTP {r4.status_code} reason={r4.headers.get('X-ACL-Reason')}")
    r5 = Rc.get(R + f"patient-details?patientID={pb[0]}"); rec("T74", "R can read demographics (patient-details) of a U2 patient (D2 documented exception; ID documents excluded since RT-AB-B)", r5.status_code == 200, f"HTTP {r5.status_code}")
    # RT-AB-B: ID documents are NOT part of the D2 demographics exception - same-unit only (pa = a U1 patient, pb = a U2 patient; R is assigned to U1)
    r5b = Rc.get(R + f"patient-id-documents/{pb[0]}"); rec("T74b", "R cannot read ID documents of a U2 patient (cross-unit, RT-AB-B)", gw_denied(r5b, "out_of_lab_unit_scope") or r5b.status_code in (401, 403), f"HTTP {r5b.status_code} reason={r5b.headers.get('X-ACL-Reason')}")
    r5c = Rc.get(R + f"patient-id-documents/{pb[0]}/1/full"); rec("T74c", "R cannot read a full-size ID document of a U2 patient", gw_denied(r5c, "out_of_lab_unit_scope") or r5c.status_code in (401, 403), f"HTTP {r5c.status_code} reason={r5c.headers.get('X-ACL-Reason')}")
    r5d = Rc.get(R + f"patient-id-documents/{pa[0]}"); rec("T74d", "R can read ID documents of a U1 (same-unit) patient", r5d.status_code == 200, f"HTTP {r5d.status_code}")
    r6 = Rc.get(R + "accession-results?accessionNumber=ACL26-B-0001"); rec("T75", "R cannot read the U2 sample's results", not (r6.status_code == 200) and gw_denied(r6) or r6.status_code in (401, 403), f"HTTP {r6.status_code} reason={r6.headers.get('X-ACL-Reason')}")
    ev = [e for e in audit_lines() if e.get("reason_code") == "patient_search" and (e.get("who") or {}).get("login_name") == "acl_rcp_r"]
    last = ev[-1] if ev else {}
    rec("T76", "every R search is audited: who, hashed/masked query, rows_returned<=20, time, IP, hash chain fields", bool(ev) and last.get("rows_returned") is not None and last.get("query_hmac") and last.get("client_ip") and last.get("prev_hash") and last.get("hash") and last.get("ts"), f"{len(ev)} search events; last: rows={last.get('rows_returned')} before={last.get('rows_before_filter')} trunc={last.get('truncated')} keys={last.get('query_keys')} masked={last.get('query_masked')}")
    # ---------- Basic (4) ----------
    import base64
    pw = creds()["acl_mt_a"]; hb = {"Authorization": "Basic " + base64.b64encode(f"acl_mt_a:{pw}".encode()).decode()}
    nb = Client()
    r = nb.get(R + "menu", headers=hb); r2 = nb.get(API + "/session", headers=hb); r3 = nb.get(R + "accession-results?accessionNumber=ACL26-A-0001", headers=hb)
    rec("T80", "HTTP Basic with A's CORRECT credentials refused at the gateway (403 http_basic_disabled)", all(x.status_code == 403 and x.headers.get("X-ACL-Reason") == "http_basic_disabled" for x in (r, r2, r3)), f"{[x.status_code for x in (r, r2, r3)]}")
    r = A.get(R + "menu", headers=hb); rec("T81", "Basic header on top of a valid cookie session is also refused", r.status_code == 403, f"HTTP {r.status_code}")
    # ---------- DEMO / admin / dashboards / reports ----------
    r = D.get(R + "menu"); rec("T90", "DEMO-type login works while ACL_ALLOW_DEMO=true", r.status_code == 200, f"HTTP {r.status_code}")
    r = M.get(R + "dashboards/management/summary"); r2 = A.get(R + "dashboards/management/summary"); r3 = M.get(R + "reports/tat/summary"); r4 = A.get(R + "reports/tat/summary")
    rec("T91", "admin unaffected; management dashboard / unscoped reports blocked for non-admin", r.status_code != 403 and r3.status_code != 403 and gw_denied(r2) and gw_denied(r4), f"admin dash={r.status_code} A dash={r2.status_code}/{r2.headers.get('X-ACL-Reason')} admin tat={r3.status_code} A tat={r4.status_code}")
    pp = lambda cl, rep: cl.get(API + f"/ReportPrint?report={rep}&type=patient&accessionDirect=ACL26-A-0001")
    r1 = pp(RP, "statisticsReport"); r2 = pp(RP, "patientCILNSP_vreduit"); r3 = pp(A, "patientCILNSP_vreduit"); r4 = pp(RP, "patientCILNSP_vreduit_x"); r5 = RP.get(API + "/ReportPrint?report=patientCILNSP_vreduit&type=patient&accessionDirect=ACL26-B-0001")
    rec("T92", "reports: only lab-unit-filtering report types for Reports role; others/other-unit accession 403", gw_denied(r1, "report_not_scoped") and not gw_denied(r2) and gw_denied(r3, "role_required") and gw_denied(r4, "report_not_scoped") and gw_denied(r5, "out_of_lab_unit_scope"), f"stats={r1.status_code} scoped={r2.status_code} A(noReportsRole)={r3.status_code}/{r3.headers.get('X-ACL-Reason')} unknown={r4.status_code} otherUnitAcc={r5.status_code}")
    r = RP.post(R + "ReportPrint", json={"report": "statisticsReport", "type": "indicator"}); rec("T93", "POST /rest/ReportPrint with unscoped report id blocked (body inspected)", gw_denied(r, "report_not_scoped"), f"HTTP {r.status_code}")
    # ---------- disable / enable ----------
    X = Client("acl_tmo_t"); ok0 = X.get(R + "menu").status_code == 200
    env = dict(os.environ, ACL_AUDIT_FILE=AUD); subprocess.run(["bash", DEP + "/scripts/disable_user.sh", "acl_tmo_t", "test T94"], env=env, capture_output=True, check=True)
    t = time.time(); r = X.get(R + "menu"); lag = time.time() - t; r2 = Client("acl_tmo_t").login_status
    subprocess.run(["bash", DEP + "/scripts/enable_user.sh", "acl_tmo_t", "test T94"], env=env, capture_output=True, check=True)
    r3 = Client("acl_tmo_t"); ok_after = r3.get(R + "menu").status_code == 200
    rec("T94", "disable_user.sh: live session blocked on the very next request (account_disabled), new login refused; enable_user.sh restores", ok0 and gw_denied(r, "account_disabled") and r2 != 200 and ok_after, f"before={ok0} live-session={r.status_code}/{r.headers.get('X-ACL-Reason')} new-login-status={r2} after-enable={ok_after}")
    # ---------- audit chain ----------
    v = subprocess.run([sys.executable, DEP + "/scripts/verify_audit.py", AUD], capture_output=True, text=True); n403 = [e for e in audit_lines() if e.get("result") == "DENY"]
    rec("T95", "every 403 is in the audit log; chain verifies", v.returncode == 0 and len(n403) >= 30, f"{v.stdout.strip()}; DENY events={len(n403)}")
    tmp = "/tmp/audit_tamper_test.jsonl"; shutil.copy(AUD, tmp); L = open(tmp).read().split("\n"); L[5] = L[5].replace('"result":"DENY"', '"result":"ALLOW"'); open(tmp, "w").write("\n".join(L))
    v2 = subprocess.run([sys.executable, DEP + "/scripts/verify_audit.py", tmp], capture_output=True, text=True)
    L2 = open(AUD).read().split("\n"); del L2[7]; open(tmp, "w").write("\n".join(L2)); v3 = subprocess.run([sys.executable, DEP + "/scripts/verify_audit.py", tmp], capture_output=True, text=True); os.remove(tmp)
    rec("T96", "verify_audit detects a modified line and a deleted line", v2.returncode == 1 and v3.returncode == 1, f"{v2.stdout.strip()} | {v3.stdout.strip()}")
    lc_tests(A, Rc, pw)
    # ---------- UI ----------
    env = dict(os.environ, PLAYWRIGHT_BROWSERS_PATH="/opt/ms-playwright")
    def pw(script, *args, **e):
        return subprocess.run(["node", HERE + "/" + script, *args], env=dict(env, **e), capture_output=True, text=True, timeout=400)
    pw("pw_ui_isolation.mjs", "acl_mt_a", "SYN-A", "SYN-B", "ACL26-B-0001", pb[0], ART + f"/ui_iso_A_{VER}.json", SEARCH_PATH="/Results", OWN_ACC="ACL26-A-0001")
    pw("pw_ui_isolation.mjs", "acl_mt_b", "SYN-B", "SYN-A", "ACL26-A-0001", pa[0], ART + f"/ui_iso_B_{VER}.json", SEARCH_PATH="/Results", OWN_ACC="ACL26-B-0001")
    pw("pw_ui_isolation.mjs", "acl_rcp_r", "SYN-A", "SYN-B", "ACL26-B-0001", pb[0], ART + f"/ui_iso_R_{VER}.json", SEARCH_PATH="/PatientManagement")
    for who, other in (("A", "B"), ("B", "A")):
        d = json.load(open(ART + f"/ui_iso_{who}_{VER}.json")); s = d["searches"]
        ok = s["own"].get("rows", 0) >= 1 and s["other"].get("rows", 9) == 0 and not s["other"].get("text_has_term") and all(not v.get("leaks_other_accession") and not v.get("text_has_other_prefix") for v in d["direct"].values())
        rec(f"T10{0 if who=='A' else 1}", f"UI ({who}): own accession found; other unit's accession/patient not visible via search box or direct URLs", ok, f"own rows={s['own'].get('rows')} other rows={s['other'].get('rows')} api={s['other'].get('calls')}")
    d = json.load(open(ART + f"/ui_iso_R_{VER}.json")); s = d["searches"]
    rec("T102", "UI (R): patient search form returns rows for own-unit AND other-unit synthetic patients (whole hospital), capped", s["own"].get("rows", 0) >= 3 and s["other"].get("rows", 0) >= 3, f"(OE matches every SYN-* name, R sees U1 and U2 patients) own={s['own'].get('rows')} other={s['other'].get('rows')}")
    base = ART + "/baseline_demo_v1.json"; pw("pw_crawl.mjs", "acl_demo", ART + f"/after_demo_{VER}.json", "--widget")
    d_ = json.load(open(ART + f"/after_demo_{VER}.json")); cmp_ = subprocess.run([sys.executable, HERE + "/compare_crawl.py", base, ART + f"/after_demo_{VER}.json"], capture_output=True, text=True).stdout.strip().split("\n")
    expected_blocked = [x for x in cmp_ if re.search(r"coldstorage|/alerts|storage/rooms|alert-notification", x)]
    rec("T103", "regression: DEMO-type login, home page, 18 pages and DE widget ('show overdue tests') still work; only admin-only modules (cold storage / storage / alerts) newly 403", d_["widget"]["answered"] and all(p.get("main") == 200 for p in d_["pages"].values()) and len(cmp_) == len(expected_blocked), f"widget={d_['widget']} diffs={len(cmp_)} (expected admin-only: {len(expected_blocked)})")
    for u in ("acl_mt_a", "acl_mt_b"):
        pw("pw_crawl.mjs", u, ART + f"/after_{u}_{VER}.json", "--widget"); d_ = json.load(open(ART + f"/after_{u}_{VER}.json"))
        rec(f"T104{u[-1]}", f"regression: {u} login -> home -> 18 pages -> DE widget answers 'show overdue tests'", d_["widget"]["answered"] and d_["after_login_url"] in ("/", "") and all(p.get("main") == 200 for p in d_["pages"].values()), f"widget={d_['widget']} home={d_['after_login_url']}")
    # ---------- phase 2: DEMO disabled ----------
    redeploy("ACL_ALLOW_DEMO=false")
    D2 = Client("acl_demo"); r = D2.get(R + "menu"); r2 = D2.get(API + "/session"); A2 = Client("acl_mt_a"); M2 = Client("acl_admin_m")
    rec("T110", "ACL_ALLOW_DEMO=false: DEMO-type login gets 403 on every request (demo_disabled)", gw_denied(r, "demo_disabled") and gw_denied(r2, "demo_disabled"), f"menu={r.status_code}/{r.headers.get('X-ACL-Reason')} session={r2.status_code}")
    rec("T111", "ACL_ALLOW_DEMO=false: personal accounts and admin unaffected", A2.get(R + "menu").status_code == 200 and M2.get(R + "menu").status_code == 200, f"A={A2.get(R+'menu').status_code} admin={M2.get(R+'menu').status_code}")
    redeploy("ACL_ALLOW_DEMO=true")
    # ---------- phase 3: timeouts ----------
    psql("update clinlims.login_user set user_time_out='1' where login_name='acl_tmo_t'")
    T = Client("acl_tmo_t"); a0 = T.get(R + "menu").status_code; time.sleep(75); r = T.get(R + "menu"); s = T.get(API + "/session")
    rec("T120", "OE session timeout honours login_user.user_time_out (set to 1 min for the test account): after 75 s idle the session is gone", a0 == 200 and r.status_code in (401, 302, 403) and not (s.json() or {}).get("authenticated"), f"before={a0} after-idle menu={r.status_code} session.authenticated={(s.json() or {}).get('authenticated')}")
    psql("update clinlims.login_user set user_time_out='15' where login_name='acl_tmo_t'")
    redeploy("ACL_IDLE_MINUTES=1")
    P = Client("acl_tmo_t"); P.get(R + "menu"); t0 = time.time(); poll = []
    while time.time() - t0 < 100:
        time.sleep(20); poll.append(P.get(R + "notifications").status_code)
    r = P.get(R + "menu")
    rec("T121", "background polling (/rest/notifications) does not keep a session alive past the gateway idle limit (1 min test setting; 15 min in production)", 401 in poll and r.status_code != 200 and poll[:2] == [200, 200], f"polls every 20 s={poll} (401 = gateway idle expiry hit the poll itself, then OE session was ended: 302) ; next interactive request -> {r.status_code}")
    redeploy("ACL_IDLE_MINUTES=15")
    n = sum(1 for x in results if x["result"] == "PASS"); out = {"version": VER, "generated": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "environment": "box oe-full (synthetic data, seed 42 + ACL26-* seed)", "units": units, "pass": n, "fail": len(results) - n, "duration_s": round(time.time() - T0), "tests": results}
    json.dump(out, open(ISO + f"/test_results_{VER}.json", "w"), ensure_ascii=False, indent=1)
    md = [f"# ACL 驗收測試結果 {VER}", "", f"- 環境：box oe-full（合成資料）；U1={units['U1_name']}({units['U1']}), U2={units['U2_name']}({units['U2']})", f"- 結果：**{n} PASS / {len(results)-n} FAIL**（{out['duration_s']} 秒）", "", "| ID | 測試 | 結果 | 證據 |", "|---|---|---|---|"]
    md += [f"| {t['id']} | {t['title']} | {t['result']} | {t['evidence'].replace('|','/')[:300]} |" for t in results]
    open(ISO + f"/test_results_{VER}.md", "w").write("\n".join(md) + "\n"); print(f"\n{n} PASS / {len(results)-n} FAIL")


if __name__ == "__main__":
    main()
