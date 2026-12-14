from __future__ import annotations

import copy
from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import Select, desc, select
from sqlalchemy.orm import Session

from app.core.auth import AgentUserContext
from app.core.config import get_settings
from app.core.privacy import scrub_sensitive_data
from app.db.models import AuditLog, new_uuid, utcnow
from app.privacy.disclosure_guard import AUDIT_NEUTRAL, public_tool_name, scrub_audit_text, scrub_audit_value


def record_audit_log(
    db: Session,
    *,
    user_id: str,
    login_name: str,
    user_roles: List[str],
    action_type: str,
    tier: int,
    outcome: str,
    tool_name: Optional[str] = None,
    input_summary: Optional[Dict[str, Any]] = None,
    confirmation_action_id: Optional[str] = None,
    error_code: Optional[str] = None,
    duration_ms: int = 0,
    client_ip: Optional[str] = None,
    commit: bool = True,
) -> AuditLog:
    """Append-only insert into agent_meta.audit_logs. Never updates or deletes."""
    safe_summary = scrub_sensitive_data(input_summary or {})
    entry = AuditLog(
        id=new_uuid(),
        timestamp=utcnow(),
        user_id=user_id,
        login_name=login_name,
        user_roles=list(user_roles),
        action_type=action_type,
        tier=tier,
        tool_name=tool_name,
        input_summary=safe_summary if isinstance(safe_summary, dict) else {"value": safe_summary},
        confirmation_action_id=confirmation_action_id,
        outcome=outcome,
        error_code=error_code,
        duration_ms=max(0, int(duration_ms)),
        client_ip=client_ip,
    )
    db.add(entry)
    if commit:
        db.commit()
    else:
        db.flush()
    return entry


def query_audit_logs(
    db: Session,
    user_ctx: AgentUserContext,
    *,
    filter_user_id: Optional[str] = None,
    action_type: Optional[str] = None,
    outcome: Optional[str] = None,
    from_ts: Optional[datetime] = None,
    to_ts: Optional[datetime] = None,
    limit: int = 100,
    offset: int = 0,
    settings: Any = None,
) -> List[Dict[str, Any]]:
    """Query audit logs scoped strictly by OpenELIS RBAC (FR-007.3).  Every returned entry is sanitized (sanitize_audit_entry); *settings* supplies the
    configured model ids / endpoints for that (default: get_settings())."""
    stmt: Select[tuple[AuditLog]] = select(AuditLog)

    if user_ctx.can_view_all_audit_logs():
        if filter_user_id:
            stmt = stmt.where(AuditLog.user_id == filter_user_id)
    else:
        # Non-Global Administrator users may ONLY view their own audit logs
        stmt = stmt.where(AuditLog.user_id == user_ctx.user_id)

    if action_type:
        stmt = stmt.where(AuditLog.action_type == action_type)
    if outcome:
        stmt = stmt.where(AuditLog.outcome == outcome)
    if from_ts:
        stmt = stmt.where(AuditLog.timestamp >= from_ts)
    if to_ts:
        stmt = stmt.where(AuditLog.timestamp <= to_ts)

    safe_limit = max(1, min(int(limit), 500))
    safe_offset = max(0, int(offset))
    stmt = stmt.order_by(desc(AuditLog.timestamp)).offset(safe_offset).limit(safe_limit)

    rows = db.execute(stmt).scalars().all()
    out = [serialize_audit_log(r) for r in rows]          # copies: nothing below can reach the ORM rows (the stored rows / oe_audit chain never change)
    admin = user_ctx.can_view_all_audit_logs()
    if not admin:
        for entry in out:                                   # T33-BR5-2-09: the SELF view hides internal audit fields (key id / keyed reference hash)
            entry["input_summary"] = mask_internal_audit_fields(entry.get("input_summary"))
            if str(entry.get("action_type") or "").startswith(DISCLOSURE_ACTION_PREFIX):
                # review M2: which rule / which layer / which mode stopped a reply is a hint for the next attempt ("my guess of the deployment name was right").
                # The SELF view of these rows keeps the action, the time and the outcome only; administrators still see the rule ids.
                entry["input_summary"] = {}
                entry["error_code"] = None
            entry["tool_name"] = public_tool_name(entry.get("tool_name"))     # hide-model 1212: internal tool / function names are not shown to non-administrators
    if settings is None:
        try:
            settings = get_settings()
        except Exception:  # noqa: BLE001 - the static lexicon still applies without the configured names
            settings = None
    return [sanitize_audit_entry(e, admin=admin, settings=settings) for e in out]


def sanitize_audit_entry(entry: Dict[str, Any], *, admin: bool, settings: Any = None) -> Dict[str, Any]:
    """medgemma-switch 1214 v2 (owner decision): EVERY audit view - SELF and administrator - names no provider / model / host / tailnet address.
    The administrator view keeps the llm_provider / llm_model keys (same JSON shape) with the neutral value AUDIT_NEUTRAL; the SELF view has already
    dropped them (mask_internal_audit_fields).  tool_name / error_code / input_summary strings are scrubbed token by token (scrub_audit_value).
    Read path only: returns a new dict, the stored row is never touched.  The real runtime: /internal/v1/admin/assistant/runtime (administrators)."""
    out = dict(entry)
    summary = out.get("input_summary")
    if admin:
        summary = neutralize_runtime_fields(summary)
    out["input_summary"] = scrub_audit_value(summary, settings)
    for k in ("tool_name", "error_code"):
        if isinstance(out.get(k), str):
            out[k] = scrub_audit_text(out[k], settings)
    return out


def neutralize_runtime_fields(obj: Any) -> Any:
    """Copy of *obj* (nested dict / list) with every ADMIN_ONLY_AUDIT_FIELDS value (None stays None) replaced by AUDIT_NEUTRAL - keys kept."""
    if isinstance(obj, dict):
        return {k: (AUDIT_NEUTRAL if k in ADMIN_ONLY_AUDIT_FIELDS and v is not None else neutralize_runtime_fields(v)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [neutralize_runtime_fields(v) for v in obj]
    return obj


# internal audit-correlation fields: only the Global Administrator view shows them (T33-BR5-2-09)
INTERNAL_AUDIT_FIELDS = frozenset({"key_id", "ref_hmac_sha256_16", "ref_sha256_16"})
# hide-model 1212: the model / vendor recorded with each CHAT entry is administrator-only as well.  These keys are REMOVED from the SELF view (not masked):
# a user-facing response must not even carry a field that says "there is a model name here".
# medgemma-switch 1214 v2: the administrator view keeps the keys but shows AUDIT_NEUTRAL as their value (sanitize_audit_entry).
ADMIN_ONLY_AUDIT_FIELDS = frozenset({"llm_provider", "llm_model"})
MASKED = "[hidden]"
DISCLOSURE_ACTION_PREFIX = "DISCLOSURE_"


def mask_internal_audit_fields(obj: Any) -> Any:
    """Copy of *obj* (nested dict / list) with every INTERNAL_AUDIT_FIELDS value replaced by a fixed marker (None stays None so the shape is unchanged)
    and every ADMIN_ONLY_AUDIT_FIELDS key dropped."""
    if isinstance(obj, dict):
        return {k: (MASKED if k in INTERNAL_AUDIT_FIELDS and v is not None else mask_internal_audit_fields(v)) for k, v in obj.items() if k not in ADMIN_ONLY_AUDIT_FIELDS}
    if isinstance(obj, list):
        return [mask_internal_audit_fields(v) for v in obj]
    return obj


def serialize_audit_log(row: AuditLog) -> Dict[str, Any]:
    return {
        "id": row.id,
        "timestamp": row.timestamp.isoformat() if row.timestamp else None,
        "user_id": row.user_id,
        "login_name": row.login_name,
        "user_roles": row.user_roles or [],
        "action_type": row.action_type,
        "tier": row.tier,
        "tool_name": row.tool_name,
        "input_summary": copy.deepcopy(row.input_summary) if row.input_summary else {},      # a copy: the view is never written back into the ORM row
        "confirmation_action_id": row.confirmation_action_id,
        "outcome": row.outcome,
        "error_code": row.error_code,
        "duration_ms": row.duration_ms,
        "client_ip": row.client_ip,
    }
