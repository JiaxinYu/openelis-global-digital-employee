#!/usr/bin/env python3
"""Read-only verifier for agent_meta.feedback_event hash chain.

Usage:  python -I tools/verify_chain.py --db <postgres-url> [--from-seq N]
        (or set VERIFY_DATABASE_URL; the URL is never printed)
Output: "OK" or "BROKEN at seq=N" (first inconsistent event). Exit code 0 / 1 (2 = usage/connection error).

Self-contained on purpose (works under ``python -I``) and independent of the writer:
hash = SHA-256( canonical_json(row without hash/seq) || prev_hash ),
canonical_json = json.dumps(sort_keys=True, separators=(",", ":"), ensure_ascii=False).
Anchors (plan_v2 §3.4) are not implemented in Phase 0.
"""
import argparse
import hashlib
import json
import os
import sys
from datetime import datetime, timezone

GENESIS = "0" * 64
FIELDS = (
    "event_id", "task_id", "suggestion_id", "subject_ref", "occurred_at", "kind", "actor_type",
    "actor_user_id", "actor_roles", "suggestion_hash", "rule_id", "rule_version", "breakpoint_version",
    "model_provider", "model_name", "model_version", "prompt_id", "routing_version", "decision",
    "reason_code", "free_text", "final_content_hash", "diff", "latency_ms_from_open", "oe_ref", "prev_hash",
)


def _norm(row):
    out = {}
    for f in FIELDS:
        v = row[f]
        if isinstance(v, datetime):
            if v.tzinfo is None:
                v = v.replace(tzinfo=timezone.utc)
            v = v.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        elif v is not None and f in ("event_id", "task_id", "suggestion_id"):
            v = str(v)
        out[f] = v
    return out


def expected_hash(row):
    n = _norm(row)
    canon = json.dumps(n, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256((canon + str(n["prev_hash"])).encode("utf-8")).hexdigest()


def verify_rows(rows, prev_hash=GENESIS, check_first_link=True):
    """rows: iterable of mappings ordered by seq. Returns None if OK, else the seq of the first bad row."""
    first = True
    for row in rows:
        if not (first and not check_first_link):
            if row["prev_hash"] != prev_hash:
                return row["seq"]
        if expected_hash(row) != row["hash"]:
            return row["seq"]
        prev_hash = row["hash"]
        first = False
    return None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", default=os.environ.get("VERIFY_DATABASE_URL"))
    ap.add_argument("--from-seq", type=int, default=1)
    a = ap.parse_args(argv)
    if not a.db:
        print("ERROR: --db or VERIFY_DATABASE_URL required", file=sys.stderr)
        return 2
    try:
        import psycopg
        from psycopg.rows import dict_row

        conninfo = a.db.replace("postgresql+psycopg://", "postgresql://")
        with psycopg.connect(conninfo, row_factory=dict_row, autocommit=True) as conn:
            conn.execute("SET default_transaction_read_only = on")
            prev = GENESIS
            check_first = True
            if a.from_seq > 1:
                p = conn.execute("SELECT hash FROM agent_meta.feedback_event WHERE seq < %s ORDER BY seq DESC LIMIT 1",
                                 (a.from_seq,)).fetchone()
                prev, check_first = (p["hash"], True) if p else (GENESIS, False)
            cols = ", ".join(("seq",) + FIELDS + ("hash",))
            rows = conn.execute(f"SELECT {cols} FROM agent_meta.feedback_event WHERE seq >= %s ORDER BY seq",
                                (a.from_seq,)).fetchall()
    except Exception as exc:  # never echo connection details
        print(f"ERROR: cannot read feedback_event ({type(exc).__name__})", file=sys.stderr)
        return 2
    bad = verify_rows(rows, prev, check_first)
    if bad is None:
        print("OK")
        return 0
    print(f"BROKEN at seq={bad}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
