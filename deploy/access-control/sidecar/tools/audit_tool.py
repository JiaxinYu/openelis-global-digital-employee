#!/usr/bin/env python3
"""oe_audit tooling (runs inside the access-gateway image: `docker exec <gw> python /srv/acl/tools/audit_tool.py ...`; any python3 with psycopg works).
The connection string is read from an environment variable (default AUDIT_DSN, or --dsn-env NAME) - it is never printed.

  export   --dsn-env ACL_AUDIT_READER_DSN  [--from ISO] [--to ISO] [--login L] [--patient-id N] [--format jsonl|csv] [--out FILE] [--limit N]
           Reads through audit.query_events() (so the export itself is written to the audit trail).  Role: oe_audit_reader.
  verify   --dsn-env ... [--json]     Independent re-computation of the SHA-256 chain in Python: seq contiguity, prev_hash links, hash of every row
           (canonical text from audit.canon()), tail == chain head.  Detects modified / deleted / reordered / truncated events.  exit 0 intact, 1 broken.
  retention --dsn-env ACL_AUDIT_OWNER_DSN [--years N] [--purge --confirm PURGE-CONFIRMED]
           Default is a DRY RUN (status + what would be deleted).  Only oe_audit_owner can run it; never deletes anything younger than the
           retention (>= 6 years).  A purge needs BOTH --purge and --confirm PURGE-CONFIRMED.
  migrate-jsonl --dsn-env ACL_AUDIT_DB_URL --jsonl FILE   Import the sidecar JSONL chain (idempotent: legacy_hash = original hash).  Role: oe_audit_gw.
  selftest --dsn-env ...              Append one DEPLOY_SELFTEST event (gw/de role).
"""
import argparse, csv, hashlib, json, os, sys

import psycopg

COLS = ["seq", "event_id", "ts", "source", "action", "resource", "result", "reason_code", "user_id", "login_name", "roles", "lab_unit", "patient_id",
        "sample_ref_hash", "purpose", "client_ip", "request_id", "rows_returned", "detail", "legacy_hash", "prev_hash", "hash"]
GENESIS = "0" * 64


def connect(a):
    dsn = os.environ.get(a.dsn_env, "")
    if not dsn:
        sys.exit(f"environment variable {a.dsn_env} is empty (connection string is never taken from argv)")
    return psycopg.connect(dsn.replace("postgresql+psycopg://", "postgresql://"), autocommit=True, connect_timeout=5)


def fetch_events(cur, frm=None, to=None, login=None, patient=None, limit=1000000):
    cur.execute("SELECT " + ", ".join(f"e.{c}" for c in COLS) + ", audit.canon(e) FROM audit.query_events(%s,%s,%s,%s,%s) e ORDER BY e.seq",
                (frm, to, login, patient, limit))
    return cur.fetchall()


def cmd_export(a):
    with connect(a) as c, c.cursor() as cur:
        rows = fetch_events(cur, a.from_, a.to, a.login, a.patient_id, a.limit)
    out = open(a.out, "w", encoding="utf-8", newline="") if a.out else sys.stdout
    if a.format == "csv":
        w = csv.writer(out); w.writerow(COLS)
        for r in rows:
            w.writerow([json.dumps(v, ensure_ascii=False, sort_keys=True) if isinstance(v, (dict, list)) else ("" if v is None else str(v)) for v in r[:len(COLS)]])
    else:
        for r in rows:
            out.write(json.dumps({k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in zip(COLS, r)}, ensure_ascii=False, sort_keys=True, default=str) + "\n")
    if a.out:
        out.close(); os.chmod(a.out, 0o600)
    print(f"exported {len(rows)} event(s)" + (f" to {a.out} (chmod 600; contains patient ids = ePHI)" if a.out else ""), file=sys.stderr)


def verify_rows(rows, anchor_seq, anchor_hash, head_seq, head_hash):
    prev, pseq, n = anchor_hash, anchor_seq, 0
    for r in rows:
        n += 1
        seq, prev_hash, h, canon = r[0], r[COLS.index("prev_hash")], r[COLS.index("hash")], r[len(COLS)]
        if seq != pseq + 1:
            return False, n, seq, f"BROKEN at seq={seq}: expected seq {pseq + 1} (row deleted or reordered)"
        if prev_hash != prev:
            return False, n, seq, f"BROKEN at seq={seq}: prev_hash does not match the previous row (row deleted/reordered)"
        if hashlib.sha256((prev_hash + canon).encode("utf-8")).hexdigest() != h:
            return False, n, seq, f"BROKEN at seq={seq}: hash mismatch (row modified)"
        prev, pseq = h, seq
    if head_seq != pseq or head_hash != prev:
        return False, n, pseq + 1, f"BROKEN at seq={pseq + 1}: chain head says seq={head_seq} (tail truncated or head altered)"
    return True, n, None, f"OK chain intact ({n} rows, head seq={pseq}, head={prev[:16]})"


def cmd_verify(a):
    with connect(a) as c, c.cursor() as cur:
        cur.execute("SELECT retention_years, anchor_seq, anchor_hash FROM audit.retention_status()"); _, aseq, ahash = cur.fetchone()
        cur.execute("SELECT seq, hash FROM audit.chain_head_info()"); hseq, hhash = cur.fetchone()
        rows = [r for r in fetch_events(cur) if r[0] <= hseq]   # rows appended after the head was read (incl. our own AUDIT_READ marker) are not part of this check
    ok, n, at, msg = verify_rows(rows, aseq, ahash, hseq, hhash)
    print(json.dumps({"ok": ok, "rows": n, "broken_at": at, "message": msg}) if a.json else msg)
    sys.exit(0 if ok else 1)


def cmd_retention(a):
    with connect(a) as c, c.cursor() as cur:
        if a.years:
            cur.execute("SELECT audit.set_retention_years(%s)", (a.years,))
        cur.execute("SELECT * FROM audit.retention_status()")
        print("status:", dict(zip(["retention_years", "anchor_seq", "anchor_hash", "cutoff_ts", "rows_total", "rows_expired"], cur.fetchone())))
        dry = not a.purge
        cur.execute("SELECT * FROM audit.purge_expired(%s, %s)", (dry, a.confirm or ""))
        r = cur.fetchone()
        print(("DRY-RUN: " if dry else "PURGE: ") + str(r[4]))


def map_legacy(ev):
    who = ev.get("who") or {}
    res = ev.get("result") or "ALLOW"
    if ev.get("source") == "ADMIN_CLI":
        src, action = "DB", ev.get("event") or "ADMIN_CLI"
    else:
        src = ev.get("source") if ev.get("source") in ("UI", "API", "FHIR", "DE", "REPORT", "DB", "GATEWAY") else "API"
        action = "PATIENT_SEARCH" if ev.get("reason_code") == "patient_search" else ("GATEWAY_DENY" if res in ("DENY", "WOULD_DENY") else "GATEWAY")
    # [login-audit:begin map-legacy]
    if ev.get("action") in ("LOGIN", "SESSION_SUPERSEDED", "LOGIN_LOCKOUT", "LOGIN_UNLOCK"): action = ev["action"]
    # [login-audit:end map-legacy]
    skip = {"who", "source", "result", "reason_code", "purpose", "client_ip", "request_id", "rows_returned", "event_id", "ts", "seq", "prev_hash", "hash", "path", "event"}
    detail = {k: v for k, v in ev.items() if k not in skip}
    detail.update({"migrated_from": "acl_audit_v1.jsonl", "orig_seq": ev.get("seq"), "orig_prev_hash": ev.get("prev_hash")})
    purpose = ev.get("purpose") if ev.get("purpose") in ("REGISTRATION", "RESULT_ENTRY", "VALIDATION", "REPORTING", "QA", "UNSPECIFIED") else "UNSPECIFIED"
    return {"event_id": ev.get("event_id"), "ts": ev.get("ts"), "source": src, "action": action, "resource": (ev.get("path") or "")[:200], "result": res if res in ("ALLOW", "DENY", "ERROR", "WOULD_DENY") else "ERROR",
            "reason_code": ev.get("reason_code"), "user_id": str(who.get("user_id") or ""), "login_name": who.get("login_name"), "roles": who.get("roles") or [],
            "lab_unit": ",".join(who.get("lab_units") or []), "purpose": purpose, "client_ip": ev.get("client_ip"), "request_id": ev.get("request_id"),
            "rows_returned": ev.get("rows_returned"), "detail": detail, "legacy_hash": ev.get("hash")}


def cmd_migrate(a):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    import audit as jl
    ok, n, msg = jl.verify(a.jsonl)
    print("source JSONL chain:", msg)
    if not ok and not a.force:
        sys.exit("refusing to migrate a broken JSONL chain (use --force to import anyway; the break is recorded in detail)")
    evs = [json.loads(l) for l in open(a.jsonl, encoding="utf-8") if l.strip()] if os.path.exists(a.jsonl) else []
    mapped = [map_legacy(e) for e in evs]
    new = 0
    with connect(a) as c, c.cursor() as cur:
        for i in range(0, len(mapped), 100):
            cur.execute("SELECT audit.append_events(%s::jsonb)", (json.dumps(mapped[i:i + 100], ensure_ascii=False, default=str),))
            new += cur.fetchone()[0]
    print(json.dumps({"jsonl_lines": len(evs), "imported_now": new, "already_present": len(evs) - new}))


def cmd_selftest(a):
    with connect(a) as c, c.cursor() as cur:
        cur.execute("SELECT audit.append_events(%s::jsonb)", (json.dumps([{"source": "GATEWAY", "action": "DEPLOY_SELFTEST", "result": "ALLOW", "resource": "audit_tool.selftest"}]),))
        print("appended", cur.fetchone()[0])


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    def add(name, fn):
        p = sub.add_parser(name); p.add_argument("--dsn-env", default="AUDIT_DSN"); p.set_defaults(fn=fn); return p
    p = add("export", cmd_export); p.add_argument("--from", dest="from_"); p.add_argument("--to"); p.add_argument("--login"); p.add_argument("--patient-id", type=int)
    p.add_argument("--format", choices=["jsonl", "csv"], default="jsonl"); p.add_argument("--out"); p.add_argument("--limit", type=int, default=1000000)
    p = add("verify", cmd_verify); p.add_argument("--json", action="store_true")
    p = add("retention", cmd_retention); p.add_argument("--years", type=int); p.add_argument("--purge", action="store_true"); p.add_argument("--confirm")
    p = add("migrate-jsonl", cmd_migrate); p.add_argument("--jsonl", required=True); p.add_argument("--force", action="store_true")
    add("selftest", cmd_selftest)
    a = ap.parse_args(); a.fn(a)


if __name__ == "__main__":
    main()
