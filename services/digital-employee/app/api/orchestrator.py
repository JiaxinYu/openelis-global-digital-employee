from __future__ import annotations

import logging
import time
from typing import Any, Dict, List, Optional

from sqlalchemy import asc, desc, select
from sqlalchemy.orm import Session

from app.analytics.templates import AnalyticsEngine
from app.audit.service import record_audit_log
from app.clinical.rule_check_tool import TOOL_NAME as CLINICAL_RULE_CHECK_TOOL
from app.clinical.rule_check_tool import run_clinical_rule_check
from app.core.auth import AgentUserContext, require_template_permission
from app.core.config import Settings
from app.core.errors import AgentError
from app.core.logging import metrics_registry
from app.db.models import Conversation, Message, new_uuid, utcnow
from app.hitl.manager import HITLManager
from app.llm.base import LLMProvider, is_field_blacklisted
from app.scheduler.service import validate_cron_expression
from app.webhook.ssrf import validate_webhook_url

logger = logging.getLogger(__name__)


class AgentOrchestrator:
    """Routes chat turns through LLM -> Tool Whitelist -> RBAC / SQLGuard / HITL -> Audit Log."""

    def __init__(
        self,
        settings: Settings,
        llm_provider: LLMProvider,
        analytics: AnalyticsEngine,
        hitl: HITLManager,
    ) -> None:
        self.settings = settings
        self.llm_provider = llm_provider
        self.analytics = analytics
        self.hitl = hitl

    async def handle_chat(
        self,
        db: Session,
        *,
        user_ctx: AgentUserContext,
        message_text: str,
        conversation_id: Optional[str] = None,
        locale: Optional[str] = None,
        page_context: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        t0 = time.monotonic()
        metrics_registry.inc("chat_requests_total")

        eff_locale = locale or user_ctx.locale or "en"
        if eff_locale.lower().startswith("zh"):
            eff_locale = "zh-TW"
        else:
            eff_locale = "en"
        user_ctx.locale = eff_locale

        # Load or create conversation
        conv: Optional[Conversation] = None
        if conversation_id:
            conv = db.execute(
                select(Conversation).where(
                    Conversation.id == conversation_id,
                    Conversation.user_id == user_ctx.user_id,
                )
            ).scalar_one_or_none()
        if conv is None:
            conv = Conversation(
                id=new_uuid(),
                user_id=user_ctx.user_id,
                locale=eff_locale,
                title=message_text[:80],
                created_at=utcnow(),
                updated_at=utcnow(),
            )
            db.add(conv)
            db.flush()
        else:
            conv.locale = eff_locale
            conv.updated_at = utcnow()

        user_msg = Message(
            id=new_uuid(),
            conversation_id=conv.id,
            role="user",
            content=message_text,
            structured_payload={"page_context": page_context} if page_context else None,
            created_at=utcnow(),
        )
        db.add(user_msg)
        db.commit()

        # Fetch recent conversation history (last 10 messages)
        history_rows = (
            db.execute(
                select(Message)
                .where(Message.conversation_id == conv.id)
                .order_by(asc(Message.created_at))
                .limit(20)
            )
            .scalars()
            .all()
        )
        llm_messages = [{"role": m.role, "content": m.content} for m in history_rows[-10:]]

        llm_resp = await self.llm_provider.generate(
            messages=llm_messages,
            locale=eff_locale,
            page_context=page_context,
            allowed_templates=user_ctx.allowed_templates(),
        )

        final_content = llm_resp.content
        analytics_result: Optional[Dict[str, Any]] = None
        pending_action: Optional[Dict[str, Any]] = None
        form_fill_plan: Optional[Dict[str, Any]] = None
        clinical_rule_check: Optional[Dict[str, Any]] = None
        executed_tool_name: Optional[str] = None

        try:
            for tc in llm_resp.tool_calls:
                executed_tool_name = tc.name
                args = tc.arguments or {}

                if tc.name == "run_analytics_template":
                    template_code = str(args.get("template_code", ""))
                    require_template_permission(user_ctx, template_code)
                    analytics_result = self.analytics.run_template(
                        template_code, user_ctx, params=dict(args.get("params") or {})
                    )
                    final_content = analytics_result["summary_text"]

                elif tc.name == "run_guarded_sql":
                    sql_str = str(args.get("sql", ""))
                    analytics_result = self.analytics.execute_guarded_sql(
                        sql_str,
                        user_ctx,
                        title=str(args.get("title") or "Ad-hoc Guarded SQL"),
                        chart_type=str(args.get("chart_type") or "bar"),
                    )
                    final_content = analytics_result["summary_text"]

                elif tc.name == CLINICAL_RULE_CHECK_TOOL:
                    # Read-only synthetic-fixture rule check; own permission constant, no write-back to OE.
                    clinical_rule_check = run_clinical_rule_check(
                        db, self.settings, user_ctx, dict(args), locale=eff_locale
                    )
                    final_content = clinical_rule_check["summary_text"]

                elif tc.name == "propose_schedule":
                    template_code = str(args.get("template_code", ""))
                    require_template_permission(user_ctx, template_code)
                    cron_expr = str(args.get("cron_expr", ""))
                    tz = str(args.get("timezone") or self.settings.default_timezone)
                    validate_cron_expression(
                        cron_expr, tz, self.settings.min_schedule_interval_minutes
                    )
                    name = str(args.get("name") or template_code)
                    pending_action = self.hitl.create_pending_action(
                        db,
                        user_ctx=user_ctx,
                        tier=2,
                        action_type="SCHEDULE_CREATE",
                        summary=f"Create schedule '{name}' ({template_code}, cron: {cron_expr})",
                        payload={
                            "name": name,
                            "template_code": template_code,
                            "cron_expr": cron_expr,
                            "timezone": tz,
                            "params": dict(args.get("params") or {}),
                            "webhook_ids": list(args.get("webhook_ids") or []),
                        },
                        conversation_id=conv.id,
                    )

                elif tc.name == "propose_webhook":
                    if not user_ctx.can_manage_webhooks():
                        raise AgentError(
                            code="RBAC_FORBIDDEN",
                            status_code=403,
                            message="Global Administrator role is required to register webhooks.",
                            localized_message="需要系統管理員權限才能建立 Webhook。",
                        )
                    target_url = str(args.get("target_url", ""))
                    validate_webhook_url(target_url, self.settings)
                    name = str(args.get("name") or "Webhook")
                    pending_action = self.hitl.create_pending_action(
                        db,
                        user_ctx=user_ctx,
                        tier=2,
                        action_type="WEBHOOK_CREATE",
                        summary=f"Register webhook '{name}' -> {target_url}",
                        payload={"name": name, "target_url": target_url, "enabled": True},
                        conversation_id=conv.id,
                    )

                elif tc.name == "propose_form_fill":
                    route = str(args.get("route") or (page_context or {}).get("route") or "/")
                    if not user_ctx.can_fill_page(route):
                        raise AgentError(
                            code="RBAC_FORBIDDEN",
                            status_code=403,
                            message=f"User role does not have permission to fill forms on '{route}'.",
                            localized_message=f"目前角色權限不足，無法操作頁面 {route} 的表單。",
                        )
                    sanitized_items = self._sanitize_form_fill_items(list(args.get("items") or []))
                    form_fill_plan = {
                        "route": route,
                        "auto_submit": False,  # Hard security invariant
                        "items": sanitized_items,
                    }
                    pending_action = self.hitl.create_pending_action(
                        db,
                        user_ctx=user_ctx,
                        tier=1,
                        action_type="FORM_FILL",
                        summary=f"Fill {sum(1 for i in sanitized_items if i.get('status') == 'READY')} form field(s) on {route} (No Auto-Submit)",
                        payload=form_fill_plan,
                        conversation_id=conv.id,
                    )
        except AgentError as exc:
            duration_ms = int((time.monotonic() - t0) * 1000)
            record_audit_log(
                db,
                user_id=user_ctx.user_id,
                login_name=user_ctx.login_name,
                user_roles=user_ctx.roles,
                action_type="CHAT_TOOL_CALL",
                tier=0,
                tool_name=executed_tool_name,
                input_summary={"conversation_id": conv.id, "message_len": len(message_text)},
                outcome="DENIED" if exc.status_code in (400, 403) else "FAILED",
                error_code=exc.code,
                duration_ms=duration_ms,
                client_ip=user_ctx.client_ip,
                commit=True,
            )
            raise

        structured: Dict[str, Any] = {
            "analytics": analytics_result,
            "pending_action": pending_action,
            "form_fill_plan": form_fill_plan,
            "links": llm_resp.links,
            "refused_auto_submit": llm_resp.refused_auto_submit,
            "provider": llm_resp.provider,
            "model": llm_resp.model,
        }
        if clinical_rule_check is not None:  # additive key only when the tool ran (existing payloads unchanged)
            structured["clinical_rule_check"] = clinical_rule_check

        assistant_msg = Message(
            id=new_uuid(),
            conversation_id=conv.id,
            role="assistant",
            content=final_content,
            structured_payload=structured,
            created_at=utcnow(),
        )
        db.add(assistant_msg)

        duration_ms = int((time.monotonic() - t0) * 1000)
        record_audit_log(
            db,
            user_id=user_ctx.user_id,
            login_name=user_ctx.login_name,
            user_roles=user_ctx.roles,
            action_type="CHAT",
            tier=0,
            tool_name=executed_tool_name or "chat",
            input_summary={
                "conversation_id": conv.id,
                "locale": eff_locale,
                "redacted_phi_count": llm_resp.redacted_phi_count,
            },
            confirmation_action_id=pending_action["action_id"] if pending_action else None,
            outcome="SUCCESS",
            duration_ms=duration_ms,
            client_ip=user_ctx.client_ip,
            commit=False,
        )
        db.commit()

        response: Dict[str, Any] = {
            "conversation_id": conv.id,
            "message_id": assistant_msg.id,
            "role": "assistant",
            "content": final_content,
            "analytics": analytics_result,
            "pending_action": pending_action,
            "form_fill_plan": form_fill_plan,
            "links": llm_resp.links,
            "refused_auto_submit": llm_resp.refused_auto_submit,
            "provider": llm_resp.provider,
            "model": llm_resp.model,
            "created_at": assistant_msg.created_at.isoformat(),
        }
        if clinical_rule_check is not None:
            response["clinical_rule_check"] = clinical_rule_check
        return response

    @staticmethod
    def _sanitize_form_fill_items(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        cleaned: List[Dict[str, Any]] = []
        for item in items:
            skip = item.get("skipReason") or is_field_blacklisted(item)
            if skip:
                cleaned.append(
                    {
                        "fieldId": str(item.get("fieldId") or ""),
                        "label": str(item.get("label") or item.get("fieldId") or ""),
                        "currentValue": str(item.get("currentValue") or ""),
                        "proposedValue": None,
                        "status": "SKIPPED",
                        "skipReason": str(skip),
                    }
                )
            else:
                cleaned.append(
                    {
                        "fieldId": str(item.get("fieldId") or ""),
                        "label": str(item.get("label") or item.get("fieldId") or ""),
                        "currentValue": str(item.get("currentValue") or ""),
                        "proposedValue": str(item.get("proposedValue") or ""),
                        "status": "READY",
                        "skipReason": None,
                    }
                )
        return cleaned

    def list_conversations(
        self,
        db: Session,
        user_ctx: AgentUserContext,
        conversation_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        stmt = select(Conversation).where(Conversation.user_id == user_ctx.user_id)
        if conversation_id:
            stmt = stmt.where(Conversation.id == conversation_id)
        stmt = stmt.order_by(desc(Conversation.updated_at)).limit(30)
        convs = db.execute(stmt).scalars().all()

        items: List[Dict[str, Any]] = []
        for c in convs:
            msgs = (
                db.execute(
                    select(Message)
                    .where(Message.conversation_id == c.id)
                    .order_by(asc(Message.created_at))
                    .limit(100)
                )
                .scalars()
                .all()
            )
            items.append(
                {
                    "id": c.id,
                    "user_id": c.user_id,
                    "locale": c.locale,
                    "title": c.title,
                    "created_at": c.created_at.isoformat() if c.created_at else None,
                    "updated_at": c.updated_at.isoformat() if c.updated_at else None,
                    "messages": [
                        {
                            "id": m.id,
                            "role": m.role,
                            "content": m.content,
                            "structured_payload": m.structured_payload,
                            "created_at": m.created_at.isoformat() if m.created_at else None,
                        }
                        for m in msgs
                    ],
                }
            )
        return {"conversations": items}
