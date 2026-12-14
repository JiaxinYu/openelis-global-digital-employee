"""retention v2 1214: administrator view / change of the retention settings (included in the /internal/v1 router of app/api/routes.py).

  GET /internal/v1/admin/retention              effective values (guideline text, SNOMED CT text: read-only; DB backup days: source env|override,
                                                range, last changed by / at) + notes.  Audited (ADMIN_RETENTION_VIEW, empty summary).
  PUT /internal/v1/admin/retention/db-backup    {"days": <int 1-365>}  strict whole number (bool / float / string are refused: 422).
                                                Upserts agent_meta.retention_override + ONE audit row ADMIN_RETENTION_UPDATE {key, old, new}.

Same admin check as GET /admin/assistant/runtime (require_guard_admin: OE Global Administrator, never the DEMO account; everybody else 403 with
the generic RBAC message - no value, no hint).  The dependency runs before the body is validated, so a non-administrator gets 403 for any well-formed
request.  Nothing is deleted by these endpoints: the host rotation applies the value at its next run.
"""
from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, StrictInt
from sqlalchemy.orm import Session

from app.audit.service import record_audit_log
from app.core.auth import AgentUserContext
from app.core.config import Settings, get_settings
from app.core.errors import AgentError
from app.db.session import get_db
from app.guardrails.deps import require_guard_admin
from app.maintenance import backup_retention as br

router = APIRouter()          # no prefix / dependencies of its own: included into app.api.routes.router (prefix /internal/v1 + suspension gate)


class DbBackupRetentionUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    days: StrictInt = Field(ge=br.MIN_DAYS, le=br.MAX_DAYS)


@router.get("/admin/retention")
async def get_retention(
    admin: AgentUserContext = Depends(require_guard_admin),
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    view = br.retention_view(db, settings)
    record_audit_log(db, user_id=admin.user_id, login_name=admin.login_name, user_roles=admin.roles, action_type=br.VIEW_ACTION_TYPE, tier=0,
                     tool_name=br.TOOL_NAME, input_summary={}, outcome="SUCCESS", client_ip=admin.client_ip, commit=True)
    return view


@router.put("/admin/retention/db-backup")
async def put_db_backup_retention(
    body: DbBackupRetentionUpdate,
    admin: AgentUserContext = Depends(require_guard_admin),
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    try:
        res = br.set_override(db, settings, body.days, actor_user_id=admin.user_id, actor_login=admin.login_name, actor_roles=admin.roles,
                              client_ip=admin.client_ip)
    except ValueError:
        raise AgentError(code="VALIDATION_ERROR", status_code=400, message=f"days must be a whole number between {br.MIN_DAYS} and {br.MAX_DAYS}.",
                         localized_message=f"天數必須是 {br.MIN_DAYS} 到 {br.MAX_DAYS} 之間的整數。") from None
    except br.RetentionStoreError:
        raise AgentError(code="INTERNAL_ERROR", status_code=503, message="The retention setting cannot be saved right now.",
                         localized_message="目前無法儲存保存期限設定。") from None
    return {"updated": {"key": res["key"], "old": res["old"], "new": res["new"], "changed": res["changed"]}, **br.retention_view(db, settings)}
