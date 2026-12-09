"""M4: gateway -> audit database `oe_audit` (separate database; role oe_audit_gw = EXECUTE audit.append_events only).

Events are queued and written by one background thread (batch, retry with back-off).  The local JSONL chain (audit.py) stays the always-on
fallback: a DB outage never blocks or fails a request (plan D4, POC = fail-open) and every JSONL event carries `hash`, which the DB stores as
`legacy_hash`, so tools/audit_migrate.py can back-fill anything the DB missed, idempotently.
Patient ids are written to the DB only (it is the ePHI store, plan D3); the JSONL gets pseudonymous hashes.  Nothing secret is logged."""
import json, os, queue, sys, threading, time

import psycopg

DSN = os.environ.get("ACL_AUDIT_DB_URL", "")
_q = queue.Queue(maxsize=int(os.environ.get("ACL_AUDIT_DB_QUEUE", "20000")))
stats = {"queued": 0, "written": 0, "failed_batches": 0, "dropped": 0}
_started = False


def enabled():
    return bool(DSN)


def submit(ev):
    """ev: dict with the oe_audit event keys.  Never raises, never blocks."""
    if not DSN:
        return
    try:
        _q.put_nowait(ev); stats["queued"] += 1
    except queue.Full:
        stats["dropped"] += 1       # still in the JSONL; tools/audit_migrate.py back-fills


def _worker():
    conn, backoff = None, 1.0
    while True:
        batch = [_q.get()]
        while len(batch) < 100:
            try: batch.append(_q.get_nowait())
            except queue.Empty: break
        while True:
            try:
                if conn is None or conn.closed:
                    conn = psycopg.connect(DSN, autocommit=True, connect_timeout=3)
                with conn.cursor() as cur:
                    cur.execute("SELECT audit.append_events(%s::jsonb)", (json.dumps(batch, ensure_ascii=False, default=str),))
                stats["written"] += len(batch); backoff = 1.0
                break
            except Exception as e:      # noqa: BLE001  (never print DSN / secrets)
                stats["failed_batches"] += 1
                print("audit-db write failed:", type(e).__name__, str(e)[:120], file=sys.stderr, flush=True)
                try:
                    if conn: conn.close()
                except Exception: pass
                conn = None
                time.sleep(backoff); backoff = min(backoff * 2, 30.0)


def start():
    global _started
    if DSN and not _started:
        _started = True
        threading.Thread(target=_worker, name="audit-db", daemon=True).start()


def flush(timeout=5.0):
    """Test helper: wait until the queue is drained (and the last batch written)."""
    t0 = time.time()
    while time.time() - t0 < timeout:
        if _q.empty() and stats["written"] >= stats["queued"] - stats["dropped"]:
            return True
        time.sleep(0.05)
    return False
