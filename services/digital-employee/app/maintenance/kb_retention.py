"""kb-retention 1214: conversation content that quotes licensed local-guideline text (e.g. CLSI M100) is kept N days only.

Owner decision (2026-12-14): LOCAL_KB_CONTENT_RETENTION_DAYS (default 7).  Operator doc: docs/digital-employee/local_kb_retention_1214_v1.md.

What is purged (agent_meta.messages, assistant rows whose structured_payload has a "guideline" result, created_at strictly older than now - N days):
  * content            -> the lead line(s) before the quoted card (content[:guideline.lead_chars]) + a fixed bilingual placeholder + the citation lines;
  * structured_payload.guideline -> metadata only: status / query / count / superseded / editions / trust and per item doc_id, edition, year, status, kind,
                          table_id, page_start, page_end, citation; snippet, comments, zone, mic, disk_content, agent, organism_group, drug_class are dropped;
                          lead_chars is re-computed for the new content; purged=true, purged_at, retention_days are added;
  * any other string of the payload that repeats a quoted passage (defensive; the orchestrator does not copy card text elsewhere) is scrubbed.
What is kept: everything the follow-up turns need - orchestrator._history_text (content[:lead_chars] + KB_HISTORY_OMITTED) and
local_kb.history_citations (items[*].citation / table_id / page_start / page_end / edition) keep working on a purged row.
What is never touched: user messages, other tools' payloads (terminology, literature, analytics ...), every audit table (agent_meta.audit_logs,
guard_event, feedback_event, oe_audit).  The only audit interaction is ONE appended LOCAL_KB_RETENTION_PURGE row (counts only) per non-empty real run.

Properties: idempotent (purged rows carry purged=true and are never rewritten), keyset-paginated batches with one commit per batch (a failed batch rolls
back alone), dialect-neutral SQL (SQLite in tests, PostgreSQL JSONB in production: a NEW dict is assigned so the change is always flushed), counts only in
results / logs / audit (never content).

CLI:  python -m app.maintenance.kb_retention [--dry-run] [--days N] [--batch N] [--json]     exit 0 ok / 2 bad arguments / 1 error
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Tuple

from sqlalchemy import String, and_, cast, or_, select, text
from sqlalchemy.orm import Session

from app.core.logging import metrics_registry
from app.db.models import Message

logger = logging.getLogger(__name__)

ACTION_TYPE = "LOCAL_KB_RETENTION_PURGE"
TOOL_NAME = "kb_retention"
SYSTEM_USER = "system"
DEFAULT_DAYS = 7
DEFAULT_BATCH = 200
MAX_BATCH = 5000
MIN_DAYS, MAX_DAYS = 1, 3650

# per item: what history_citations / _allowed_sets need + provenance.  Everything else of an item is (or may be) quoted document text.
KEPT_ITEM_KEYS = ("doc_id", "edition", "year", "status", "kind", "table_id", "page_start", "page_end", "citation")
DROPPED_ITEM_KEYS = ("snippet", "comments", "zone", "mic", "disk_content", "agent", "organism_group", "drug_class", "section", "citation_name")
FRAGMENT_MIN = 16                 # quoted passages at least this long are also scrubbed from any other string of the row
REMOVED = "[removed]"
LOCK_KEY = 0x4B425254             # "KBRT": pg advisory lock id (best effort: two workers never interleave a run)

PLACEHOLDER_ZH = "［授權參考文件引文已移除］依本系統的保存規定，引用自授權參考文件的內容只保留 {days} 天，現已自動移除，下方只保留出處。如需再次查看內容，請重新提問，系統會重新查詢。"
PLACEHOLDER_EN = ("[Licensed reference text removed] Text quoted from licensed reference documents is kept for {days} days only and has been removed "
                  "automatically; only the sources are listed below. To see the content again, ask the question again and it will be looked up again.")
SOURCES_LABEL = "出處 / Sources:"


def placeholder(days: int, citations: Sequence[str] = ()) -> str:
    """The fixed text that replaces the quoted card (zh-TW + English; no model / vendor / tool words)."""
    lines = [PLACEHOLDER_ZH.format(days=int(days)), PLACEHOLDER_EN.format(days=int(days))]
    cits: List[str] = []
    for c in citations:
        if isinstance(c, str) and c.strip() and c not in cits:
            cits.append(c)
    if cits:
        lines.append(SOURCES_LABEL)
        lines += ["- " + c for c in cits[:8]]
    return "\n".join(lines)


# ====================================================================================================================== result
@dataclass
class PurgeResult:
    """Counts only (never content, never message ids)."""
    retention_days: int
    cutoff: datetime
    dry_run: bool = False
    scanned: int = 0              # assistant rows older than the cutoff with a guideline result
    purged: int = 0               # rewritten now (dry run: would be rewritten)
    already_purged: int = 0
    skipped: int = 0              # guideline result without quoted text (empty / rejected / unavailable / blocked)
    by_kind: Dict[str, int] = field(default_factory=dict)       # quoted items removed, by item kind (table_row / prose / table_note)
    batches: int = 0
    audit_written: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {"retention_days": self.retention_days, "cutoff": self.cutoff.isoformat(), "dry_run": self.dry_run, "scanned": self.scanned,
                "purged": self.purged, "already_purged": self.already_purged, "skipped": self.skipped, "by_kind": dict(sorted(self.by_kind.items())),
                "batches": self.batches, "audit_written": self.audit_written}


# ====================================================================================================================== pure rewrite
def aware(dt: Optional[datetime]) -> Optional[datetime]:
    """SQLite returns naive datetimes (stored as UTC by app.db.models.utcnow)."""
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _fragments(items: Sequence[Dict[str, Any]]) -> List[str]:
    out: List[str] = []
    for it in items:
        texts = [it.get("snippet")] + [c.get("text") if isinstance(c, dict) else c for c in (it.get("comments") or []) if isinstance(c, (dict, str))]
        for t in texts:
            if isinstance(t, str) and len(t.strip()) >= FRAGMENT_MIN and t.strip() not in out:
                out.append(t.strip())
    return sorted(out, key=len, reverse=True)


def _has_free_text(it: Dict[str, Any]) -> bool:
    for k in DROPPED_ITEM_KEYS:
        v = it.get(k)
        if isinstance(v, dict) and any(x for x in v.values()):
            return True
        if v and not isinstance(v, dict):
            return True
    return False


def _scrub_str(s: str, frags: Sequence[str]) -> str:
    for f in frags:
        if f in s:
            s = s.replace(f, REMOVED)
    return s


def _scrub_obj(obj: Any, frags: Sequence[str]) -> Any:
    """A NEW object (dict / list copies) with every quoted passage replaced."""
    if not frags:
        return obj
    if isinstance(obj, dict):
        return {k: _scrub_obj(v, frags) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_scrub_obj(v, frags) for v in obj]
    if isinstance(obj, str):
        return _scrub_str(obj, frags)
    return obj


def plan_purge(content: Any, payload: Any, days: int, now: datetime) -> Optional[Tuple[str, Dict[str, Any], Dict[str, int]]]:
    """(new content, new structured_payload, removed items by kind) for one stored assistant message, or None when it holds no quoted guideline text
    (already purged, no guideline result, an empty / rejected / unavailable / blocked lookup).  Pure: the inputs are not modified."""
    if not isinstance(payload, dict):
        return None
    g = payload.get("guideline")
    if not isinstance(g, dict) or g.get("purged") is True:
        return None
    items = [it for it in (g.get("items") or []) if isinstance(it, dict)]
    lead_chars = g.get("lead_chars")
    text_ok = isinstance(content, str)
    has_card = (text_ok and isinstance(lead_chars, int) and not isinstance(lead_chars, bool) and 0 <= lead_chars < len(content))
    if not has_card and not any(_has_free_text(it) for it in items):
        return None
    frags = _fragments(items)
    lead = content[:lead_chars].rstrip() if has_card else (content.rstrip() if text_ok else "")
    lead = _scrub_str(lead, frags)
    citations = [it["citation"] for it in items if isinstance(it.get("citation"), str)]
    new_content = (lead + "\n\n" if lead else "") + placeholder(days, citations)
    new_g: Dict[str, Any] = {
        "status": g.get("status"), "query": g.get("query"), "query_status": g.get("query_status"),
        "count": g.get("count") if isinstance(g.get("count"), int) else len(items),
        "items": [{k: it.get(k) for k in KEPT_ITEM_KEYS} for it in items],
        "superseded": bool(g.get("superseded")),
        "editions": [{k: e.get(k) for k in ("doc_id", "edition", "year", "status")} for e in (g.get("editions") or []) if isinstance(e, dict)],
        "trust": g.get("trust"),
        "lead_chars": len(lead),
        "purged": True, "purged_at": aware(now).isoformat(), "retention_days": int(days),
    }
    new_payload = {k: _scrub_obj(v, frags) for k, v in payload.items() if k != "guideline"}
    new_payload["guideline"] = new_g
    kinds: Dict[str, int] = {}
    for it in items:
        k = it.get("kind") if it.get("kind") in ("table_row", "prose", "table_note") else "other"
        kinds[k] = kinds.get(k, 0) + 1
    return new_content, new_payload, kinds


# ====================================================================================================================== purge
def retention_days(settings: Any, days: Optional[int] = None) -> int:
    d = days if days is not None else getattr(settings, "local_kb_content_retention_days", DEFAULT_DAYS)
    if isinstance(d, bool) or not isinstance(d, int) or not MIN_DAYS <= d <= MAX_DAYS:
        raise ValueError(f"retention days must be a whole number between {MIN_DAYS} and {MAX_DAYS}")
    return d


def purge_expired(db: Session, settings: Any, now: Optional[datetime] = None, dry_run: bool = False, batch: int = DEFAULT_BATCH,
                  days: Optional[int] = None) -> PurgeResult:
    """Purge the quoted guideline text of every assistant message older than the retention period (see the module doc).  Use a dedicated session:
    each batch is committed.  dry_run=True: counts only, nothing is written (no audit row either)."""
    n_days = retention_days(settings, days)
    if isinstance(batch, bool) or not isinstance(batch, int) or not 1 <= batch <= MAX_BATCH:
        raise ValueError(f"batch must be between 1 and {MAX_BATCH}")
    now = aware(now) if now is not None else datetime.now(timezone.utc)
    cutoff = now - timedelta(days=n_days)
    res = PurgeResult(retention_days=n_days, cutoff=cutoff, dry_run=dry_run)
    # prefilter: textual containment of the key works for SQLite JSON text and PostgreSQL JSONB::varchar alike (the Python check below decides)
    base = select(Message).where(Message.role == "assistant", Message.created_at < cutoff,
                                 cast(Message.structured_payload, String).like('%"guideline"%'))
    last: Optional[Tuple[Any, str]] = None
    while True:
        stmt = base
        if last is not None:
            stmt = stmt.where(or_(Message.created_at > last[0], and_(Message.created_at == last[0], Message.id > last[1])))
        rows = db.execute(stmt.order_by(Message.created_at, Message.id).limit(batch)).scalars().all()
        if not rows:
            break
        res.batches += 1
        last = (rows[-1].created_at, rows[-1].id)
        changed = 0
        try:
            for m in rows:
                sp = m.structured_payload
                g = sp.get("guideline") if isinstance(sp, dict) else None
                if not isinstance(g, dict):
                    continue
                created = aware(m.created_at)
                if created is None or not created < cutoff:            # strictly older (re-checked in Python: naive SQLite values, clock skew)
                    continue
                res.scanned += 1
                if g.get("purged") is True:
                    res.already_purged += 1
                    continue
                plan = plan_purge(m.content, sp, n_days, now)
                if plan is None:
                    res.skipped += 1
                    continue
                new_content, new_payload, kinds = plan
                res.purged += 1
                for k, v in kinds.items():
                    res.by_kind[k] = res.by_kind.get(k, 0) + v
                if not dry_run:
                    m.content = new_content
                    m.structured_payload = new_payload                  # a NEW dict: JSON / JSONB change detection always flushes it
                    changed += 1
            if changed:
                db.commit()
        except Exception:
            db.rollback()
            raise
        if len(rows) < batch:
            break
    if dry_run:
        db.rollback()                                                   # nothing pending; ends the read transaction
    elif res.purged:
        _audit(db, res)
    metrics_registry.inc("local_kb_purge_runs_total")
    if not dry_run and res.purged:
        metrics_registry.inc("local_kb_purged_total", res.purged)
    logger.info("local guideline retention purge: dry_run=%s retention_days=%d scanned=%d purged=%d already_purged=%d skipped=%d",
                dry_run, n_days, res.scanned, res.purged, res.already_purged, res.skipped)
    return res


def _audit(db: Session, res: PurgeResult) -> None:
    """ONE appended audit row per non-empty real run (counts only).  Existing audit rows are never read for writing, updated or deleted."""
    from app.audit.service import record_audit_log
    record_audit_log(
        db, user_id=SYSTEM_USER, login_name=SYSTEM_USER, user_roles=[], action_type=ACTION_TYPE, tier=0, tool_name=TOOL_NAME,
        input_summary={"retention_days": res.retention_days, "cutoff_epoch": int(res.cutoff.timestamp()), "scanned": res.scanned, "purged": res.purged,
                       "already_purged": res.already_purged, "skipped": res.skipped, "by_kind": dict(sorted(res.by_kind.items())), "batches": res.batches},
        outcome="SUCCESS", duration_ms=0, client_ip=None, commit=True)
    res.audit_written = True


# ====================================================================================================================== run guard + scheduler
_PROCESS_LOCK = threading.Lock()


@contextmanager
def run_guard(engine: Any = None) -> Iterator[bool]:
    """True when this caller may run a purge now: one run per process, and on PostgreSQL one per database (session advisory lock on a dedicated
    connection, released afterwards).  Best effort: a run that cannot get the lock is skipped (the next interval tries again); idempotency covers the rest."""
    if not _PROCESS_LOCK.acquire(blocking=False):
        yield False
        return
    conn = None
    got = True
    try:
        if engine is not None and getattr(getattr(engine, "dialect", None), "name", "") == "postgresql":
            try:
                conn = engine.connect()
                got = bool(conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": LOCK_KEY}).scalar())
            except Exception as exc:  # noqa: BLE001 - no lock available -> skip this run rather than risk interleaving
                logger.warning("retention purge lock unavailable (%s)", type(exc).__name__)
                got = False
        yield got
    finally:
        if conn is not None:
            try:
                if got:
                    conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": LOCK_KEY})
                conn.rollback()
            except Exception:  # noqa: BLE001 - never return a connection that may still hold the lock
                conn.invalidate()
            conn.close()
        _PROCESS_LOCK.release()


def run_once(session_factory: Callable[[], Session], settings: Any, engine: Any = None, now: Optional[datetime] = None, dry_run: bool = False,
             batch: int = DEFAULT_BATCH, days: Optional[int] = None) -> Optional[PurgeResult]:
    """One guarded run on a fresh session.  None = another run holds the lock."""
    with run_guard(engine) as ok:
        if not ok:
            metrics_registry.inc("local_kb_purge_lock_skipped_total")
            return None
        db = session_factory()
        try:
            return purge_expired(db, settings, now=now, dry_run=dry_run, batch=batch, days=days)
        finally:
            db.close()


class RetentionPurger:
    """Background thread: first run after `initial_delay_s`, then every LOCAL_KB_PURGE_INTERVAL_MINUTES.  Independent of ENABLE_SCHEDULER and
    LOCAL_KB_ENABLED (only LOCAL_KB_PURGE_ENABLED=false switches it off).  A failed run is logged by exception type only (SQL errors may carry row
    values) and counted; the thread keeps going."""

    def __init__(self, settings: Any, session_factory: Callable[[], Session], engine: Any = None, *, initial_delay_s: float = 30.0,
                 interval_s: Optional[float] = None, clock: Optional[Callable[[], datetime]] = None) -> None:
        self.settings = settings
        self.session_factory = session_factory
        self.engine = engine
        self.initial_delay_s = max(0.0, float(initial_delay_s))
        minutes = int(getattr(settings, "local_kb_purge_interval_minutes", 60) or 60)
        self.interval_s = float(interval_s) if interval_s is not None else max(5, minutes) * 60.0
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.runs = 0
        self.errors = 0
        self.last_result: Optional[PurgeResult] = None
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    @property
    def enabled(self) -> bool:
        return getattr(self.settings, "local_kb_purge_enabled", True) is not False

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> bool:
        if not self.enabled:
            logger.warning("LOCAL_KB_PURGE_ENABLED=false: quoted local-guideline text in conversations is NOT purged after the retention period")
            return False
        if self.running:
            return True
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="kb-retention-purger", daemon=True)
        self._thread.start()
        return True

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        t = self._thread
        if t is not None and t is not threading.current_thread():
            t.join(timeout)
        self._thread = None

    def run_once(self) -> Optional[PurgeResult]:
        try:
            res = run_once(self.session_factory, self.settings, self.engine, now=self.clock())
        except Exception as exc:  # noqa: BLE001
            self.errors += 1
            metrics_registry.inc("local_kb_purge_errors_total")
            logger.error("local guideline retention purge failed (%s)", type(exc).__name__)
            return None
        self.runs += 1
        if res is not None:
            self.last_result = res
        return res

    def _loop(self) -> None:
        if self._stop.wait(self.initial_delay_s):
            return
        while not self._stop.is_set():
            self.run_once()
            if self._stop.wait(self.interval_s):
                return


# ====================================================================================================================== CLI
def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m app.maintenance.kb_retention",
                                description="Purge quoted local-guideline text from conversations older than the retention period (counts only are printed).")
    p.add_argument("--dry-run", action="store_true", help="count only, change nothing")
    p.add_argument("--days", type=int, default=None, help=f"retention days ({MIN_DAYS}-{MAX_DAYS}); default LOCAL_KB_CONTENT_RETENTION_DAYS")
    p.add_argument("--batch", type=int, default=DEFAULT_BATCH, help=f"rows per batch / commit (1-{MAX_BATCH})")
    p.add_argument("--json", action="store_true", help="print the counts as JSON")
    return p


def main(argv: Optional[Sequence[str]] = None, settings: Any = None) -> int:
    try:
        args = _parser().parse_args(list(argv) if argv is not None else None)
    except SystemExit as exc:                                   # argparse: 2 = bad arguments, 0 = --help
        return int(exc.code or 0) if isinstance(exc.code, int) else 2
    if args.days is not None and not MIN_DAYS <= args.days <= MAX_DAYS:
        print(f"kb-retention: --days must be between {MIN_DAYS} and {MAX_DAYS}", file=sys.stderr)
        return 2
    if not 1 <= args.batch <= MAX_BATCH:
        print(f"kb-retention: --batch must be between 1 and {MAX_BATCH}", file=sys.stderr)
        return 2
    if settings is None:
        try:
            from app.core.config import Settings
            settings = Settings()
        except Exception as exc:  # noqa: BLE001 - pydantic ValidationError: field names + messages only (never the input values)
            errs = getattr(exc, "errors", None)
            where = ", ".join(".".join(str(x) for x in e.get("loc", ())) for e in errs()) if callable(errs) else type(exc).__name__
            print(f"kb-retention: configuration error ({where})", file=sys.stderr)
            return 1
    db_manager = None
    try:
        from app.db.session import DatabaseManager
        db_manager = DatabaseManager(settings)
        res = run_once(db_manager.create_session, settings, db_manager.agent_engine, dry_run=args.dry_run, batch=args.batch, days=args.days)
    except Exception as exc:  # noqa: BLE001
        print(f"kb-retention: error ({type(exc).__name__})", file=sys.stderr)
        return 1
    finally:
        if db_manager is not None:
            try:
                db_manager.dispose()
            except Exception:  # noqa: BLE001
                pass
    if res is None:
        print("kb-retention: another purge is running; nothing done", file=sys.stderr)
        return 1
    d = res.to_dict()
    if args.json:
        print(json.dumps(d, sort_keys=True))
    else:
        print("kb-retention: " + " ".join(f"{k}={v}" for k, v in d.items() if k != "by_kind") + " by_kind=" + json.dumps(d["by_kind"], sort_keys=True))
    return 0


if __name__ == "__main__":                                     # pragma: no cover
    logging.basicConfig(level=logging.WARNING)
    sys.exit(main())
