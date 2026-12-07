from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.audit.service import record_audit_log
from app.core.auth import AgentUserContext, require_template_permission
from app.core.config import Settings
from app.core.errors import AgentError
from app.core.logging import metrics_registry
from app.db.models import PendingAction, Schedule, Webhook, new_uuid, utcnow
from app.scheduler.service import (
    SchedulerService,
    serialize_schedule,
    validate_cron_expression,
)
from app.webhook.crypto import encrypt_webhook_secret, generate_webhook_secret
from app.webhook.dispatcher import serialize_webhook
from app.webhook.ssrf import validate_webhook_url


def compute_payload_hash(payload: Dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def serialize_pending_action(row: PendingAction) -> Dict[str, Any]:
    return {
        "action_id": row.id,
        "id": row.id,
        "conversation_id": row.conversation_id,
        "owner_user_id": row.owner_user_id,
        "tier": row.tier,
        "action_type": row.action_type,
        "summary": row.summary,
        "payload": row.payload or {},
        "payload_hash": row.payload_hash,
        "status": row.status,
        "expires_at": row.expires_at.isoformat() if row.expires_at else None,
        "decided_at": row.decided_at.isoformat() if row.decided_at else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


class HITLManager:
    """Human-in-the-Loop PendingAction manager with atomic confirm and owner/TTL enforcement (FR-007.2)."""

    def __init__(self, settings: Settings, scheduler: SchedulerService) -> None:
        self.settings = settings
        self.scheduler = scheduler

    def create_pending_action(
        self,
        db: Session,
        *,
        user_ctx: AgentUserContext,
        tier: int,
        action_type: str,
        summary: str,
        payload: Dict[str, Any],
        conversation_id: Optional[str] = None,
        ttl_seconds: Optional[int] = None,
        commit: bool = True,
    ) -> Dict[str, Any]:
        ttl = int(ttl_seconds if ttl_seconds is not None else self.settings.hitl_action_ttl_seconds)
        now = utcnow()
        action = PendingAction(
            id=new_uuid(),
            conversation_id=conversation_id,
            owner_user_id=user_ctx.user_id,
            tier=tier,
            action_type=action_type,
            summary=summary,
            payload=payload,
            payload_hash=compute_payload_hash(payload),
            status="PENDING",
            expires_at=now + timedelta(seconds=ttl),
            created_at=now,
        )
        db.add(action)
        record_audit_log(
            db,
            user_id=user_ctx.user_id,
            login_name=user_ctx.login_name,
            user_roles=user_ctx.roles,
            action_type=f"PROPOSE_{action_type}",
            tier=tier,
            tool_name=action_type,
            input_summary={"action_id": action.id, "summary": summary},
            confirmation_action_id=action.id,
            outcome="SUCCESS",
            client_ip=user_ctx.client_ip,
            commit=False,
        )
        if commit:
            db.commit()
        else:
            db.flush()
        return serialize_pending_action(action)

    @staticmethod
    def _audit_replay_rejected(db, row, user_ctx, *, original_status: str) -> None:
        """重放（replay）已處理動作的 confirm：仍回 409，但補寫一筆稽核（actor、原始 action_id、原因 replay_rejected）。"""
        record_audit_log(
            db,
            user_id=user_ctx.user_id,
            login_name=user_ctx.login_name,
            user_roles=user_ctx.roles,
            action_type=f"CONFIRM_{row.action_type}",
            tier=row.tier,
            tool_name=row.action_type,
            input_summary={"action_id": row.id, "reason": "replay_rejected", "original_status": original_status},
            confirmation_action_id=row.id,
            outcome="DENIED",
            error_code="ACTION_ALREADY_DECIDED",
            client_ip=user_ctx.client_ip,
        )

    def confirm_action(
        self,
        db: Session,
        *,
        action_id: str,
        user_ctx: AgentUserContext,
    ) -> Dict[str, Any]:
        t0 = utcnow()
        row = db.execute(
            select(PendingAction).where(PendingAction.id == action_id)
        ).scalar_one_or_none()
        if row is None:
            raise AgentError(
                code="NOT_FOUND",
                status_code=404,
                message=f"Pending action '{action_id}' not found.",
                localized_message="找不到指定的待確認動作。",
            )

        # 1. Owner check
        if row.owner_user_id != user_ctx.user_id:
            record_audit_log(
                db,
                user_id=user_ctx.user_id,
                login_name=user_ctx.login_name,
                user_roles=user_ctx.roles,
                action_type=f"CONFIRM_{row.action_type}",
                tier=row.tier,
                tool_name=row.action_type,
                input_summary={"action_id": action_id, "owner_user_id": row.owner_user_id},
                confirmation_action_id=action_id,
                outcome="DENIED",
                error_code="ACTION_OWNER_MISMATCH",
                client_ip=user_ctx.client_ip,
            )
            raise AgentError(
                code="ACTION_OWNER_MISMATCH",
                status_code=403,
                message="Only the user who initiated this action can confirm it.",
                localized_message="僅限發起此動作的使用者本人可以確認執行。",
            )

        # 2. Already decided check
        if row.status != "PENDING":
            self._audit_replay_rejected(db, row, user_ctx, original_status=row.status)
            raise AgentError(
                code="ACTION_ALREADY_DECIDED",
                status_code=409,
                message=f"Pending action is already in status '{row.status}'.",
                localized_message=f"此動作已處理（目前狀態：{row.status}），無法重複執行。",
            )

        # 3. Expiration check
        now = utcnow()
        if _as_utc(row.expires_at) < now:
            db.execute(
                update(PendingAction)
                .where(PendingAction.id == action_id, PendingAction.status == "PENDING")
                .values(status="EXPIRED", decided_at=now)
            )
            record_audit_log(
                db,
                user_id=user_ctx.user_id,
                login_name=user_ctx.login_name,
                user_roles=user_ctx.roles,
                action_type=f"CONFIRM_{row.action_type}",
                tier=row.tier,
                tool_name=row.action_type,
                input_summary={"action_id": action_id},
                confirmation_action_id=action_id,
                outcome="DENIED",
                error_code="ACTION_EXPIRED",
                client_ip=user_ctx.client_ip,
                commit=False,
            )
            db.commit()
            raise AgentError(
                code="ACTION_EXPIRED",
                status_code=410,
                message="The pending confirmation token has expired.",
                localized_message="待確認動作已超過 5 分鐘有效期限，請重新發起。",
            )

        # 4. Atomic CAS UPDATE preventing race-condition double execution
        upd = (
            update(PendingAction)
            .where(
                PendingAction.id == action_id,
                PendingAction.owner_user_id == user_ctx.user_id,
                PendingAction.status == "PENDING",
            )
            .values(status="CONFIRMED", decided_at=now)
        )
        res = db.execute(upd)
        db.commit()
        if res.rowcount != 1:
            self._audit_replay_rejected(db, row, user_ctx, original_status="CONFIRMED_OR_REJECTED_CONCURRENTLY")
            raise AgentError(
                code="ACTION_ALREADY_DECIDED",
                status_code=409,
                message="Pending action was concurrently confirmed or rejected.",
                localized_message="此動作已被處理，無法重複確認。",
            )

        # Reload confirmed row and execute action
        db.expire_all()
        row = db.execute(select(PendingAction).where(PendingAction.id == action_id)).scalar_one()

        try:
            execution_result = self._execute_confirmed_action(db, row, user_ctx)
            row.status = "EXECUTED"
            duration_ms = int((utcnow() - t0).total_seconds() * 1000)
            record_audit_log(
                db,
                user_id=user_ctx.user_id,
                login_name=user_ctx.login_name,
                user_roles=user_ctx.roles,
                action_type=f"EXECUTE_{row.action_type}",
                tier=row.tier,
                tool_name=row.action_type,
                input_summary={"action_id": action_id, "summary": row.summary},
                confirmation_action_id=action_id,
                outcome="SUCCESS",
                duration_ms=duration_ms,
                client_ip=user_ctx.client_ip,
                commit=False,
            )
            db.commit()
            metrics_registry.inc("hitl_confirmations_total")
            return {
                "action": serialize_pending_action(row),
                "result": execution_result,
            }
        except AgentError as exc:
            row.status = "FAILED"
            record_audit_log(
                db,
                user_id=user_ctx.user_id,
                login_name=user_ctx.login_name,
                user_roles=user_ctx.roles,
                action_type=f"EXECUTE_{row.action_type}",
                tier=row.tier,
                tool_name=row.action_type,
                input_summary={"action_id": action_id},
                confirmation_action_id=action_id,
                outcome="DENIED" if exc.status_code == 403 else "FAILED",
                error_code=exc.code,
                client_ip=user_ctx.client_ip,
                commit=False,
            )
            db.commit()
            raise
        except Exception as exc:
            row.status = "FAILED"
            record_audit_log(
                db,
                user_id=user_ctx.user_id,
                login_name=user_ctx.login_name,
                user_roles=user_ctx.roles,
                action_type=f"EXECUTE_{row.action_type}",
                tier=row.tier,
                tool_name=row.action_type,
                input_summary={"action_id": action_id, "error": str(exc)},
                confirmation_action_id=action_id,
                outcome="FAILED",
                error_code="INTERNAL_ERROR",
                client_ip=user_ctx.client_ip,
                commit=False,
            )
            db.commit()
            raise

    def reject_action(
        self,
        db: Session,
        *,
        action_id: str,
        user_ctx: AgentUserContext,
        reason: str = "",
    ) -> Dict[str, Any]:
        row = db.execute(
            select(PendingAction).where(PendingAction.id == action_id)
        ).scalar_one_or_none()
        if row is None:
            raise AgentError(
                code="NOT_FOUND",
                status_code=404,
                message=f"Pending action '{action_id}' not found.",
                localized_message="找不到指定的待確認動作。",
            )
        if row.owner_user_id != user_ctx.user_id:
            raise AgentError(
                code="ACTION_OWNER_MISMATCH",
                status_code=403,
                message="Only the user who initiated this action can reject it.",
                localized_message="僅限發起此動作的使用者本人可以拒絕。",
            )
        if row.status != "PENDING":
            raise AgentError(
                code="ACTION_ALREADY_DECIDED",
                status_code=409,
                message=f"Pending action is already in status '{row.status}'.",
                localized_message=f"此動作已處理（目前狀態：{row.status}）。",
            )

        now = utcnow()
        upd = (
            update(PendingAction)
            .where(
                PendingAction.id == action_id,
                PendingAction.owner_user_id == user_ctx.user_id,
                PendingAction.status == "PENDING",
            )
            .values(status="REJECTED", decided_at=now)
        )
        res = db.execute(upd)
        if res.rowcount != 1:
            raise AgentError(
                code="ACTION_ALREADY_DECIDED",
                status_code=409,
                message="Pending action was already decided.",
                localized_message="此動作已處理完成。",
            )

        record_audit_log(
            db,
            user_id=user_ctx.user_id,
            login_name=user_ctx.login_name,
            user_roles=user_ctx.roles,
            action_type=f"REJECT_{row.action_type}",
            tier=row.tier,
            tool_name=row.action_type,
            input_summary={"action_id": action_id, "reason": reason},
            confirmation_action_id=action_id,
            outcome="SUCCESS",
            client_ip=user_ctx.client_ip,
            commit=False,
        )
        db.commit()
        db.expire_all()
        updated_row = db.execute(select(PendingAction).where(PendingAction.id == action_id)).scalar_one()
        metrics_registry.inc("hitl_rejections_total")
        return {"action": serialize_pending_action(updated_row)}

    def _execute_confirmed_action(
        self,
        db: Session,
        row: PendingAction,
        user_ctx: AgentUserContext,
    ) -> Dict[str, Any]:
        payload = row.payload or {}
        action_type = row.action_type

        if action_type == "SCHEDULE_CREATE":
            template_code = str(payload.get("template_code", ""))
            require_template_permission(user_ctx, template_code)
            cron_expr = str(payload.get("cron_expr", ""))
            tz = str(payload.get("timezone") or self.settings.default_timezone)
            next_run = validate_cron_expression(
                cron_expr, tz, self.settings.min_schedule_interval_minutes
            )
            sch = Schedule(
                id=new_uuid(),
                owner_user_id=user_ctx.user_id,
                owner_roles=list(user_ctx.roles),
                name=str(payload.get("name") or template_code)[:255],
                template_code=template_code,
                cron_expr=cron_expr,
                timezone=tz,
                params=dict(payload.get("params") or {}),
                webhook_ids=list(payload.get("webhook_ids") or []),
                status="ACTIVE",
                next_run_at=next_run,
                created_at=utcnow(),
                updated_at=utcnow(),
            )
            db.add(sch)
            db.flush()
            self.scheduler.register_job(sch)
            return {"schedule": serialize_schedule(sch)}

        if action_type in ("SCHEDULE_UPDATE", "SCHEDULE_TOGGLE"):
            sch_id = str(payload.get("schedule_id", ""))
            sch = db.execute(select(Schedule).where(Schedule.id == sch_id)).scalar_one_or_none()
            if sch is None or sch.status == "DELETED":
                raise AgentError("NOT_FOUND", 404, f"Schedule {sch_id} not found.")
            if sch.owner_user_id != user_ctx.user_id and not user_ctx.is_global_admin:
                raise AgentError("RBAC_FORBIDDEN", 403, "Cannot modify another user's schedule.")
            if "template_code" in payload and payload["template_code"]:
                require_template_permission(user_ctx, str(payload["template_code"]))
                sch.template_code = str(payload["template_code"])
            if "name" in payload and payload["name"]:
                sch.name = str(payload["name"])[:255]
            if "cron_expr" in payload and payload["cron_expr"]:
                tz = str(payload.get("timezone") or sch.timezone)
                sch.next_run_at = validate_cron_expression(
                    str(payload["cron_expr"]), tz, self.settings.min_schedule_interval_minutes
                )
                sch.cron_expr = str(payload["cron_expr"])
                sch.timezone = tz
            if "params" in payload and isinstance(payload["params"], dict):
                sch.params = payload["params"]
            if "webhook_ids" in payload and isinstance(payload["webhook_ids"], list):
                sch.webhook_ids = payload["webhook_ids"]
            if "status" in payload and payload["status"] in ("ACTIVE", "PAUSED"):
                require_template_permission(user_ctx, sch.template_code)
                sch.status = str(payload["status"])
            sch.updated_at = utcnow()
            db.flush()
            self.scheduler.register_job(sch)
            return {"schedule": serialize_schedule(sch)}

        if action_type == "SCHEDULE_DELETE":
            sch_id = str(payload.get("schedule_id", ""))
            sch = db.execute(select(Schedule).where(Schedule.id == sch_id)).scalar_one_or_none()
            if sch is None:
                raise AgentError("NOT_FOUND", 404, f"Schedule {sch_id} not found.")
            if sch.owner_user_id != user_ctx.user_id and not user_ctx.is_global_admin:
                raise AgentError("RBAC_FORBIDDEN", 403, "Cannot delete another user's schedule.")
            sch.status = "DELETED"
            sch.updated_at = utcnow()
            self.scheduler.remove_job(sch.id)
            return {"deleted_schedule_id": sch.id}

        if action_type == "WEBHOOK_CREATE":
            if not user_ctx.can_manage_webhooks():
                raise AgentError(
                    code="RBAC_FORBIDDEN",
                    status_code=403,
                    message="Global Administrator role is required to create webhooks.",
                    localized_message="需要系統管理員權限才能建立 Webhook。",
                )
            target_url = str(payload.get("target_url", ""))
            validate_webhook_url(target_url, self.settings)
            plaintext_secret = generate_webhook_secret()
            wh = Webhook(
                id=new_uuid(),
                owner_user_id=user_ctx.user_id,
                name=str(payload.get("name") or "Webhook")[:255],
                target_url=target_url,
                secret_encrypted=encrypt_webhook_secret(plaintext_secret, self.settings),
                enabled=bool(payload.get("enabled", True)),
                created_at=utcnow(),
                updated_at=utcnow(),
            )
            db.add(wh)
            db.flush()
            # Plaintext secret returned ONCE on creation, never returned by GET /webhooks
            return {
                "webhook": serialize_webhook(wh),
                "secret_once": plaintext_secret,
            }

        if action_type == "WEBHOOK_UPDATE":
            if not user_ctx.can_manage_webhooks():
                raise AgentError("RBAC_FORBIDDEN", 403, "Global Administrator role is required to update webhooks.")
            wh_id = str(payload.get("webhook_id", ""))
            wh = db.execute(select(Webhook).where(Webhook.id == wh_id)).scalar_one_or_none()
            if wh is None:
                raise AgentError("NOT_FOUND", 404, f"Webhook {wh_id} not found.")
            if "target_url" in payload and payload["target_url"]:
                validate_webhook_url(str(payload["target_url"]), self.settings)
                wh.target_url = str(payload["target_url"])
            if "name" in payload and payload["name"]:
                wh.name = str(payload["name"])[:255]
            if "enabled" in payload:
                wh.enabled = bool(payload["enabled"])
            wh.updated_at = utcnow()
            db.flush()
            return {"webhook": serialize_webhook(wh)}

        if action_type == "WEBHOOK_DELETE":
            if not user_ctx.can_manage_webhooks():
                raise AgentError("RBAC_FORBIDDEN", 403, "Global Administrator role is required to delete webhooks.")
            wh_id = str(payload.get("webhook_id", ""))
            wh = db.execute(select(Webhook).where(Webhook.id == wh_id)).scalar_one_or_none()
            if wh is None:
                raise AgentError("NOT_FOUND", 404, f"Webhook {wh_id} not found.")
            db.delete(wh)
            db.flush()
            return {"deleted_webhook_id": wh_id}

        if action_type == "FORM_FILL":
            # Tier 1 Option B: backend approves the sanitized fill plan (STRICTLY auto_submit=False)
            route = str(payload.get("route", ""))
            if not user_ctx.can_fill_page(route):
                raise AgentError(
                    code="RBAC_FORBIDDEN",
                    status_code=403,
                    message=f"User role does not have permission to fill forms on route '{route}'.",
                    localized_message=f"目前角色權限不足，無法填寫頁面 {route} 的表單。",
                )
            plan = dict(payload)
            plan["auto_submit"] = False  # Hard security invariant: NEVER auto-submit
            return {"form_fill_plan": plan}

        raise AgentError(
            code="VALIDATION_ERROR",
            status_code=422,
            message=f"Unsupported pending action_type: {action_type}",
            localized_message=f"不支援的待確認動作類型：{action_type}",
        )
