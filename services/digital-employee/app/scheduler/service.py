from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import httpx
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from croniter import croniter
from sqlalchemy import desc, select, text
from sqlalchemy.orm import Session

from app.analytics.templates import AnalyticsEngine
from app.audit.service import record_audit_log
from app.core.auth import (
    TEMPLATE_REQUIRED_ROLES,
    AgentUserContext,
    normalize_role,
    require_template_permission,
)
from app.core.config import Settings
from app.core.errors import AgentError
from app.core.logging import metrics_registry
from app.db.models import Schedule, ScheduleRun, Webhook, new_uuid, utcnow
from app.db.session import DatabaseManager
from app.notifications.service import create_notification
from app.webhook.dispatcher import build_webhook_payload, dispatch_webhook_event

logger = logging.getLogger(__name__)


def validate_cron_expression(
    cron_expr: str,
    timezone_name: str = "UTC",
    min_interval_minutes: int = 5,
) -> datetime:
    """Validate 5-field Cron expression and enforce minimum interval >= 5 minutes (FR-002.2)."""
    raw = (cron_expr or "").strip()
    parts = raw.split()
    if len(parts) != 5:
        raise AgentError(
            code="VALIDATION_ERROR",
            status_code=400,
            message="Cron expression must have exactly 5 fields: minute hour day month weekday.",
            localized_message="Cron 表達式必須為標準 5 欄位格式（分 時 日 月 週）。",
        )

    try:
        tz = ZoneInfo(timezone_name or "UTC")
    except Exception:
        raise AgentError(
            code="VALIDATION_ERROR",
            status_code=400,
            message=f"Invalid timezone '{timezone_name}'.",
            localized_message=f"無效的時區設定：{timezone_name}",
        )

    if not croniter.is_valid(raw):
        raise AgentError(
            code="VALIDATION_ERROR",
            status_code=400,
            message=f"Invalid cron expression: '{raw}'.",
            localized_message=f"無效的 Cron 表達式：{raw}",
        )

    now_tz = datetime.now(tz)
    itr = croniter(raw, now_tz)
    first_run: datetime = itr.get_next(datetime)
    prev = first_run
    min_delta = timedelta(minutes=max(1, int(min_interval_minutes)))
    # Check up to 24 consecutive occurrences to catch sub-5-minute intervals like */1 or 0-59/2
    for _ in range(24):
        nxt: datetime = itr.get_next(datetime)
        if (nxt - prev) < min_delta:
            raise AgentError(
                code="VALIDATION_ERROR",
                status_code=400,
                message=f"Schedule interval must be at least {min_interval_minutes} minutes (expression '{raw}' fires too frequently).",
                localized_message=f"排程最小執行間隔不得低於 {min_interval_minutes} 分鐘（'{raw}' 執行頻率過高）。",
            )
        prev = nxt

    return first_run.astimezone(timezone.utc)


def serialize_schedule(row: Schedule) -> Dict[str, Any]:
    return {
        "id": row.id,
        "owner_user_id": row.owner_user_id,
        "owner_roles": row.owner_roles or [],
        "name": row.name,
        "template_code": row.template_code,
        "cron_expr": row.cron_expr,
        "timezone": row.timezone,
        "params": row.params or {},
        "webhook_ids": row.webhook_ids or [],
        "status": row.status,
        "next_run_at": row.next_run_at.isoformat() if row.next_run_at else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def serialize_schedule_run(row: ScheduleRun) -> Dict[str, Any]:
    return {
        "id": row.id,
        "schedule_id": row.schedule_id,
        "triggered_by": row.triggered_by,
        "status": row.status,
        "severity": row.severity,
        "summary": row.summary,
        "metrics": row.metrics or {},
        "artifact_path": row.artifact_path,
        "error_message": row.error_message,
        "started_at": row.started_at.isoformat() if row.started_at else None,
        "finished_at": row.finished_at.isoformat() if row.finished_at else None,
    }


PrincipalVerifier = Callable[[Schedule], Tuple[bool, List[str], str]]


class SchedulerService:
    """APScheduler runner with RBAC principal verification, Run Now, and fault isolation."""

    def __init__(
        self,
        settings: Settings,
        db_manager: DatabaseManager,
        analytics: AnalyticsEngine,
        principal_verifier: Optional[PrincipalVerifier] = None,
    ) -> None:
        self.settings = settings
        self.db_manager = db_manager
        self.analytics = analytics
        self.principal_verifier = principal_verifier
        self._owner_login_cache: Dict[str, str] = {}
        self._scheduler: Optional[BackgroundScheduler] = None

    def start(self) -> None:
        if not self.settings.enable_scheduler:
            return
        if self._scheduler is not None and self._scheduler.running:
            return
        self._scheduler = BackgroundScheduler(timezone=self.settings.default_timezone)
        self._scheduler.start()
        self.sync_active_schedules()

    def shutdown(self) -> None:
        if self._scheduler is not None and self._scheduler.running:
            self._scheduler.shutdown(wait=False)
            self._scheduler = None

    def sync_active_schedules(self) -> None:
        if self._scheduler is None:
            return
        try:
            with self.db_manager.session_scope() as db:
                schedules = (
                    db.execute(select(Schedule).where(Schedule.status == "ACTIVE"))
                    .scalars()
                    .all()
                )
                for sch in schedules:
                    self.register_job(sch)
        except Exception as exc:
            logger.warning("Failed to sync schedules on startup: %s", exc)

    def register_job(self, schedule: Schedule) -> None:
        if self._scheduler is None:
            return
        job_id = f"schedule_{schedule.id}"
        if schedule.status != "ACTIVE":
            self.remove_job(schedule.id)
            return
        parts = schedule.cron_expr.strip().split()
        if len(parts) != 5:
            return
        minute, hour, day, month, day_of_week = parts
        trigger = CronTrigger(
            minute=minute,
            hour=hour,
            day=day,
            month=month,
            day_of_week=day_of_week,
            timezone=schedule.timezone or self.settings.default_timezone,
        )
        self._scheduler.add_job(
            func=self._run_job_wrapper,
            trigger=trigger,
            id=job_id,
            args=[schedule.id, "CRON"],
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )

    def remove_job(self, schedule_id: str) -> None:
        if self._scheduler is None:
            return
        job_id = f"schedule_{schedule_id}"
        try:
            if self._scheduler.get_job(job_id) is not None:
                self._scheduler.remove_job(job_id)
        except Exception:
            pass

    def _run_job_wrapper(self, schedule_id: str, triggered_by: str) -> None:
        try:
            asyncio.run(self.execute_schedule_by_id(schedule_id, triggered_by=triggered_by))
        except Exception as exc:
            logger.exception("Isolated schedule execution error for %s: %s", schedule_id, exc)

    def verify_execution_principal(self, schedule: Schedule) -> Tuple[bool, List[str], str]:
        """Verify schedule owner is still active and holds template RBAC permission (FR-002.2)."""
        if self.principal_verifier is not None:
            return self.principal_verifier(schedule)

        # Strategy 1: OpenELIS Bridge principal verification endpoint if configured
        if self.settings.openelis_bridge_verify_url:
            try:
                url = f"{self.settings.openelis_bridge_verify_url.rstrip('/')}/{schedule.owner_user_id}"
                resp = httpx.get(url, timeout=5.0)
                if resp.status_code == 200:
                    data = resp.json()
                    active = bool(data.get("active", False))
                    roles = [str(r) for r in (data.get("roles") or [])]
                    if not active:
                        return False, roles, "Owner account is disabled or inactive."
                    ctx = AgentUserContext(user_id=schedule.owner_user_id, login_name=schedule.owner_user_id, roles=roles)
                    if not ctx.can_use_template(schedule.template_code):
                        return False, roles, f"Owner no longer holds RBAC permission for {schedule.template_code}."
                    return True, roles, ""
                if resp.status_code in (401, 403, 404):
                    return False, [], f"OpenELIS principal verification returned HTTP {resp.status_code}."
            except Exception as exc:
                logger.warning("Bridge principal verify call failed, falling back: %s", exc)

        # Strategy 2 (M3): live check through de_scope.principal_status() (SECURITY DEFINER; oe_agent_ro has no table access any more)
        if self.db_manager.clinlims_ro_engine is not None:
            try:
                with self.db_manager.clinlims_ro_engine.connect() as conn:
                    row = conn.execute(
                        text("SELECT active, roles FROM de_scope.principal_status(:uid)"),
                        {"uid": str(schedule.owner_user_id)},
                    ).fetchone()
                    if row is None:
                        return False, [], "Owner account no longer exists in OpenELIS."
                    if not bool(row[0]):
                        return False, [], "Owner account is inactive in OpenELIS."
                    live_roles = [str(r).strip() for r in (row[1] or []) if r]
                    self._owner_login_cache[str(schedule.owner_user_id)] = str(row[2] or "")
                    ctx = AgentUserContext(
                        user_id=schedule.owner_user_id,
                        login_name=schedule.owner_user_id,
                        roles=live_roles,
                    )
                    if not ctx.can_use_template(schedule.template_code):
                        return False, live_roles, f"Owner roles revoked for template {schedule.template_code}."
                    return True, live_roles, ""
            except Exception as exc:
                logger.warning("Live principal lookup failed: %s", type(exc).__name__)

        # Strategy 3: Validate stored owner_roles snapshot
        roles = [str(r) for r in (schedule.owner_roles or [])]
        ctx = AgentUserContext(
            user_id=schedule.owner_user_id,
            login_name=schedule.owner_user_id,
            roles=roles,
        )
        if not ctx.can_use_template(schedule.template_code):
            return False, roles, f"Stored owner roles lack permission for {schedule.template_code}."
        return True, roles, ""

    async def execute_schedule_by_id(
        self,
        schedule_id: str,
        *,
        triggered_by: str = "MANUAL",
        caller_ctx: Optional[AgentUserContext] = None,
        db_override: Optional[Session] = None,
    ) -> Dict[str, Any]:
        """Run a schedule with RBAC verification, notification, webhook dispatch, and error isolation."""
        owns_session = db_override is None
        db = db_override or self.db_manager.create_session()
        try:
            schedule = db.execute(
                select(Schedule).where(Schedule.id == schedule_id)
            ).scalar_one_or_none()
            if schedule is None or schedule.status == "DELETED":
                raise AgentError(
                    code="NOT_FOUND",
                    status_code=404,
                    message=f"Schedule {schedule_id} not found.",
                    localized_message="找不到指定的排程任務。",
                )

            if caller_ctx is not None:
                if schedule.owner_user_id != caller_ctx.user_id and not caller_ctx.is_global_admin:
                    raise AgentError(
                        code="RBAC_FORBIDDEN",
                        status_code=403,
                        message="You do not have permission to execute this schedule.",
                        localized_message="您沒有權限執行此排程任務。",
                    )
                require_template_permission(caller_ctx, schedule.template_code)

            started_at = utcnow()
            metrics_registry.inc("schedule_runs_total")

            # Check execution principal before running
            allowed, live_roles, reason = self.verify_execution_principal(schedule)
            if not allowed:
                schedule.status = "PAUSED_AUTH_REVOKED"
                schedule.updated_at = utcnow()
                self.remove_job(schedule.id)
                run_row = ScheduleRun(
                    id=new_uuid(),
                    schedule_id=schedule.id,
                    triggered_by=triggered_by,
                    status="SKIPPED_AUTH",
                    severity="WARNING",
                    summary=f"Schedule paused due to revoked authorization: {reason}",
                    metrics={},
                    error_message=reason,
                    started_at=started_at,
                    finished_at=utcnow(),
                )
                db.add(run_row)
                record_audit_log(
                    db,
                    user_id=schedule.owner_user_id,
                    login_name=schedule.owner_user_id,
                    user_roles=live_roles,
                    action_type="SCHEDULE_RUN",
                    tier=0,
                    tool_name=schedule.template_code,
                    input_summary={"schedule_id": schedule.id, "triggered_by": triggered_by, "reason": reason},
                    outcome="DENIED",
                    error_code="RBAC_FORBIDDEN",
                    commit=False,
                )
                db.commit()
                return serialize_schedule_run(run_row)

            owner_login = self._owner_login_cache.pop(str(schedule.owner_user_id), "") or (caller_ctx.login_name if caller_ctx else "")
            is_demo_owner = owner_login in set(self.settings.demo_logins)
            if is_demo_owner and not self.settings.acl_allow_demo:
                raise AgentError(code="DEMO_DISABLED", status_code=403, message="DEMO account disabled.", localized_message="DEMO 帳號已停用。")
            exec_ctx = AgentUserContext(
                user_id=schedule.owner_user_id,
                login_name=owner_login or schedule.owner_user_id,
                roles=live_roles or (schedule.owner_roles or []),
                locale=caller_ctx.locale if caller_ctx else "en",
                is_demo=is_demo_owner,
                lab_units=([self.settings.demo_unit] if self.settings.demo_unit else []) if is_demo_owner else [],   # OWC1-01
            )

            run_row = ScheduleRun(
                id=new_uuid(),
                schedule_id=schedule.id,
                triggered_by=triggered_by,
                status="RUNNING",
                severity="INFO",
                summary="",
                metrics={},
                started_at=started_at,
            )
            db.add(run_row)
            db.commit()

            try:
                result = self.analytics.run_template(
                    schedule.template_code,
                    exec_ctx,
                    params=schedule.params or {},
                    skip_rbac=True,
                )
                run_row.status = "SUCCESS"
                run_row.severity = result.get("severity", "INFO")
                run_row.summary = result.get("summary_text", "")
                run_row.metrics = result.get("metrics", {})
                run_row.artifact_path = result.get("export_token")
                run_row.finished_at = utcnow()

                # Update next_run_at only on scheduled CRON runs (preserve on MANUAL Run Now)
                if triggered_by == "CRON" or schedule.next_run_at is None:
                    try:
                        schedule.next_run_at = validate_cron_expression(
                            schedule.cron_expr,
                            schedule.timezone,
                            self.settings.min_schedule_interval_minutes,
                        )
                    except Exception:
                        pass
                db.commit()

                # Create in-app notification & push over SSE
                create_notification(
                    db,
                    recipient_user_id=schedule.owner_user_id,
                    schedule_run_id=run_row.id,
                    severity=run_row.severity,
                    title=f"[{schedule.name}] {schedule.template_code}",
                    message=run_row.summary,
                    artifact_id=run_row.artifact_path,
                    commit=True,
                )

                # Dispatch bound webhooks (isolated so webhook failures do not fail the run)
                webhook_ids = schedule.webhook_ids or []
                if webhook_ids:
                    wh_rows = (
                        db.execute(
                            select(Webhook).where(
                                Webhook.id.in_(webhook_ids),
                                Webhook.enabled.is_(True),
                            )
                        )
                        .scalars()
                        .all()
                    )
                    event_type = (
                        "schedule.alert"
                        if schedule.template_code.startswith("MONITOR_")
                        else "schedule.report"
                    )
                    payload = build_webhook_payload(
                        event_type=event_type,
                        severity=run_row.severity,
                        schedule_id=schedule.id,
                        schedule_name=schedule.name,
                        template_code=schedule.template_code,
                        summary=run_row.summary,
                        metrics=run_row.metrics,
                    )
                    for wh in wh_rows:
                        try:
                            await dispatch_webhook_event(
                                db=db,
                                webhook=wh,
                                payload=payload,
                                settings=self.settings,
                                schedule_run_id=run_row.id,
                            )
                        except Exception as wh_exc:
                            logger.warning("Webhook %s dispatch isolated error: %s", wh.id, wh_exc)

                record_audit_log(
                    db,
                    user_id=exec_ctx.user_id,
                    login_name=exec_ctx.login_name,
                    user_roles=exec_ctx.roles,
                    action_type="SCHEDULE_RUN",
                    tier=0,
                    tool_name=schedule.template_code,
                    input_summary={"schedule_id": schedule.id, "triggered_by": triggered_by},
                    outcome="SUCCESS",
                    duration_ms=int((utcnow() - started_at).total_seconds() * 1000),
                    commit=True,
                )
                return serialize_schedule_run(run_row)
            except Exception as exc:
                # Error isolation: capture failure cleanly in schedule_runs
                run_row.status = "FAILED"
                run_row.severity = "WARNING"
                run_row.error_message = str(exc)[:1000]
                run_row.summary = f"Execution failed: {exc}"
                run_row.finished_at = utcnow()
                db.commit()
                record_audit_log(
                    db,
                    user_id=exec_ctx.user_id,
                    login_name=exec_ctx.login_name,
                    user_roles=exec_ctx.roles,
                    action_type="SCHEDULE_RUN",
                    tier=0,
                    tool_name=schedule.template_code,
                    input_summary={"schedule_id": schedule.id, "triggered_by": triggered_by},
                    outcome="FAILED",
                    error_code="INTERNAL_ERROR",
                    duration_ms=int((utcnow() - started_at).total_seconds() * 1000),
                    commit=True,
                )
                return serialize_schedule_run(run_row)
        finally:
            if owns_session:
                db.close()

    def list_schedules_for_user(
        self, db: Session, user_ctx: AgentUserContext
    ) -> List[Dict[str, Any]]:
        stmt = select(Schedule).where(Schedule.status != "DELETED")
        if not user_ctx.is_global_admin:
            stmt = stmt.where(Schedule.owner_user_id == user_ctx.user_id)
        stmt = stmt.order_by(desc(Schedule.created_at))
        rows = db.execute(stmt).scalars().all()
        return [serialize_schedule(r) for r in rows]

    def list_schedule_runs(
        self, db: Session, schedule_id: str, user_ctx: AgentUserContext, limit: int = 50
    ) -> List[Dict[str, Any]]:
        schedule = db.execute(
            select(Schedule).where(Schedule.id == schedule_id)
        ).scalar_one_or_none()
        if schedule is None:
            raise AgentError(
                code="NOT_FOUND",
                status_code=404,
                message=f"Schedule {schedule_id} not found.",
                localized_message="找不到指定的排程任務。",
            )
        if schedule.owner_user_id != user_ctx.user_id and not user_ctx.is_global_admin:
            raise AgentError(
                code="RBAC_FORBIDDEN",
                status_code=403,
                message="You do not have permission to view runs for this schedule.",
                localized_message="您沒有權限檢視此排程的執行紀錄。",
            )
        rows = (
            db.execute(
                select(ScheduleRun)
                .where(ScheduleRun.schedule_id == schedule_id)
                .order_by(desc(ScheduleRun.started_at))
                .limit(max(1, min(limit, 200)))
            )
            .scalars()
            .all()
        )
        return [serialize_schedule_run(r) for r in rows]
