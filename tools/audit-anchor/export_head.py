#!/usr/bin/env python3
"""Read-only export of the oe_audit hash-chain head for EXTERNAL anchoring (fix1 P-13).

Why: audit.verify_chain() proves the chain is internally consistent, but a privileged actor who deletes the newest rows (or recomputes every hash from a
tampered row onwards) still gets "OK".  Only a head hash (and row count) that was copied OUTSIDE the database can reveal that.  Store the printed JSON
somewhere the database owner cannot edit (a ticket, a signed e-mail, a git commit on another host, a WORM bucket), then compare later:
    python3 tools/audit-anchor/export_head.py --psql "<psql cmd>" --compare <earlier_head.json>
  -> exit 0: the old head is still in the chain at the same position with the same hash (the chain only grew); exit 1: tampered / truncated; exit 2: usage / connection error.

It only runs SELECTs (no DDL / DML, no secrets are read or printed).  The psql command is supplied by the operator, e.g.
    --psql "sudo -n docker exec -i oe-full-db.openelis.org-1 psql -X -U admin"
Output file names must carry a version and are never overwritten: --out head_v1.json  (refuses an existing file).
"""
from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
from datetime import datetime, timezone

SQL_VERIFY = "select ok, message from audit.verify_chain();"
SQL_COUNT = "select count(*) from audit.events;"
SQL_HEAD = "select seq, hash, to_char(ts at time zone 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"Z\"') from audit.events order by seq desc limit 1;"
SQL_AT = "select hash from audit.events where seq = {seq};"


def _psql(cmd: list, sql: str, db: str) -> list:
    p = subprocess.run(cmd + ["-d", db, "-At", "-F", "|", "-v", "ON_ERROR_STOP=1", "-c", sql], capture_output=True, text=True, timeout=120)
    if p.returncode != 0:
        raise RuntimeError("psql failed (exit %d)" % p.returncode)     # stderr is not echoed: it may contain connection details
    return [ln for ln in p.stdout.splitlines() if ln.strip()]


def export_head(cmd: list, db: str = "oe_audit") -> dict:
    ok_row = _psql(cmd, SQL_VERIFY, db)[0].split("|", 1)
    count = int(_psql(cmd, SQL_COUNT, db)[0])
    head = _psql(cmd, SQL_HEAD, db)
    seq, h, ts = head[0].split("|") if head else (None, None, None)
    return {"schema": "oe-audit-head/1", "exported_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "verify_chain_ok": ok_row[0].strip().lower() in ("t", "true", "1"), "verify_chain_message": (ok_row[1] if len(ok_row) > 1 else "").strip(),
            "row_count": count, "head_seq": int(seq) if seq is not None else None, "head_hash": h, "head_ts": ts}


def compare(cmd: list, old: dict, db: str = "oe_audit") -> tuple:
    """(ok, reason).  The old head must still exist at the same seq with the same hash, and the chain must verify."""
    now = export_head(cmd, db)
    if not now["verify_chain_ok"]:
        return False, "verify_chain reports a broken chain: " + now["verify_chain_message"]
    if old.get("head_seq") is None:
        return True, "earlier export had an empty chain"
    if now["row_count"] < old["row_count"] or (now["head_seq"] or 0) < old["head_seq"]:
        return False, "chain is SHORTER than at the earlier export (rows removed)"
    rows = _psql(cmd, SQL_AT.format(seq=int(old["head_seq"])), db)
    if not rows:
        return False, "the earlier head row no longer exists"
    if rows[0].strip() != old["head_hash"]:
        return False, "hash at the earlier head position changed (chain rewritten)"
    return True, "earlier head is intact; chain grew by %d row(s)" % (now["row_count"] - old["row_count"])


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--psql", required=True, help='psql command incl. connection, e.g. "sudo -n docker exec -i <db-container> psql -X -U admin"')
    ap.add_argument("--db", default="oe_audit")
    ap.add_argument("--out", help="write the JSON here (name must contain a version, e.g. head_v1.json; an existing file is never overwritten)")
    ap.add_argument("--compare", help="earlier head JSON: verify it is still part of the chain")
    a = ap.parse_args(argv)
    cmd = shlex.split(a.psql)
    try:
        if a.compare:
            with open(a.compare, encoding="utf-8") as fh:
                ok, why = compare(cmd, json.load(fh), a.db)
            print(("OK: " if ok else "TAMPERED: ") + why)
            return 0 if ok else 1
        head = export_head(cmd, a.db)
    except (RuntimeError, OSError, ValueError, IndexError, subprocess.TimeoutExpired) as e:
        print("error:", type(e).__name__, str(e)[:120], file=sys.stderr)
        return 2
    text = json.dumps(head, indent=2, sort_keys=True)
    if a.out:
        if os.path.exists(a.out):
            print("error: refusing to overwrite", a.out, file=sys.stderr)
            return 2
        with open(a.out, "x", encoding="utf-8") as fh:
            fh.write(text + "\n")
    print(text)
    return 0 if head["verify_chain_ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
