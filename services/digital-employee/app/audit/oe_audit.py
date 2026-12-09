"""M4: Digital Employee -> audit database `oe_audit` (separate DB, role oe_audit_de = EXECUTE audit.append_events only: no table privilege,
no UPDATE/DELETE/TRUNCATE).  The database computes seq / prev_hash / hash (SHA-256 chain, serialised by an advisory lock).

Fail mode (plan D4): POC = fail-open - on a DB error the events are appended to a local 0600 spool file and re-sent with the next write;
OE_AUDIT_FAIL_CLOSED=true makes the caller get 503 instead (use before real ePHI).  Never logs result values, passwords, cookies or tokens.
"""
from __future__ import annotations

import json
import logging
import os
import threading
from typing import Any, Dict, Iterable, List, Optional, Sequence

from sqlalchemy import create_engine, text

from app.core.config import Settings
from app.core.errors import AgentError

logger = logging.getLogger(__name__)

PURPOSE_BY_TEMPLATE = {
    "REPORT_LAB_VOLUME": "REPORTING", "REPORT_TAT_SUMMARY": "REPORTING", "REPORT_PENDING_VALIDATION": "REPORTING",
    "MONITOR_OVERDUE_TESTS": "QA", "MONITOR_ABNORMAL_RESULTS": "QA", "MONITOR_OPEN_NONCONFORMITIES": "QA",
}


class OeAuditWriter:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.spool = settings.oe_audit_spool_file
        self._lock = threading.Lock()
        url = (settings.oe_audit_database_url or "").strip()
        if url.startswith("postgresql://"):
            url = "postgresql+psycopg://" + url[len("postgresql://"):]
        self.engine = create_engine(url, pool_pre_ping=True, pool_size=3, max_overflow=2) if url else None

    @property
    def enabled(self) -> bool:
        return self.engine is not None

    # ------------------------------------------------------------------ low level
    def _send(self, events: Sequence[Dict[str, Any]]) -> None:
        with self.engine.begin() as conn:          # type: ignore[union-attr]
            conn.execute(text("SELECT audit.append_events(CAST(:p AS jsonb))"), {"p": json.dumps(list(events), ensure_ascii=False, default=str)})

    def _flush_spool(self) -> None:
        if not self.spool or not os.path.exists(self.spool) or os.path.getsize(self.spool) == 0:
            return
        with open(self.spool, "r", encoding="utf-8") as f:
            pending = [json.loads(ln) for ln in f if ln.strip()]
        for i in range(0, len(pending), 200):
            self._send(pending[i:i + 200])
        os.truncate(self.spool, 0)

    def _spool(self, events: Iterable[Dict[str, Any]]) -> None:
        if not self.spool:
            return
        fd = os.open(self.spool, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as f:
            for e in events:
                f.write(json.dumps(e, ensure_ascii=False, default=str) + "\n")

    def emit(self, events: List[Dict[str, Any]]) -> bool:
        """True = stored in oe_audit; False = disabled or spooled (fail-open).  Raises AgentError(503) only with OE_AUDIT_FAIL_CLOSED."""
        if not events or not self.enabled:
            return False
        with self._lock:
            try:
                self._flush_spool()
                self._send(events)
                return True
            except Exception as exc:                     # noqa: BLE001
                logger.warning("oe_audit write failed (%s); spooled", type(exc).__name__)
                try:
                    self._spool(events)
                except Exception:                        # noqa: BLE001
                    logger.error("oe_audit spool write failed")
                if self.settings.oe_audit_fail_closed:
                    raise AgentError(code="AUDIT_UNAVAILABLE", status_code=503, message="Audit store unavailable (fail-closed).",
                                     localized_message="稽核庫無法寫入（fail-closed），已拒絕此請求。")
                return False

    # ------------------------------------------------------------------ helpers
    def event(self, user_ctx: Any, *, action: str, resource: str = "", result: str = "ALLOW", reason_code: str = "",
              rows: Optional[int] = None, patient_id: Optional[int] = None, purpose: str = "UNSPECIFIED",
              detail: Optional[Dict[str, Any]] = None, request_id: Optional[str] = None, source: str = "DE") -> Dict[str, Any]:
        roles = sorted({str(r) for r in (getattr(user_ctx, "roles", None) or [])})
        lab = "ALL" if getattr(user_ctx, "scope_all", False) else ",".join(sorted(getattr(user_ctx, "lab_units", None) or []))
        return {
            "source": source, "action": action, "resource": resource[:200], "result": result, "reason_code": reason_code[:100],
            "user_id": str(getattr(user_ctx, "user_id", "") or ""), "login_name": str(getattr(user_ctx, "login_name", "") or ""),
            "roles": roles, "lab_unit": lab[:200], "patient_id": patient_id, "purpose": purpose,
            "client_ip": str(getattr(user_ctx, "client_ip", "") or ""), "request_id": request_id or "",
            "rows_returned": rows, "detail": detail or {},
        }

    def record(self, user_ctx: Any, *, action: str, resource: str = "", result: str = "ALLOW", reason_code: str = "",
               rows: Optional[int] = None, patient_ids: Sequence[int] = (), purpose: str = "UNSPECIFIED",
               detail: Optional[Dict[str, Any]] = None, request_id: Optional[str] = None) -> bool:
        """One summary event + one event per distinct patient touched (capped; the cap is recorded in the summary)."""
        if not self.enabled:
            return False
        pids = sorted({int(p) for p in patient_ids if p is not None})
        cap = max(0, int(self.settings.oe_audit_max_patient_events))
        d = dict(detail or {})
        d["patients_touched"] = len(pids)
        if len(pids) > cap:
            d["patient_events_truncated"] = True
        evs = [self.event(user_ctx, action=action, resource=resource, result=result, reason_code=reason_code, rows=rows, purpose=purpose,
                          detail=d, request_id=request_id)]
        for p in pids[:cap]:
            evs.append(self.event(user_ctx, action=action, resource=resource, result=result, reason_code=reason_code, rows=None, patient_id=p,
                                  purpose=purpose, detail={"summary_request": request_id or ""}, request_id=request_id))
        return self.emit(evs)

    def dispose(self) -> None:
        if self.engine is not None:
            self.engine.dispose()


_writer: Optional[OeAuditWriter] = None


def init_oe_audit(settings: Settings) -> OeAuditWriter:
    global _writer
    _writer = OeAuditWriter(settings)
    return _writer


def get_oe_audit() -> Optional[OeAuditWriter]:
    return _writer
