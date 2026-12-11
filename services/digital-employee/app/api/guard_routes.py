"""Guard admin API + status endpoints (new file).

  /internal/v1/admin/guard/...   (reached through the bridge as /api/OpenELIS-Global/rest/digital-employee/admin/guard/...; OE administrators only)
  /internal/v1/guard/me          own status (also for suspended users: this router has no suspension gate)
  /internal/guard/status         machine endpoint for the access-gateway sidecar / bridge (header X-Guard-Token; NOT reachable through the bridge prefix /internal/v1)
"""
from __future__ import annotations

import hmac
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Header, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.auth import AgentUserContext, get_current_user
from app.core.config import Settings, get_settings
from app.core.errors import AgentError
from app.db.session import get_db
from app.guardrails.deps import get_store, require_guard_admin
from app.guardrails.policy import suspended_message
from app.guardrails.store import GuardStore

def judge_info(settings: Settings) -> Dict[str, Any]:
    """Judge switch + cumulative in-memory counters (per process).  Does not import the judge client."""
    from app.guardrails.grayzone import JUDGE_STATS
    on = bool(settings.guard_llm_judge)
    return {"enabled": on, "active": on and settings.llm_provider == "azure_openai", "model": (settings.guard_llm_judge_model or settings.llm_model) if on else "", "counters": JUDGE_STATS.snapshot()}


router = APIRouter(prefix="/internal/v1")
machine_router = APIRouter(prefix="/internal/guard")


class LoginBody(BaseModel):
    login: str = Field(..., min_length=1, max_length=128)
    reset: bool = False
    reason: str = Field(default="", max_length=200)


class ClearBody(BaseModel):
    ids: Optional[List[int]] = None


class ExpireBody(BaseModel):
    login: str = Field(..., min_length=1, max_length=128)
    seconds: int = Field(default=5, ge=1, le=3600)


@router.get("/guard/me")
async def guard_me(user_ctx: AgentUserContext = Depends(get_current_user), db: Session = Depends(get_db), store: GuardStore = Depends(get_store)) -> Dict[str, Any]:
    return store.status(db, user_ctx.login_name)


@router.get("/admin/guard/alerts")
async def alerts(include_cleared: bool = False, limit: int = Query(200, ge=1, le=500), admin: AgentUserContext = Depends(require_guard_admin),
                 db: Session = Depends(get_db), store: GuardStore = Depends(get_store)) -> Dict[str, Any]:
    items = store.list_alerts(db, include_cleared=include_cleared, limit=limit)
    return {"alerts": items, "count": len(items)}


@router.get("/admin/guard/suspensions")
async def suspensions(active_only: bool = False, admin: AgentUserContext = Depends(require_guard_admin), db: Session = Depends(get_db),
                      store: GuardStore = Depends(get_store)) -> Dict[str, Any]:
    items = store.list_suspensions(db, active_only=active_only)
    return {"suspensions": items, "count": len(items)}


@router.get("/admin/guard/judge")
async def judge_status(admin: AgentUserContext = Depends(require_guard_admin), settings: Settings = Depends(get_settings)) -> Dict[str, Any]:
    return judge_info(settings)


@router.post("/admin/guard/unsuspend")
async def unsuspend(body: LoginBody, admin: AgentUserContext = Depends(require_guard_admin), db: Session = Depends(get_db), store: GuardStore = Depends(get_store)):
    return store.unsuspend(db, admin, body.login, reset=body.reset, reason=body.reason)


@router.post("/admin/guard/reset")
async def reset(body: LoginBody, admin: AgentUserContext = Depends(require_guard_admin), db: Session = Depends(get_db), store: GuardStore = Depends(get_store)):
    return store.reset_count(db, admin, body.login, reason=body.reason)


@router.post("/admin/guard/demo/unlock")
async def demo_unlock(admin: AgentUserContext = Depends(require_guard_admin), db: Session = Depends(get_db), store: GuardStore = Depends(get_store)):
    return store.unlock_demo(db, admin)


def _gateway_call(settings: Settings, method: str, path: str, body: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """OWC1-03: ask the access gateway (machine endpoint, guard token) about login lockouts.  Failure -> 503, never a silent success."""
    import httpx
    base = (settings.acl_gateway_url or "").rstrip("/")
    tok = settings.guard_status_token
    if not base or not tok:
        raise AgentError(code="DATA_UNAVAILABLE", status_code=503, message="Login lockout administration is not configured (ACL_GATEWAY_URL).", localized_message="未設定登入鎖定管理（ACL_GATEWAY_URL）。")
    try:
        r = httpx.request(method, base + path, json=body, headers={"X-Guard-Token": tok}, timeout=5.0)
        doc = r.json()
    except Exception:                                                  # noqa: BLE001
        raise AgentError(code="DATA_UNAVAILABLE", status_code=503, message="The access gateway is not reachable.", localized_message="無法連線至存取閘道。")
    if r.status_code != 200:
        raise AgentError(code="DATA_UNAVAILABLE", status_code=503, message="The access gateway refused the request.", localized_message="存取閘道拒絕此請求。")
    return doc


@router.get("/admin/guard/lockouts")
async def lockouts(admin: AgentUserContext = Depends(require_guard_admin), settings: Settings = Depends(get_settings)) -> Dict[str, Any]:
    return _gateway_call(settings, "GET", "/_acl/lockout/list")


@router.post("/admin/guard/lockouts/unlock")
async def unlock_lockout(body: LoginBody, admin: AgentUserContext = Depends(require_guard_admin), db: Session = Depends(get_db), settings: Settings = Depends(get_settings),
                         store: GuardStore = Depends(get_store)) -> Dict[str, Any]:
    """Another administrator lifts a login lockout at once (the locked account itself can not).  Audited in the guard event chain and in the gateway audit."""
    doc = _gateway_call(settings, "POST", "/_acl/lockout/unlock", {"login": body.login, "by": admin.login_name})
    store._event(db, "login_unlock", body.login, admin.login_name, {"was_locked": bool(doc.get("was_locked")), "reason": body.reason[:200]}, admin)
    db.commit()
    return {"login": body.login, "was_locked": bool(doc.get("was_locked"))}


@router.post("/admin/guard/alerts/clear")
async def clear_alerts(body: ClearBody, admin: AgentUserContext = Depends(require_guard_admin), db: Session = Depends(get_db), store: GuardStore = Depends(get_store)):
    return store.clear_alerts(db, admin, body.ids)


@router.post("/admin/guard/test/expire")
async def test_expire(body: ExpireBody, admin: AgentUserContext = Depends(require_guard_admin), db: Session = Depends(get_db), store: GuardStore = Depends(get_store)):
    return store.test_expire(db, admin, body.login, body.seconds)


@router.get("/admin/guard/events/verify")
async def verify(admin: AgentUserContext = Depends(require_guard_admin), db: Session = Depends(get_db), store: GuardStore = Depends(get_store)):
    return store.verify_chain(db)


@machine_router.get("/status")
async def machine_status(login: str = Query(..., min_length=1, max_length=128), x_guard_token: str = Header(default=""), db: Session = Depends(get_db),
                         settings: Settings = Depends(get_settings), store: GuardStore = Depends(get_store)) -> Dict[str, Any]:
    tok = settings.guard_status_token
    if not tok or not hmac.compare_digest(x_guard_token.encode(), tok.encode()):
        raise AgentError(code="UNAUTHORIZED", status_code=401, message="Invalid guard token.", localized_message="防護狀態查詢憑證無效。")
    if "\x00" in login:                                     # T33-B2-07: PostgreSQL text cannot hold U+0000 -> 422 instead of an unhandled DataError (HTTP 500)
        raise AgentError(code="VALIDATION_ERROR", status_code=422, message="Invalid login.", localized_message="登入名稱格式不正確。")
    st = store.status(db, login)
    st["judge"] = judge_info(settings)
    if st["suspended"]:
        from datetime import datetime
        until = datetime.fromisoformat(st["suspended_until"])
        st["message_zh"] = suspended_message(True, until, settings.guard_display_tz_offset_hours, st["strike_count"])
        st["message_en"] = suspended_message(False, until, settings.guard_display_tz_offset_hours, st["strike_count"])
    return st
