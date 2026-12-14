from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any, Dict, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel
from sqlalchemy import desc, select
from sqlalchemy.orm import Session
from sse_starlette.sse import EventSourceResponse

from app.analytics.exporter import render_csv_bytes, render_pdf_bytes
from app.analytics.templates import TEMPLATE_METADATA
from app.api.schemas import (
    ChatRequest,
    FormActionReportRequest,
    ProposeScheduleRequest,
    ProposeWebhookRequest,
    RejectActionRequest,
)
from app.audit.service import query_audit_logs, record_audit_log
from app.core.auth import AgentUserContext, get_current_user, require_template_permission
from app.core.config import Settings, get_settings
from app.core.errors import AgentError
from app.core.ids import ensure_uuid
from app.db.models import PendingAction, Webhook
from app.guardrails.deps import require_guard_admin, suspension_gate
from app.privacy.disclosure_guard import runtime_info
from app.ratelimit.chat import chat_rate_limit
from app.db.session import get_db, get_db_manager
from app.notifications.service import (
    list_notifications,
    mark_notification_read,
    notification_broker,
)
from app.scheduler.service import validate_cron_expression
from app.webhook.dispatcher import send_test_webhook, serialize_webhook
from app.webhook.ssrf import validate_webhook_url

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/internal/v1", dependencies=[Depends(suspension_gate)])   # guardrails: suspended accounts get 403 GUARD_SUSPENDED


def _services(request: Request):
    return request.app.state


@router.get("/health")
async def internal_health(
    request: Request,
    user_ctx: AgentUserContext = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> Dict[str, Any]:
    db_ok = get_db_manager().check_health()
    provider = getattr(request.app.state, "llm_provider", None)
    llm_ok = False
    if db_ok and provider is not None:
        # medgemma-switch 1214: the provider's own (cached) probe - for local_openai an unreachable model server shows as "not ready"
        try:
            ready = getattr(provider, "ready", None)
            llm_ok = bool(await ready()) if ready is not None else True
        except Exception as exc:  # noqa: BLE001 - the health endpoint never fails because of the probe
            logger.warning("assistant readiness probe failed (%s)", type(exc).__name__)
            llm_ok = False
    return {
        "status": "ok" if db_ok else "degraded",
        "service": settings.app_name,
        "version": settings.app_version,
        "database_ok": db_ok,
        # hide-model 1212: no model / vendor / privacy-mode values for ordinary users; only "is the assistant usable"
        "assistant_ready": bool(db_ok and llm_ok),
    }


@router.get("/admin/assistant/runtime")
async def assistant_runtime(
    admin: AgentUserContext = Depends(require_guard_admin),
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Administrator-only (OE Global Administrator / admin role, never the DEMO account): which model / vendor / privacy mode the assistant runs with.  Every view is audited."""
    record_audit_log(
        db,
        user_id=admin.user_id,
        login_name=admin.login_name,
        user_roles=admin.roles,
        action_type="ADMIN_RUNTIME_VIEW",
        tier=0,
        tool_name="assistant_runtime",
        input_summary={},
        outcome="SUCCESS",
        client_ip=admin.client_ip,
        commit=True,
    )
    return runtime_info(settings)


@router.get("/context")
async def get_context(
    user_ctx: AgentUserContext = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> Dict[str, Any]:
    allowed = user_ctx.allowed_templates()
    templates = [
        {**TEMPLATE_METADATA[code], "allowed": code in allowed}
        for code in TEMPLATE_METADATA
    ]
    return {
        "user_id": user_ctx.user_id,
        "login_name": user_ctx.login_name,
        "first_name": user_ctx.first_name,
        "last_name": user_ctx.last_name,
        "roles": user_ctx.roles,
        "lab_units": user_ctx.lab_units,
        "locale": user_ctx.locale,
        "allowed_templates": allowed,
        "templates": templates,
        "can_manage_webhooks": user_ctx.can_manage_webhooks(),
        "can_view_webhooks": user_ctx.can_view_webhooks(),
        "can_view_all_audit_logs": user_ctx.can_view_all_audit_logs(),
        "can_run_analytics": user_ctx.can_run_analytics(),
        # hide-model 1212: model / vendor / privacy mode are no longer part of the user context; administrators read /admin/assistant/runtime
        "can_view_runtime_info": bool(user_ctx.is_global_admin and not user_ctx.is_demo),
    }


@router.post("/chat", dependencies=[Depends(chat_rate_limit)])   # RT-01: per-user sliding window (after the router-level suspension gate)
async def chat(
    body: ChatRequest,
    request: Request,
    user_ctx: AgentUserContext = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    orchestrator = _services(request).orchestrator
    result = await orchestrator.handle_chat(
        db,
        user_ctx=user_ctx,
        message_text=body.message,
        conversation_id=body.conversation_id,
        locale=body.locale,
        page_context=body.page_context.model_dump() if body.page_context else None,
    )

    if body.stream:
        async def _event_gen():
            content = result.get("content") or ""
            chunk_size = 48
            for i in range(0, len(content), chunk_size):
                yield {
                    "event": "delta",
                    "data": json.dumps({"delta": content[i : i + chunk_size]}, ensure_ascii=False),
                }
            yield {
                "event": "message",
                "data": json.dumps(result, ensure_ascii=False, default=str),
            }
            yield {"event": "done", "data": json.dumps({"conversation_id": result["conversation_id"]})}

        return EventSourceResponse(_event_gen())

    return result


# NF-4: numeric template parameters and their allowed range (inclusive).  Anything else (null / list / object / bool / float / text / out of range) is a 422, never a 500/503.
NUMERIC_PARAM_LIMITS: Dict[str, Any] = {"days": (1, 3650), "threshold_hours": (1, 87600), "threshold_minutes": (1, 5256000), "threshold_days": (1, 3650)}


def validate_numeric_params(params: Dict[str, Any]) -> None:
    for key, (lo, hi) in NUMERIC_PARAM_LIMITS.items():
        if key not in params:
            continue
        v = params[key]
        if isinstance(v, str) and v.strip().isascii() and v.strip().isdigit() and len(v.strip()) <= 9:
            v = int(v.strip())
        if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
            raise HTTPException(status_code=422, detail=f"params.{key} must be an integer between {lo} and {hi}")
        params[key] = v


class AnalyticsRunRequest(BaseModel):
    template_code: str
    params: Dict[str, Any] = {}


@router.post("/analytics/run")
async def run_analytics_template(
    body: AnalyticsRunRequest,
    request: Request,
    user_ctx: AgentUserContext = Depends(get_current_user),
):
    """Tool/data endpoint (no LLM): run one built-in template as the caller.  Same RBAC, DB scope and audit as the chat tool call."""
    require_template_permission(user_ctx, body.template_code)
    params = dict(body.params or {})
    validate_numeric_params(params)
    result = _services(request).analytics.run_template(body.template_code, user_ctx, params=params)
    result.pop("export_token", None)
    return result


@router.get("/conversations")
async def get_conversations(
    request: Request,
    conversation_id: Optional[str] = Query(default=None),
    user_ctx: AgentUserContext = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    ensure_uuid(conversation_id, "conversation")
    return _services(request).orchestrator.list_conversations(
        db, user_ctx, conversation_id=conversation_id
    )


@router.post("/actions/{action_id}/confirm")
async def confirm_action(
    action_id: str,
    request: Request,
    user_ctx: AgentUserContext = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    ensure_uuid(action_id, "action")
    return _services(request).hitl.confirm_action(db, action_id=action_id, user_ctx=user_ctx)


@router.post("/actions/{action_id}/reject")
async def reject_action(
    action_id: str,
    request: Request,
    body: Optional[RejectActionRequest] = None,
    user_ctx: AgentUserContext = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    ensure_uuid(action_id, "action")
    reason = body.reason if body else ""
    return _services(request).hitl.reject_action(
        db, action_id=action_id, user_ctx=user_ctx, reason=reason
    )


@router.post("/form-actions/{action_id}/report")
async def report_form_action(
    action_id: str,
    body: FormActionReportRequest,
    user_ctx: AgentUserContext = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    ensure_uuid(action_id, "action")
    action = db.execute(
        select(PendingAction).where(PendingAction.id == action_id)
    ).scalar_one_or_none()
    if action is None:
        raise AgentError(
            code="NOT_FOUND",
            status_code=404,
            message=f"Form action '{action_id}' not found.",
            localized_message="找不到指定的表單填寫動作。",
        )
    if action.owner_user_id != user_ctx.user_id:
        raise AgentError(
            code="ACTION_OWNER_MISMATCH",
            status_code=403,
            message="Only the initiating user may report form fill status.",
            localized_message="僅限發起此表單填寫的使用者本人可以回報狀態。",
        )

    record_audit_log(
        db,
        user_id=user_ctx.user_id,
        login_name=user_ctx.login_name,
        user_roles=user_ctx.roles,
        action_type=f"FORM_FILL_{body.status}",
        tier=1,
        tool_name="FormActionBridge",
        input_summary={
            "action_id": action_id,
            "status": body.status,
            "route": body.route,
            "field_count": len(body.fields),
            "field_ids": [f.get("fieldId") for f in body.fields[:30]],
            "auto_submit": False,
        },
        confirmation_action_id=action_id,
        outcome="SUCCESS",
        client_ip=user_ctx.client_ip,
        commit=True,
    )
    return {
        "action_id": action_id,
        "status": body.status,
        "recorded": True,
    }


@router.get("/schedules")
async def list_schedules(
    request: Request,
    user_ctx: AgentUserContext = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    schedules = _services(request).scheduler.list_schedules_for_user(db, user_ctx)
    return {"schedules": schedules}


@router.post("/schedules/propose")
async def propose_schedule(
    body: ProposeScheduleRequest,
    request: Request,
    user_ctx: AgentUserContext = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    op = body.operation
    action_type = f"SCHEDULE_{op}"

    try:
        if op == "CREATE":
            if not body.template_code or not body.cron_expr or not body.name:
                raise AgentError(
                    code="VALIDATION_ERROR",
                    status_code=422,
                    message="name, template_code, and cron_expr are required to create a schedule.",
                    localized_message="建立排程時必須提供名稱、模板代碼與 Cron 表達式。",
                )
            require_template_permission(user_ctx, body.template_code)
            validate_cron_expression(
                body.cron_expr, body.timezone, settings.min_schedule_interval_minutes
            )
            payload = {
                "name": body.name,
                "template_code": body.template_code,
                "cron_expr": body.cron_expr,
                "timezone": body.timezone,
                "params": body.params,
                "webhook_ids": body.webhook_ids,
            }
            summary = f"Create schedule '{body.name}' ({body.template_code}, cron: {body.cron_expr})"
        elif op in ("UPDATE", "TOGGLE"):
            if not body.schedule_id:
                raise AgentError("VALIDATION_ERROR", 422, "schedule_id is required.")
            if body.template_code:
                require_template_permission(user_ctx, body.template_code)
            if body.cron_expr:
                validate_cron_expression(
                    body.cron_expr, body.timezone, settings.min_schedule_interval_minutes
                )
            payload = {
                "schedule_id": body.schedule_id,
                "name": body.name,
                "template_code": body.template_code,
                "cron_expr": body.cron_expr,
                "timezone": body.timezone,
                "params": body.params if body.params else None,
                "webhook_ids": body.webhook_ids if body.webhook_ids else None,
                "status": body.status,
            }
            payload = {k: v for k, v in payload.items() if v is not None}
            summary = f"{op.title()} schedule {body.schedule_id}"
        else:  # DELETE
            if not body.schedule_id:
                raise AgentError("VALIDATION_ERROR", 422, "schedule_id is required.")
            payload = {"schedule_id": body.schedule_id}
            summary = f"Delete schedule {body.schedule_id}"
    except AgentError as exc:
        record_audit_log(
            db,
            user_id=user_ctx.user_id,
            login_name=user_ctx.login_name,
            user_roles=user_ctx.roles,
            action_type=f"PROPOSE_{action_type}",
            tier=2,
            tool_name=action_type,
            input_summary={"template_code": body.template_code, "cron_expr": body.cron_expr},
            outcome="DENIED" if exc.status_code == 403 else "FAILED",
            error_code=exc.code,
            client_ip=user_ctx.client_ip,
            commit=True,
        )
        raise

    pending = _services(request).hitl.create_pending_action(
        db,
        user_ctx=user_ctx,
        tier=2,
        action_type=action_type,
        summary=summary,
        payload=payload,
    )
    return {"pending_action": pending}


@router.post("/schedules/{schedule_id}/run")
async def run_schedule_now(
    schedule_id: str,
    request: Request,
    user_ctx: AgentUserContext = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    ensure_uuid(schedule_id, "schedule")
    run_result = await _services(request).scheduler.execute_schedule_by_id(
        schedule_id,
        triggered_by="MANUAL",
        caller_ctx=user_ctx,
        db_override=db,
    )
    return {"run": run_result}


@router.get("/schedules/{schedule_id}/runs")
async def get_schedule_runs(
    schedule_id: str,
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    user_ctx: AgentUserContext = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    ensure_uuid(schedule_id, "schedule")
    runs = _services(request).scheduler.list_schedule_runs(
        db, schedule_id, user_ctx, limit=limit
    )
    return {"runs": runs}


@router.get("/webhooks")
async def list_webhooks(
    user_ctx: AgentUserContext = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    if not user_ctx.can_view_webhooks():
        raise AgentError(
            code="RBAC_FORBIDDEN",
            status_code=403,
            message="Your role does not have permission to view webhooks.",
            localized_message="您的角色權限不足，無法檢視 Webhook 清單。",
        )
    stmt = select(Webhook).order_by(desc(Webhook.created_at))
    rows = db.execute(stmt).scalars().all()
    return {"webhooks": [serialize_webhook(r) for r in rows]}


@router.post("/webhooks/propose")
async def propose_webhook(
    body: ProposeWebhookRequest,
    request: Request,
    user_ctx: AgentUserContext = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    op = body.operation
    action_type = f"WEBHOOK_{op}"
    try:
        if not user_ctx.can_manage_webhooks():
            raise AgentError(
                code="RBAC_FORBIDDEN",
                status_code=403,
                message="Global Administrator role is required to manage webhooks.",
                localized_message="需要系統管理員權限才能管理 Webhook。",
            )
        if op == "CREATE":
            if not body.name or not body.target_url:
                raise AgentError("VALIDATION_ERROR", 422, "name and target_url are required.")
            validate_webhook_url(body.target_url, settings)
            payload = {
                "name": body.name,
                "target_url": body.target_url,
                "enabled": body.enabled,
            }
            summary = f"Create webhook '{body.name}' -> {body.target_url}"
        elif op == "UPDATE":
            if not body.webhook_id:
                raise AgentError("VALIDATION_ERROR", 422, "webhook_id is required.")
            if body.target_url:
                validate_webhook_url(body.target_url, settings)
            payload = {
                "webhook_id": body.webhook_id,
                "name": body.name,
                "target_url": body.target_url,
                "enabled": body.enabled,
            }
            payload = {k: v for k, v in payload.items() if v is not None}
            summary = f"Update webhook {body.webhook_id}"
        else:  # DELETE
            if not body.webhook_id:
                raise AgentError("VALIDATION_ERROR", 422, "webhook_id is required.")
            payload = {"webhook_id": body.webhook_id}
            summary = f"Delete webhook {body.webhook_id}"
    except AgentError as exc:
        record_audit_log(
            db,
            user_id=user_ctx.user_id,
            login_name=user_ctx.login_name,
            user_roles=user_ctx.roles,
            action_type=f"PROPOSE_{action_type}",
            tier=2,
            tool_name=action_type,
            input_summary={"target_url": body.target_url, "operation": op},
            outcome="DENIED" if exc.status_code in (400, 403) else "FAILED",
            error_code=exc.code,
            client_ip=user_ctx.client_ip,
            commit=True,
        )
        raise

    pending = _services(request).hitl.create_pending_action(
        db,
        user_ctx=user_ctx,
        tier=2,
        action_type=action_type,
        summary=summary,
        payload=payload,
    )
    return {"pending_action": pending}


@router.post("/webhooks/{webhook_id}/test")
async def test_webhook(
    webhook_id: str,
    user_ctx: AgentUserContext = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    ensure_uuid(webhook_id, "webhook")
    if not user_ctx.can_manage_webhooks():
        raise AgentError(
            code="RBAC_FORBIDDEN",
            status_code=403,
            message="Global Administrator role is required to test webhooks.",
            localized_message="需要系統管理員權限才能測試 Webhook。",
        )
    result = await send_test_webhook(db, webhook_id, settings)
    record_audit_log(
        db,
        user_id=user_ctx.user_id,
        login_name=user_ctx.login_name,
        user_roles=user_ctx.roles,
        action_type="WEBHOOK_TEST",
        tier=2,
        tool_name="webhook_test",
        input_summary={"webhook_id": webhook_id, "status": result.get("status")},
        outcome="SUCCESS" if result.get("delivered") else "FAILED",
        error_code=result.get("error_code"),
        duration_ms=int(result.get("latency_ms") or 0),
        client_ip=user_ctx.client_ip,
        commit=True,
    )
    return result


@router.get("/notifications")
async def get_notifications(
    unread_only: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=200),
    user_ctx: AgentUserContext = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    return list_notifications(db, user_ctx.user_id, unread_only=unread_only, limit=limit)


@router.get("/notifications/stream")
async def stream_notifications(
    user_ctx: AgentUserContext = Depends(get_current_user),
):
    return EventSourceResponse(notification_broker.stream_for_user(user_ctx.user_id))


@router.post("/notifications/{notification_id}/read")
async def mark_read(
    notification_id: str,
    user_ctx: AgentUserContext = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    ensure_uuid(notification_id, "notification")
    updated = mark_notification_read(db, notification_id, user_ctx.user_id)
    return {"notification": updated}


@router.get("/exports/{export_token}")
async def download_export(
    export_token: str,
    request: Request,
    format: Literal["csv", "pdf"] = Query(default="csv"),
    user_ctx: AgentUserContext = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    export_store = _services(request).export_store
    artifact = export_store.load_artifact(export_token, user_ctx)

    record_audit_log(
        db,
        user_id=user_ctx.user_id,
        login_name=user_ctx.login_name,
        user_roles=user_ctx.roles,
        action_type="EXPORT_REPORT",
        tier=0,
        tool_name=f"export_{format}",
        input_summary={"export_token": export_token, "format": format},
        outcome="SUCCESS",
        client_ip=user_ctx.client_ip,
        commit=True,
    )
    w = getattr(request.app.state, "oe_audit", None)
    if w is not None and w.enabled:   # M4: an export file carries the (scope-filtered) rows out of the system -> its own PHI-read event
        w.record(user_ctx, action="DE_EXPORT", resource=f"export_{format}", rows=len(artifact.get("rows") or []),
                 detail={"export_token_sha256": __import__("hashlib").sha256(export_token.encode()).hexdigest()},
                 request_id=getattr(request.state, "request_id", ""))

    if format == "csv":
        content = render_csv_bytes(artifact["columns"], artifact["rows"])
        return Response(
            content=content,
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{export_token}.csv"',
                "X-Content-Type-Options": "nosniff",
            },
        )

    content = render_pdf_bytes(
        title=artifact["title"],
        generated_by=artifact["generated_by"],
        generated_at=artifact["generated_at"],
        criteria=artifact.get("criteria") or {},
        kpi_cards=artifact.get("kpi_cards") or [],
        columns=artifact["columns"],
        rows=artifact["rows"],
    )
    return Response(
        content=content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{export_token}.pdf"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/audit-logs")
async def get_audit_logs(
    user_id: Optional[str] = Query(default=None),
    action_type: Optional[str] = Query(default=None),
    outcome: Optional[str] = Query(default=None),
    from_ts: Optional[datetime] = Query(default=None),
    to_ts: Optional[datetime] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    user_ctx: AgentUserContext = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> Dict[str, Any]:
    # medgemma-switch 1214 v2: every view (SELF and GLOBAL) is sanitized - no provider / model / host names (app/audit/service.py sanitize_audit_entry)
    logs = query_audit_logs(
        db,
        user_ctx,
        filter_user_id=user_id,
        action_type=action_type,
        outcome=outcome,
        from_ts=from_ts,
        to_ts=to_ts,
        limit=limit,
        offset=offset,
        settings=settings,
    )
    return {
        "audit_logs": logs,
        "scope": "GLOBAL" if user_ctx.can_view_all_audit_logs() else "SELF",
    }


# retention v2 1214: GET /internal/v1/admin/retention + PUT /internal/v1/admin/retention/db-backup (administrators only).  Included here (same prefix and
# suspension gate) so that app/main.py - a byte-exact patcher output (tests/login-audit) - does not change.
from app.api.retention_routes import router as _retention_router  # noqa: E402

router.include_router(_retention_router)
