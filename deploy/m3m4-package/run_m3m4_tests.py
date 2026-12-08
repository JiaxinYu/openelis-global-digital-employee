#!/usr/bin/env python3
"""M3/M4 box test suite (synthetic data only).  Run on the box:   source /workspace/acl-env/acl_env.sh; python3 run_m3m4_tests.py --version v1
Needs: the box stack deployed by deploy_all.sh (PROFILE=box), the psycopg module (venv /workspace/m3m4-venv), PG* env (admin) from acl_env.sh.
Writes test_results_m3m4_<version>.json/.md into OUT_DIR (never overwrites).  Passwords are read from env files in memory only and never printed.
Part A (M4) runs against a SCRATCH database created from deploy/access-control/sql/m4_10_schema.sql (dropped at the end) plus read-only checks on the real oe_audit.
Part B (M3) embeds verify_mac.py results (A/B isolation, replay, forged headers, guard, DB layer) and runs pytest unit tests.
"""
import argparse, concurrent.futures as cf, csv, hashlib, io, json, os, re, stat, subprocess, sys, tempfile, time, uuid
import psycopg

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
SQL = os.path.join(REPO, "deploy", "access-control", "sql")
TOOL = os.path.join(REPO, "deploy", "access-control", "sidecar", "tools", "audit_tool.py")
SIDECAR = os.path.join(REPO, "deploy", "access-control", "sidecar")
OUT_DEFAULT = "/workspace/trial-site-macmini/isolation/m3m4"
RES = []


def rec(tid, title, ok, evidence="", req=""):
    RES.append({"id": tid, "title": title, "result": "PASS" if ok else "FAIL", "evidence": str(evidence)[:600], "req": req})
    print(("PASS " if ok else "FAIL ") + tid + " " + title + " | " + str(evidence)[:160], flush=True)


def skip(tid, title, why, req=""):
    RES.append({"id": tid, "title": title, "result": "SKIP", "evidence": why, "req": req}); print("SKIP", tid, why, flush=True)


def envfile(path):
    d = {}
    for l in open(path):
        if "=" in l and not l.startswith("#"):
            k, v = l.rstrip("\n").split("=", 1); d[k.strip()] = v.strip().strip('"')
    return d


def conn(db, user=None, pw=None):
    kw = dict(host=os.environ.get("PGHOST", "127.0.0.1"), port=int(os.environ.get("PGPORT", "15434")), dbname=db, autocommit=True, connect_timeout=5)
    kw["user"] = user or os.environ["PGUSER"]; kw["password"] = pw if user else os.environ["PGPASSWORD"]
    return psycopg.connect(**kw)


def try_sql(c, sql, params=()):
    try:
        cur = c.execute(sql, params)
        try: return True, cur.fetchall()
        except psycopg.ProgrammingError: return True, None
    except Exception as e:
        return False, type(e).__name__ + ": " + str(e).splitlines()[0][:120]


def ev(i, **kw):
    d = {"source": "GATEWAY", "action": "PHI_READ", "result": "ALLOW", "user_id": str(100 + i % 5), "login_name": "synth_u%d" % (i % 5), "patient_id": 9000 + i % 7, "resource": "/synthetic/%d" % i,
         "roles": ["Results"], "lab_unit": "Biochemistry", "purpose": "RESULT_ENTRY", "request_id": "r%d" % i, "detail": {"n": i}}
    d.update(kw); return d


def run_tool(dsn, *args):
    env = dict(os.environ); env["AUDIT_DSN"] = dsn
    p = subprocess.run([sys.executable, "-I", TOOL, *args], capture_output=True, text=True, env=env, timeout=120)
    return p.returncode, p.stdout + p.stderr


def dsn_for(db, user, pw):
    return "postgresql://%s:%s@%s:%s/%s" % (user, pw, os.environ.get("PGHOST", "127.0.0.1"), os.environ.get("PGPORT", "15434"), db)


def part_a(secrets):
    pw = {k: secrets["OE_AUDIT_%s_PASSWORD" % k.upper()] for k in ("owner", "gw", "de", "reader")}
    scratch = "oe_audit_t_" + time.strftime("%H%M%S") + uuid.uuid4().hex[:4]
    adm = conn("postgres")
    adm.execute('CREATE DATABASE "%s" OWNER oe_audit_owner' % scratch)
    adm.execute('REVOKE CONNECT ON DATABASE "%s" FROM PUBLIC' % scratch)
    adm.execute('GRANT CONNECT ON DATABASE "%s" TO oe_audit_owner, oe_audit_gw, oe_audit_de, oe_audit_reader' % scratch)
    try:
        sa = conn(scratch)
        sa.execute(open(os.path.join(SQL, "m4_10_schema.sql")).read())
        sa.execute(open(os.path.join(SQL, "m4_10_schema.sql")).read())     # idempotent
        rec("M4-01", "schema applies twice (idempotent), no secrets in SQL", not re.search(r"PASSWORD\s+'[^:]", open(os.path.join(SQL, "m4_10_schema.sql")).read()), "applied 2x", "M4 schema")
        gw = conn(scratch, "oe_audit_gw", pw["gw"]); de = conn(scratch, "oe_audit_de", pw["de"]); rd = conn(scratch, "oe_audit_reader", pw["reader"]); ow = conn(scratch, "oe_audit_owner", pw["owner"])
        # --- writers / privileges
        ok, r = try_sql(gw, "SELECT audit.append_events(%s::jsonb)", (json.dumps([ev(i) for i in range(10)]),))
        ok2, r2 = try_sql(de, "SELECT audit.append_event(%s::jsonb)", (json.dumps(ev(11, source="DE", action="DE_TOOL_CALL")),))
        rec("M4-02", "gateway role and DE role can append (append_events / append_event)", ok and ok2, (r, r2), "writers INSERT only")
        bad = {}
        for who, c in (("gw", gw), ("de", de)):
            for name, sql in (("select", "SELECT * FROM audit.events"), ("update", "UPDATE audit.events SET result='ALLOW'"), ("delete", "DELETE FROM audit.events"),
                              ("truncate", "TRUNCATE audit.events"), ("insert", "INSERT INTO audit.events(seq) VALUES (999)"), ("head", "UPDATE audit.chain_head SET seq=0"),
                              ("query_fn", "SELECT * FROM audit.query_events()"), ("purge", "SELECT * FROM audit.purge_expired()")):
                ok, m = try_sql(c, sql)
                if ok: bad[who + ":" + name] = "ALLOWED"
        rec("M4-03", "DE/gateway roles: SELECT/UPDATE/DELETE/TRUNCATE/INSERT-direct/head/query/purge all refused", not bad, bad or "all refused", "no UPDATE/DELETE/TRUNCATE")
        bad = {}
        for name, sql in (("update", "UPDATE audit.events SET result='ALLOW'"), ("delete", "DELETE FROM audit.events"), ("truncate", "TRUNCATE audit.events"),
                          ("append", "SELECT audit.append_events('[{}]'::jsonb)"), ("purge", "SELECT * FROM audit.purge_expired()"), ("setret", "SELECT audit.set_retention_years(7)")):
            ok, m = try_sql(rd, sql)
            if ok: bad["reader:" + name] = "ALLOWED"
        for name, sql in (("update", "UPDATE audit.events SET result='ALLOW'"), ("delete", "DELETE FROM audit.events"), ("truncate", "TRUNCATE audit.events"), ("head", "UPDATE audit.chain_head SET seq=0")):
            ok, m = try_sql(ow, sql)
            if ok: bad["owner:" + name] = "ALLOWED (trigger should refuse)"
        ok, rows = try_sql(rd, "SELECT count(*) FROM audit.query_events()")
        rec("M4-04", "reviewer is read-only (can query, cannot append/modify/purge); even the owner is blocked from UPDATE/DELETE/TRUNCATE by triggers", ok and not bad, bad or "reader query rows=%s" % (rows,), "reviewer role")
        # --- concurrency (single function + advisory lock => contiguous seq)
        def worker(w):
            c = conn(scratch, "oe_audit_gw", pw["gw"]); n = 0
            for i in range(25):
                c.execute("SELECT audit.append_event(%s::jsonb)", (json.dumps(ev(1000 + w * 100 + i)),)); n += 1
            c.close(); return n
        with cf.ThreadPoolExecutor(8) as ex: done = sum(ex.map(worker, range(8)))
        seqs = [r[0] for r in sa.execute("SELECT seq FROM audit.events ORDER BY seq").fetchall()]
        contiguous = seqs == list(range(1, len(seqs) + 1))
        ok, v = try_sql(rd, "SELECT * FROM audit.verify_chain()")
        rec("M4-05", "8 threads x 25 concurrent appends: seq contiguous, chain verifies", done == 200 and contiguous and ok and v[0][0], "rows=%d contiguous=%s verify=%s" % (len(seqs), contiguous, v), "hash chain, contiguous seq")
        # --- independent python verification via tool
        rc, out = run_tool(dsn_for(scratch, "oe_audit_reader", pw["reader"]), "verify")
        rec("M4-06", "audit_tool verify (independent Python re-computation) reports intact", rc == 0 and "OK" in out, out.strip()[:160], "verify tool")
        # --- tamper / delete / reorder / truncate detection (superuser bypasses triggers on a scratch copy only)
        def tamper(name, stmts):
            sa.execute("ALTER TABLE audit.events DISABLE TRIGGER USER; ALTER TABLE audit.chain_head DISABLE TRIGGER USER")
            try:
                snap = sa.execute("SELECT count(*) FROM audit.events").fetchone()[0]
                for s in stmts: sa.execute(s)
                ok, v = try_sql(rd, "SELECT * FROM audit.verify_chain()")
                rc, out = run_tool(dsn_for(scratch, "oe_audit_reader", pw["reader"]), "verify")
                return (ok and v and v[0][0] is False), (rc == 1 and "BROKEN" in out), (v, out.strip()[:100])
            finally:
                pass
        # use a fresh transaction-free approach: rebuild chain from scratch between cases using a backup copy
        sa.execute("CREATE TABLE public.bak_events AS TABLE audit.events; CREATE TABLE public.bak_head AS TABLE audit.chain_head")
        def restore():
            sa.execute("ALTER TABLE audit.events DISABLE TRIGGER USER; ALTER TABLE audit.chain_head DISABLE TRIGGER USER")
            sa.execute("DELETE FROM audit.events; INSERT INTO audit.events SELECT * FROM public.bak_events; DELETE FROM audit.chain_head; INSERT INTO audit.chain_head SELECT * FROM public.bak_head")
            sa.execute("ALTER TABLE audit.events ENABLE TRIGGER USER; ALTER TABLE audit.chain_head ENABLE TRIGGER USER")
        cases = {
            "modify": ["UPDATE audit.events SET result='DENY' WHERE seq=50"],
            "modify-patient": ["UPDATE audit.events SET patient_id=1 WHERE seq=120"],
            "delete-middle": ["DELETE FROM audit.events WHERE seq=77"],
            "reorder": ["UPDATE audit.events SET seq=-1 WHERE seq=30", "UPDATE audit.events SET seq=30 WHERE seq=31", "UPDATE audit.events SET seq=31 WHERE seq=-1"],
            "truncate-tail": ["DELETE FROM audit.events WHERE seq > 190"],
            "head-altered": ["UPDATE audit.chain_head SET hash=repeat('a',64)"],
        }
        for i, (name, stmts) in enumerate(cases.items()):
            a1, a2, info = tamper(name, stmts)
            rec("M4-07%s" % "abcdef"[i], "tamper '%s' detected by verify_chain() (DB) and by audit_tool verify (Python)" % name, a1 and a2, info, "tamper detection")
            restore()
        ok, v = try_sql(rd, "SELECT * FROM audit.verify_chain()")
        rec("M4-07g", "after restoring the snapshot the chain verifies again (test harness sanity)", ok and v[0][0], v, "")
        # --- retention / purge
        ok, m = try_sql(ow, "SELECT audit.set_retention_years(5)")
        rec("M4-08a", "retention below 6 years refused", not ok, m, "6-year retention")
        ok, m = try_sql(sa, "UPDATE audit.retention SET retention_years = 3")
        rec("M4-08b", "retention CHECK >= 6 holds even for the DB admin", not ok, m, "6-year retention")
        sa.execute("DROP TABLE public.bak_events; DROP TABLE public.bak_head")
        ok, r = try_sql(ow, "SELECT * FROM audit.purge_expired()")
        rec("M4-08c", "purge default = dry-run, nothing younger than 6 years to delete", ok and r[0][0] is True and r[0][2] == 0 and r[0][3] == 0, r, "retention tool dry-run")
        n_before = sa.execute("SELECT count(*) FROM audit.events").fetchone()[0]
        ok, m = try_sql(ow, "SELECT * FROM audit.purge_expired(false, '')")
        n_mid = sa.execute("SELECT count(*) FROM audit.events").fetchone()[0]
        rec("M4-08d", "real purge without confirmation, or with nothing expired, deletes nothing", n_before == n_mid, "before=%s after=%s %s" % (n_before, n_mid, m), "never deletes within 6 years")
        ok, m = try_sql(gw, "SELECT * FROM audit.purge_expired(false, 'PURGE-CONFIRMED')")
        ok2, m2 = try_sql(rd, "SELECT * FROM audit.purge_expired(false, 'PURGE-CONFIRMED')")
        rec("M4-08e", "only the owner may purge (gateway / reviewer refused)", not ok and not ok2, (m, m2), "owner-only purge")
        # old events (ts 2010) appended AFTER the recent ones would not be a contiguous prefix: build a second scratch chain with old prefix
        s2 = scratch + "b"
        adm.execute('CREATE DATABASE "%s" OWNER oe_audit_owner' % s2)
        adm.execute('GRANT CONNECT ON DATABASE "%s" TO oe_audit_owner, oe_audit_gw, oe_audit_reader' % s2)
        try:
            c2 = conn(s2); c2.execute(open(os.path.join(SQL, "m4_10_schema.sql")).read())
            g2 = conn(s2, "oe_audit_gw", pw["gw"]); o2 = conn(s2, "oe_audit_owner", pw["owner"]); r2 = conn(s2, "oe_audit_reader", pw["reader"])
            g2.execute("SELECT audit.append_events(%s::jsonb)", (json.dumps([ev(i, ts="2010-01-0%dT10:00:00Z" % (1 + i % 8)) for i in range(5)] + [ev(10 + i) for i in range(5)]),))
            ok, d = try_sql(o2, "SELECT * FROM audit.purge_expired(true)")
            rec("M4-08f", "dry-run counts exactly the 5 events older than 6 years (and deletes none)", ok and d[0][2] == 5 and d[0][3] == 0 and c2.execute("SELECT count(*) FROM audit.events").fetchone()[0] == 10, d, "retention tool")
            ok, m = try_sql(o2, "SELECT * FROM audit.purge_expired(false, 'PURGE-CONFIRMED')")
            left = c2.execute("SELECT count(*) FROM audit.events").fetchone()[0]
            ok3, v = try_sql(r2, "SELECT * FROM audit.verify_chain()")
            rc, out = run_tool(dsn_for(s2, "oe_audit_reader", pw["reader"]), "verify")
            # (the purge appends one AUDIT_PURGE event itself)
            rec("M4-08g", "confirmed purge removes only the >6y prefix, anchors the chain, writes an AUDIT_PURGE event; verify still OK (DB + Python)", ok and left == 6 and ok3 and v[0][0] and rc == 0, "left=%s verify=%s tool_rc=%s" % (left, v, rc), "retention + purge")
            ok, m = try_sql(o2, "DELETE FROM audit.events")
            rec("M4-08h", "after the purge, a plain DELETE by the owner is still refused", not ok, m, "append-only")
            # export filters on scratch 1
        finally:
            pass
        # --- export
        td = tempfile.mkdtemp(prefix="m4exp"); dsr = dsn_for(scratch, "oe_audit_reader", pw["reader"])
        f1 = os.path.join(td, "e1.jsonl"); f2 = os.path.join(td, "e2.csv")
        rc1, o1 = run_tool(dsr, "export", "--login", "synth_u1", "--format", "jsonl", "--out", f1)
        rc2, o2_ = run_tool(dsr, "export", "--patient-id", "9003", "--format", "csv", "--out", f2)
        rows1 = [json.loads(l) for l in open(f1)] if rc1 == 0 else []
        rows2 = list(csv.DictReader(open(f2))) if rc2 == 0 else []
        exp_u1 = sa.execute("SELECT count(*) FROM audit.events WHERE login_name='synth_u1'").fetchone()[0]
        exp_p = sa.execute("SELECT count(*) FROM audit.events WHERE patient_id=9003").fetchone()[0]
        rec("M4-09a", "export JSONL filtered by user returns exactly that user's events", rc1 == 0 and len(rows1) == exp_u1 > 0 and all(r["login_name"] == "synth_u1" for r in rows1), "n=%d expected=%d" % (len(rows1), exp_u1), "export tool")
        rec("M4-09b", "export CSV filtered by patient_id returns exactly that patient's events", rc2 == 0 and len(rows2) == exp_p > 0 and all(r["patient_id"] == "9003" for r in rows2), "n=%d expected=%d" % (len(rows2), exp_p), "export tool")
        rec("M4-09c", "exported files are chmod 600", all(stat.S_IMODE(os.stat(f).st_mode) == 0o600 for f in (f1, f2)), [oct(stat.S_IMODE(os.stat(f).st_mode)) for f in (f1, f2)], "export ePHI handling")
        rc3, o3 = run_tool(dsr, "export", "--from", "2999-01-01T00:00:00Z", "--format", "jsonl", "--out", os.path.join(td, "e3.jsonl"))
        rec("M4-09d", "export time filter works (future window -> 0 events)", rc3 == 0 and "exported 0" in o3, o3.strip()[:80], "export tool")
        n_reads = sa.execute("SELECT count(*) FROM audit.events WHERE action='AUDIT_READ' OR action ILIKE '%QUERY%'").fetchone()[0]
        rec("M4-09e", "reading the audit trail is itself audited", n_reads > 0, "audit-read events=%d" % n_reads, "reads audited")
        # --- migration of sidecar JSONL (idempotent, original hash kept)
        sys.path.insert(0, SIDECAR)
        import audit as jl
        jf = os.path.join(td, "legacy.jsonl")
        for i in range(12):
            jl.append(jf, {"event_id": str(uuid.uuid4()), "ts": "2026-12-0%dT01:00:00Z" % (1 + i % 8), "source": "UI" if i % 2 else "API", "who": {"user_id": "7", "login_name": "legacy_u", "roles": ["Results"], "lab_units": ["Biochemistry"]},
                         "path": "/api/x/%d" % i, "result": "ALLOW" if i % 3 else "DENY", "reason_code": "patient_search" if i == 4 else None, "purpose": "UNSPECIFIED"})
        dsg = dsn_for(scratch, "oe_audit_gw", pw["gw"])
        rcA, oA = run_tool(dsg, "migrate-jsonl", "--jsonl", jf); rcB, oB = run_tool(dsg, "migrate-jsonl", "--jsonl", jf)
        cnt = sa.execute("SELECT count(*), count(DISTINCT legacy_hash) FROM audit.events WHERE legacy_hash IS NOT NULL").fetchone()
        last_hash = [json.loads(l) for l in open(jf)][-1]["hash"]
        kept = sa.execute("SELECT count(*) FROM audit.events WHERE legacy_hash=%s", (last_hash,)).fetchone()[0]
        rec("M4-10", "JSONL migration: 12 events imported once; second run imports 0 (idempotent); original hash kept in legacy_hash", rcA == 0 and rcB == 0 and cnt == (12, 12) and kept == 1 and '"imported_now": 0' in oB, "%s | %s" % (oA.strip()[-90:], oB.strip()[-70:]), "JSONL migration")
        # tampered JSONL refused
        lines = open(jf).read().splitlines(); d0 = json.loads(lines[3]); d0["result"] = "ALLOW"; lines[3] = json.dumps(d0)
        jbad = os.path.join(td, "legacy_bad.jsonl"); open(jbad, "w").write("\n".join(lines) + "\n")
        rcC, oC = run_tool(dsg, "migrate-jsonl", "--jsonl", jbad)
        rec("M4-11", "a tampered JSONL chain is refused by the migration", rcC != 0, oC.strip()[-110:], "JSONL migration")
        # field coverage (plan 3.3)
        cols = {r[0] for r in sa.execute("SELECT column_name FROM information_schema.columns WHERE table_schema='audit' AND table_name='events'").fetchall()}
        need = {"event_id", "ts", "source", "action", "result", "reason_code", "user_id", "login_name", "roles", "lab_unit", "patient_id", "purpose", "client_ip", "request_id", "rows_returned", "detail", "prev_hash", "hash", "seq"}
        rec("M4-12", "every plan 3.3 field exists on audit.events", need <= cols, sorted(need - cols) or "all present", "event fields")
        for c in (gw, de, rd, ow, sa): c.close()
    finally:
        adm.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname LIKE %s AND pid <> pg_backend_pid()", (scratch + "%",))
        for d in (scratch, scratch + "b"):
            try: adm.execute('DROP DATABASE IF EXISTS "%s"' % d)
            except Exception as e: print("cleanup", d, e)
    return pw


def part_a_real(pw):
    """Read-only checks on the real oe_audit (deployed by deploy_all.sh)."""
    rd = conn("oe_audit", "oe_audit_reader", pw["reader"])
    ok, v = try_sql(rd, "SELECT * FROM audit.verify_chain()")
    rec("M4-20", "real oe_audit: chain verifies", ok and v[0][0], v, "hash chain")
    rows = rd.execute("SELECT source, action, result, count(*) FROM audit.query_events() GROUP BY 1,2,3 ORDER BY 4 DESC").fetchall()
    srcs = {r[0] for r in rows}; acts = {r[1] for r in rows}
    rec("M4-21", "real oe_audit has events from the gateway and the DE (writer sources)", {"GATEWAY", "DE"} <= srcs, sorted(srcs), "writer sources")
    rec("M4-22", "DENY events recorded (replay / RBAC / forged / out-of-scope)", any(r[2] == "DENY" for r in rows), [r for r in rows if r[2] == "DENY"][:4], "DENY audited")
    dep = rd.execute("SELECT count(*), count(patient_id) FROM audit.query_events() WHERE source='DE' AND action='DE_TEMPLATE' AND result='ALLOW'").fetchone()
    rec("M4-23", "DE audits every template/tool call (DE_TEMPLATE) and records the patient_ids it returned", dep[0] > 0 and dep[1] > 0, "DE_TEMPLATE ALLOW events=%d with patient_id=%d" % dep, "DE writer")
    pidc = rd.execute("SELECT count(*) FROM audit.query_events() WHERE patient_id IS NOT NULL").fetchone()[0]
    rec("M4-24", "real patient_id stored (D3) in at least one event", pidc > 0, "events with patient_id=%d" % pidc, "D3 ePHI")
    rep = rd.execute("SELECT count(*) FROM audit.query_events() WHERE source='REPORT' OR action='REPORT_PRINT'").fetchone()[0]
    (rec if rep else (lambda *a, **k: skip(a[0], a[1], "no ReportPrint traffic yet; run verify with acl_rpt_a (M1/M2 regression T92 does)", "REPORT writer")))("M4-25", "REPORT_PRINT events present", rep > 0, "report events=%d" % rep, "REPORT writer")
    for u in ("oe_audit_gw", "oe_audit_de"):
        c = conn("oe_audit", u, pw["gw" if u.endswith("gw") else "de"])
        ok1, _ = try_sql(c, "UPDATE audit.events SET result='ALLOW'"); ok2, _ = try_sql(c, "DELETE FROM audit.events"); ok3, _ = try_sql(c, "SELECT 1 FROM audit.events LIMIT 1")
        rec("M4-26-" + u, "%s: UPDATE/DELETE/SELECT on real audit.events refused" % u, not (ok1 or ok2 or ok3), "refused", "INSERT only")
    # no public port, role/database privileges
    adm = conn("postgres")
    pub = adm.execute("SELECT has_database_privilege('public','oe_audit','CONNECT')").fetchone()[0]
    sup = adm.execute("SELECT count(*) FROM pg_roles WHERE rolname LIKE 'oe_audit_%' AND (rolsuper OR rolcreatedb OR rolcreaterole)").fetchone()[0]
    own = adm.execute("SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname='oe_audit'").fetchone()[0]
    rec("M4-27", "oe_audit: CONNECT not public, roles have no superuser/createdb/createrole, owner is oe_audit_owner (independent of clinlims)", pub is False and sup == 0 and own == "oe_audit_owner", "public=%s privileged_roles=%s owner=%s" % (pub, sup, own), "independent DB / roles")
    rec("M4-28", "clinlims/oe_agent_* roles cannot connect to oe_audit", not any(adm.execute("SELECT has_database_privilege(%s,'oe_audit','CONNECT')", (r,)).fetchone()[0] for r in ("clinlims", "oe_agent_ro", "oe_agent_app") if adm.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (r,)).fetchone()), "no CONNECT", "separation")


def part_b(out_dir, args):
    sec = args.secrets
    # unit tests
    env = dict(os.environ, LLM_PROVIDER="mock", LLM_MODEL="mock-v1", LLM_API_KEY="", LLM_API_KEY_FILE="")
    p = subprocess.run([args.python, "-m", "pytest", "-q", "-p", "no:cacheprovider", os.path.join(REPO, "tests/digital-employee/unit/test_m3_sql_guard.py"),
                        os.path.join(REPO, "tests/digital-employee/unit/test_m3_nonce_auth.py")], capture_output=True, text=True, env=env, cwd=os.path.join(REPO, "tests/digital-employee"))
    tail = p.stdout.strip().splitlines()[-1] if p.stdout.strip() else p.stderr[-200:]
    rec("M3-U1", "pytest unit: SQL guard variants + nonce/replay/DEMO/forged-claim (96 cases)", p.returncode == 0, tail, "SQL guard, nonce, demo")
    # embedded verify_mac run (A/B isolation, replay, forged headers, DB layer ...)
    vm = os.path.join(out_dir, "verify_mac_box_%s.json" % args.version)
    cmd = [sys.executable, os.path.join(os.path.dirname(__file__), "verify_mac.py"), "--base", args.base, "--out", vm, "--docker", "sudo docker", "--secrets-file", sec,
           "--creds", args.creds, "--llm-calls", "2"]
    if args.demo_creds: cmd += ["--demo-creds", args.demo_creds]
    if args.psql: cmd += ["--psql", args.psql]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
    try:
        d = json.load(open(vm)); items = d.get("results", d.get("checks", []))
    except Exception:
        items = []; rec("M3-V0", "verify_mac.py ran", False, (p.stdout + p.stderr)[-300:], "")
    for r in items:
        RES.append({"id": "M3-" + r["id"], "title": r["title"], "result": r["result"], "evidence": str(r.get("evidence"))[:400], "req": "verify_mac"})
        print(r["result"], "M3-" + r["id"], r["title"][:80], flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", required=True); ap.add_argument("--out-dir", default=OUT_DEFAULT)
    ap.add_argument("--secrets", default=os.path.join(OUT_DEFAULT, "box_m3m4.env"))
    ap.add_argument("--creds", default="/workspace/trial-site-macmini/isolation/m1m2/test_accounts.creds")
    ap.add_argument("--demo-creds", default=""); ap.add_argument("--base", default=os.environ.get("OE_BASE", "https://127.0.0.1:18443"))
    ap.add_argument("--psql", default=""); ap.add_argument("--python", default="/workspace/m3m4-venv/bin/python")
    a = ap.parse_args()
    js = os.path.join(a.out_dir, "test_results_m3m4_%s.json" % a.version); md = js[:-5] + ".md"
    if os.path.exists(js) or os.path.exists(md): sys.exit("refusing to overwrite " + js)
    secrets = envfile(a.secrets)
    pw = part_a(secrets); part_a_real(pw); part_b(a.out_dir, a)
    c = {k: sum(1 for r in RES if r["result"] == k) for k in ("PASS", "FAIL", "SKIP")}
    json.dump({"version": a.version, "time": time.strftime("%Y-%m-%d %H:%M:%S"), "counts": c, "results": RES}, open(js, "w"), ensure_ascii=False, indent=1)
    with open(md, "w") as f:
        f.write("# M3/M4 測試結果 %s\n\nPASS %d / FAIL %d / SKIP %d（合成資料；未印出任何密碼）\n\n| ID | 結果 | 項目 | 證據 |\n|---|---|---|---|\n" % (a.version, c["PASS"], c["FAIL"], c["SKIP"]))
        for r in RES: f.write("| %s | %s | %s | %s |\n" % (r["id"], r["result"], r["title"].replace("|", "/"), str(r["evidence"]).replace("|", "/").replace("\n", " ")[:200]))
    print(json.dumps(c), js)
    sys.exit(1 if c["FAIL"] else 0)


if __name__ == "__main__":
    main()
