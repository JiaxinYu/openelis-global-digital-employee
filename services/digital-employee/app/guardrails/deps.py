"""FastAPI glue: suspension gate (all user endpoints) and admin check."""
from __future__ import annotations

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.core.auth import AgentUserContext, get_current_user
from app.core.config import Settings, get_settings
from app.core.errors import AgentError
from app.db.session import get_db

from .store import GuardStore


def get_store(settings: Settings = Depends(get_settings)) -> GuardStore:
    return GuardStore(settings)


async def request_is_zh(request: Request, user_ctx: AgentUserContext) -> bool:
    """P-09: the locale of the REQUEST BODY (chat sends `locale`) wins over the header-derived identity locale (X-OE-Locale / Accept-Language via the bridge)."""
    loc = None
    if request.method in ("POST", "PUT", "PATCH") and "json" in (request.headers.get("content-type") or "").lower():
        try:
            body = await request.json()                      # cached by Starlette: the route still reads the same body afterwards
            loc = body.get("locale") if isinstance(body, dict) else None
        except Exception:                                    # noqa: BLE001  (malformed body is the validator's business)
            loc = None
    return str(loc or user_ctx.locale or "en").lower().startswith("zh")


async def suspension_gate(request: Request, user_ctx: AgentUserContext = Depends(get_current_user), db: Session = Depends(get_db),
                          settings: Settings = Depends(get_settings)) -> None:
    """Every Digital MT endpoint refuses a suspended account (403 GUARD_SUSPENDED with the recovery time)."""
    if not settings.guard_enabled:
        return
    GuardStore(settings).check_or_raise(db, user_ctx, zh=await request_is_zh(request, user_ctx))


async def require_guard_admin(user_ctx: AgentUserContext = Depends(get_current_user), db: Session = Depends(get_db),
                              settings: Settings = Depends(get_settings)) -> AgentUserContext:
    """OE administrator only (Global Administrator / admin role).  The shared DEMO account can never use these endpoints.

    Administrators are NOT exempt from suspension: a SUSPENDED administrator is refused here as well (403 GUARD_SUSPENDED) - so nobody can lift their own
    suspension - while every OTHER, non-suspended administrator may use the endpoints to lift / reset them.  If no administrator is left, the host CLI
    (guard-admin.sh) is the emergency path."""
    if user_ctx.is_demo or not user_ctx.is_global_admin:
        raise AgentError(code="RBAC_FORBIDDEN", status_code=403, message="Only OpenELIS administrators may use this administration endpoint.",
                         localized_message="僅限 OpenELIS 管理員使用防護管理功能。")
    if settings.guard_enabled:
        GuardStore(settings).check_or_raise(db, user_ctx, zh=(user_ctx.locale or "en").lower().startswith("zh"))
    return user_ctx
