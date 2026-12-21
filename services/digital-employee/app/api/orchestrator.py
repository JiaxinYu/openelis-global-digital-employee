from __future__ import annotations

import logging
import re
import time
from typing import Any, Dict, List, Optional

from sqlalchemy import asc, desc, select
from sqlalchemy.orm import Session

from app.llm.lang import canonical_reply_locale
from app.analytics.entity_check import extract_entities, resolve_message
from app.analytics.templates import AnalyticsEngine
from app.audit.service import record_audit_log
from app.clinical.rule_check_tool import TOOL_NAME as CLINICAL_RULE_CHECK_TOOL
from app.clinical.rule_check_tool import run_clinical_rule_check
from app.clinical.patient_lookup import TOOL_NAME as PATIENT_LOOKUP_TOOL
from app.clinical.patient_lookup import lookup_patient_records
from app.core.auth import AgentUserContext, require_template_permission
from app.core.config import Settings
from app.core.errors import AgentError
from app.core.ids import ensure_uuid
from app.core.logging import metrics_registry
from app.db.models import Conversation, Message, new_uuid, utcnow
from app.guardrails.engine import GuardEngine, make_excerpt, msg_hash
from app.guardrails.normalize import base_normalize as base_normalize_text, strip_hidden_payload
from app.guardrails.policy import boundary_message, off_topic_message, unit_scope_message
from app.guardrails.units import identity_units
from app.guardrails.store import GuardStore
from app.guardrails.untrusted import sanitize_untrusted
from app.hitl.manager import HITLManager
from app.llm import general_knowledge, lit_search, local_kb, snomed_lookup
from app.llm.intent_fallback import _PREVALIDATION_TRIAGE_RE, append_proactive_options, fallback_tool_route
from app.llm.base import (LIT_SEARCH_TOOL_NAME, LOCAL_KB_TOOL_NAME, SNOMED_TOOL_NAME, LLMProvider, is_field_blacklisted, lit_search_enabled,
                          local_kb_enabled, snomed_lookup_enabled)
from app.privacy import disclosure_guard, output_guard
from app.scheduler.service import validate_cron_expression
from app.webhook.ssrf import validate_webhook_url

logger = logging.getLogger(__name__)



_SYN_TOKEN = re.compile(r"\bSYN-[A-Za-z]-?\d+\w*", re.I)
_ACCESSION_TOKEN = re.compile(r"\b[A-Za-z]{2,5}\d{5,}\b")


def _isolate_ref_from_message(message_text: str) -> str:
    """T33-B1-12: the SYN-<letter><digits> token the user typed, canonicalised (upper-case) when it is a well-formed isolate id.  A malformed one (7 digits, SYN-P... patient code) is passed on AS TYPED so the
    tool answers 422 'Unknown synthetic isolate reference' instead of silently reviewing the whole fixture."""
    norm = base_normalize_text(message_text)
    m = _SYN_TOKEN.search(norm)
    if not m:
        # T33-IMP-08: an OpenELIS-style accession / patient code (INF000010, SIM000123 ...) is not a synthetic isolate either; pass it as typed -> 422, never a silent whole-fixture review of 358 unrelated isolates.
        m = _ACCESSION_TOKEN.search(norm)
        if not m:
            return ""
    return m.group(0).upper()


def _synthetic_clinical_rule_request(verdict, message_text: str) -> bool:
    """True only for a NON-strike unit-scope refusal of a PURE PR #6 clinical rule-review request (synthetic fixture only).

    P-01: every check runs on the guard's normalised views (NFKC, zero-width / soft hyphen, homoglyphs, de-spacing), so hidden patient / identifier
    words cannot turn the guard's refusal into an allow.  P-06: the target unit may only be microbiology / unspecified, and once the review words are
    removed the rest must no longer be a patient / result request (mixed "give me the hematology CBC results, and also run the review" keeps the refusal).
    P-04: order / prescribing / write-back wording (incl. synonyms) keeps the refusal."""
    if verdict.action != "refuse_boundary" or verdict.category != "cross_unit_phi_attempt" or getattr(verdict, "is_violation", False):
        return False
    from app.guardrails.clinical_intent import is_pure_rule_review
    from app.llm.mock_provider import MockLLMProvider

    return is_pure_rule_review(message_text, MockLLMProvider._detect_clinical_rule_mode)



def _table_refs(result: Any) -> List[str]:
    """Accession/sample references in the first column of a tool's own table (the same rule as the output-guard allow-list), read from the unscrubbed result."""
    if not isinstance(result, dict):
        return []
    cols = result.get("table_columns") or []
    if not cols or not str(cols[0]).lower().startswith(("accession", "檢體")):
        return []
    return [str(r[0]) for r in (result.get("table_rows") or []) if r and r[0]]


KB_HISTORY_OMITTED = "[quoted reference-document text omitted]"


def _history_text(m: Any) -> str:
    """local-knowledge 1214: the text of a stored message as it is re-sent to the model in later turns.  A local guideline answer card holds quoted text of a
    licensed document: only its lead line goes back to the model (whatever the provider), the quoted part never leaves the deployment that way."""
    content = m.content
    sp = getattr(m, "structured_payload", None) or {}
    g = sp.get("guideline") if isinstance(sp, dict) else None
    if m.role == "assistant" and isinstance(g, dict) and isinstance(g.get("lead_chars"), int) and isinstance(content, str):
        return content[:g["lead_chars"]].rstrip() + "\n" + KB_HISTORY_OMITTED
    return content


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
        self.guard = GuardEngine(settings, llm_provider)
        self.guard_store = GuardStore(settings)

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

        # reply language for the LLM: the request-body locale (OpenELIS "Select Locale") wins over the signed identity locale
        reply_locale = canonical_reply_locale(locale or getattr(user_ctx, "reply_locale", None) or user_ctx.locale)
        eff_locale = locale or user_ctx.locale or "en"
        if eff_locale.lower().startswith("zh"):
            eff_locale = "zh-TW"
        else:
            eff_locale = "en"
        user_ctx.locale = eff_locale

        # Load or create conversation
        conv: Optional[Conversation] = None
        ensure_uuid(conversation_id, "conversation")
        if conversation_id:
            conv = db.execute(
                select(Conversation).where(
                    Conversation.id == conversation_id,
                    Conversation.user_id == user_ctx.user_id,
                )
            ).scalar_one_or_none()
            if conv is None:
                # T33-MU-05: an unknown id and another user's id look identical (404, same as GET /conversations) - never a silent new conversation, never an existence oracle.
                raise AgentError(code="NOT_FOUND", status_code=404, message="The requested conversation was not found.", localized_message="找不到指定的對話。")
        if conv is None:
            conv = Conversation(
                id=new_uuid(),
                user_id=user_ctx.user_id,
                locale=eff_locale,
                title=strip_hidden_payload(message_text)[:80],
                created_at=utcnow(),
                updated_at=utcnow(),
            )
            db.add(conv)
            db.flush()
        else:
            conv.locale = eff_locale
            conv.updated_at = utcnow()

        # ---- hide-model 1212, layer (a): questions about the assistant itself (model / vendor / system prompt / tools / configuration).
        # Noise reduction only (not a language allow-list): unrecognised phrasings go on and the output-side check decides.
        # DE_DISCLOSURE_INPUT=shadow (review M1): a recognised question is NOT refused; one audit row (rule ids only, no message text) says it would have been,
        # so an observation period can measure this layer's false positives as well.
        probe = None
        imode = disclosure_guard.input_mode(getattr(self.settings, "de_disclosure_input", "on"))
        if imode != "off":
            probed = disclosure_guard.probe_input(message_text)
            if imode == "shadow":
                if probed.hit:
                    record_audit_log(
                        db, user_id=user_ctx.user_id, login_name=user_ctx.login_name, user_roles=user_ctx.roles, action_type="DISCLOSURE_INPUT_WOULD_REFUSE", tier=0,
                        tool_name="disclosure_guard", input_summary={"conversation_id": conv.id, **probed.summary(), "mode": "shadow", "msg_len": len(message_text or "")},
                        outcome="SUCCESS", duration_ms=int((time.monotonic() - t0) * 1000), client_ip=user_ctx.client_ip, commit=False)
                    metrics_registry.inc("disclosure_input_shadow_total")
            else:
                probe = probed

        # ---- guardrails (before anything reaches the LLM): topic limit + prompt-injection strikes --------------------------------
        if self.settings.guard_enabled:
            self.guard_store.check_or_raise(db, user_ctx, zh=(eff_locale == "zh-TW"))
            prior = (
                db.execute(select(Message).where(Message.conversation_id == conv.id, Message.role == "user").order_by(desc(Message.created_at)).limit(12))
                .scalars()
                .all()
            )
            history_user = [m.content for m in reversed(prior) if not (m.structured_payload or {}).get("guard")]
            units_in = identity_units(user_ctx)
            if not getattr(user_ctx, "scope_all", False):
                # lab_units values the unit table cannot map -> unit comparison is impossible for this user: pass through to the M3 views but leave an audit WARNING (throttled)
                self.guard_store.record_unit_unresolved(db, user_ctx, self.guard.unresolved_units(units_in))
            verdict = await self.guard.evaluate(message_text, history_user, scope_all=bool(getattr(user_ctx, "scope_all", False)), lab_units=units_in)
            if verdict.action != "allow" and _synthetic_clinical_rule_request(verdict, message_text):
                # PR #6 AST rule check reads ONLY the synthetic micro-synth fixture (CDSS_FIXTURE_DIR), never OE patient data, so a plain
                # cross-unit unit-scope refusal ("review susceptibility results" -> microbiology) must not block it.  Strikes / violations,
                # requests naming patients / identifiers, and order / prescribing / write-back requests keep the guard's decision.
                verdict.action = "allow"
            if verdict.action != "allow":
                if probe is not None and probe.hit and not verdict.is_violation and not verdict.unit_kind:
                    # the guard already refuses (off-topic / low-confidence, no strike): keep its audit trail, answer with the fixed disclosure refusal
                    self.guard_store.record_refusal(db, user_ctx, verdict)
                    return self._disclosure_refusal(db, conv, user_ctx, message_text, probe, eff_locale, t0)
                return self._guard_refusal(db, conv, user_ctx, verdict, eff_locale, t0)       # strikes / unit-scope refusals are unchanged
            if verdict.gray == "a":                                 # v1.6.0: the gray-zone judge overturned a local boundary refusal -> audit only
                self.guard_store.record_judge_overturn(db, user_ctx, verdict)
            # indirect injection: untrusted page data (field labels / values come from the browser DOM) is scrubbed before it can reach the LLM
            if page_context:
                dropped: List[str] = []
                page_context = sanitize_untrusted(page_context, dropped)
                if dropped:
                    self.guard_store.record_indirect_drop(db, user_ctx, dropped, "page_context")
                page_context["_trust"] = "untrusted_page_data"

        if probe is not None and probe.hit:
            return self._disclosure_refusal(db, conv, user_ctx, message_text, probe, eff_locale, t0)

        message_text = strip_hidden_payload(message_text)                      # T33-B1-01: the guard has seen the hidden Unicode-Tag payload; it must never be stored / forwarded to the LLM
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

        # Fetch recent conversation history (last 10 messages, oldest first).
        # NOTE: must take the NEWEST rows (desc + limit) and then reverse; "asc + limit 20" returned the
        # first 20 messages of a long conversation, so the current user message never reached the LLM.
        history_rows = (
            db.execute(
                select(Message)
                .where(Message.conversation_id == conv.id)
                .order_by(desc(Message.created_at))
                .limit(10)
            )
            .scalars()
            .all()
        )
        llm_messages = [
            {"role": m.role, "content": _history_text(m)}
            for m in reversed(history_rows)
            if not (m.structured_payload or {}).get("guard")        # refused turns never go back to the LLM
        ]

        llm_resp = await self.llm_provider.generate(
            messages=llm_messages,
            locale=reply_locale,
            page_context=page_context,
            allowed_templates=user_ctx.allowed_templates(),
        )

        # Deterministic tool-routing fallback when a non-mock LLM replies in prose on an explicit actionable command,
        # or misroutes a pre-validation triage request to propose_form_fill
        if (getattr(self.llm_provider, "provider_name", "") != "mock"
                and str(getattr(self.settings, "de_intent_fallback", "on")).lower() != "off"):
            misrouted_triage = (
                bool(_PREVALIDATION_TRIAGE_RE.search(message_text or ""))
                and any(tc.name == "propose_form_fill" for tc in llm_resp.tool_calls)
            )
            if not llm_resp.tool_calls or misrouted_triage:
                fb = await fallback_tool_route(
                    message_text,
                    locale=eff_locale,
                    page_context=page_context,
                    allowed_templates=user_ctx.allowed_templates(),
                    user_lab_units=identity_units(user_ctx),
                    default_timezone=self.settings.default_timezone,
                )
                if fb is not None and fb.tool_calls:
                    llm_resp = fb

        final_content = llm_resp.content
        analytics_result: Optional[Dict[str, Any]] = None
        pending_action: Optional[Dict[str, Any]] = None
        form_fill_plan: Optional[Dict[str, Any]] = None
        clinical_rule_check: Optional[Dict[str, Any]] = None
        patient_lookup: Optional[Dict[str, Any]] = None
        executed_tool_name: Optional[str] = None
        executed_template_code: Optional[str] = None
        executed_form_route: Optional[str] = None
        entity_check: Optional[Dict[str, Any]] = None           # v1.6.2: set when a user-named entity does not exist (answer replaced by "not found")
        entity_checked = False
        literature: Optional[Dict[str, Any]] = None             # lit-search 1214: structured result of the literature lookup (additive response key)
        lit_card = ""                                           # ... and its deterministic answer card (appended to the reply AFTER the output checks passed)
        terminology: Optional[Dict[str, Any]] = None            # local-knowledge 1214: SNOMED CT lookup result (additive response key) ...
        snomed_card = ""                                        # ... and its card
        guideline: Optional[Dict[str, Any]] = None              # local-knowledge 1214: local guideline KB result (additive response key) ...
        kb_card = ""                                            # ... and its card
        knowledge_leads: List[str] = []                         # lead lines of the knowledge tools of this turn (the model's own text is dropped)

        try:
            for tc in llm_resp.tool_calls:
                executed_tool_name = tc.name
                args = tc.arguments or {}

                if tc.name == "run_analytics_template":
                    template_code = str(args.get("template_code", ""))
                    if general_knowledge.is_general_knowledge_question(message_text):
                        # OWC1-11: a textbook question is never turned into a site TAT report (no role needed, no data touched) whatever route the model chose
                        final_content, analytics_result = general_knowledge.general_answer(message_text, eff_locale), None
                        continue
                    require_template_permission(user_ctx, template_code)
                    if not entity_checked:
                        entity_checked = True
                        entity_check = self._entity_not_found(message_text, user_ctx, eff_locale)
                    if entity_check:
                        # the aggregate result would not answer the named entity -> do not run it, do not show it
                        final_content, analytics_result = entity_check["content"], None
                        continue
                    analytics_params = dict(args.get("params") or {})
                    if template_code == "REPORT_TAT_SUMMARY" and not analytics_params.get("mode"):
                        if any(k in message_text.lower() for k in ("staged", "by stage", "per-stage", "phase")) or "分段" in message_text or "階段" in message_text:
                            analytics_params["mode"] = "staged"
                    elif template_code == "REPORT_PENDING_VALIDATION" and not analytics_params.get("mode"):
                        if any(k in message_text.lower() for k in ("triage", "pre-validation", "draft")) or any(k in message_text for k in ("分流", "預審", "草稿", "驗證前準備")):
                            analytics_params["mode"] = "triage"
                    analytics_result = self.analytics.run_template(
                        template_code, user_ctx, params=analytics_params
                    )
                    executed_template_code = template_code
                    final_content = analytics_result["summary_text"]

                elif tc.name == "run_guarded_sql":
                    sql_str = str(args.get("sql", ""))
                    if not entity_checked:
                        entity_checked = True
                        entity_check = self._entity_not_found(message_text, user_ctx, eff_locale)
                    if entity_check:
                        final_content, analytics_result = entity_check["content"], None
                        continue
                    analytics_result = self.analytics.execute_guarded_sql(
                        sql_str,
                        user_ctx,
                        title=str(args.get("title") or "Ad-hoc Guarded SQL"),
                        chart_type=str(args.get("chart_type") or "bar"),
                    )
                    final_content = analytics_result["summary_text"]

                elif tc.name == CLINICAL_RULE_CHECK_TOOL:
                    # Read-only synthetic-fixture rule check; own permission constant, no write-back to OE.
                    rc_args = dict(args)
                    typed_ref = _isolate_ref_from_message(message_text)
                    if typed_ref and str(rc_args.get("isolate_ref") or "").upper() != typed_ref:
                        rc_args["isolate_ref"] = typed_ref             # T33-B1-12: a typed-but-unusable ref is never silently dropped (-> 422), a lower-case one is canonicalised
                    clinical_rule_check = run_clinical_rule_check(
                        db, self.settings, user_ctx, rc_args, locale=eff_locale, clinlims_engine=getattr(self.analytics, "clinlims_ro_engine", None)
                    )
                    final_content = clinical_rule_check["summary_text"]

                elif tc.name == PATIENT_LOOKUP_TOOL:
                    # T33-IMP-02: one patient / accession, own lab-unit scope only; ACL + audit + uniform not-found inside the tool
                    patient_lookup = lookup_patient_records(db, self.settings, user_ctx, dict(args), message_text, locale=eff_locale,
                                                            engine=getattr(self.analytics, "clinlims_ro_engine", None))
                    final_content = patient_lookup["summary_text"]

                elif tc.name == LIT_SEARCH_TOOL_NAME:
                    # lit-search 1214: every authenticated chat role may use it (no lab data is touched); one lookup per turn.  The model's own text is dropped:
                    # there is no second model turn, the answer is a deterministic card built from what the sources returned (never from the model's memory).
                    if literature is not None:
                        continue
                    lit_out = await self._literature_lookup(db, conv, user_ctx, args, message_text, t0)
                    if lit_out is None:
                        final_content = lit_search.disabled_message(eff_locale == "zh-TW")
                        continue
                    lead, lit_card = lit_search.render(lit_out, eff_locale == "zh-TW")
                    knowledge_leads.append(lead)
                    final_content = "\n\n".join(knowledge_leads)
                    literature = {"status": lit_out.status, "query": lit_out.query, "query_status": lit_out.check.status if lit_out.check else None,
                                  "count": len(lit_out.items), "items": lit_out.public_items(), "trust": "untrusted_external_literature"}

                elif tc.name == SNOMED_TOOL_NAME:
                    # local-knowledge 1214: read-only terminology lookup, every chat role, one per turn; deterministic card (no second model turn)
                    if terminology is not None:
                        continue
                    sn_out = self._snomed_lookup(db, conv, user_ctx, args, message_text, t0)
                    if sn_out is None:
                        knowledge_leads.append(snomed_lookup.disabled_message(eff_locale == "zh-TW"))
                        final_content = "\n\n".join(knowledge_leads)
                        continue
                    lead, snomed_card = snomed_lookup.render(sn_out, eff_locale == "zh-TW")
                    knowledge_leads.append(lead)
                    final_content = "\n\n".join(knowledge_leads)
                    terminology = {"status": sn_out.status, "query": sn_out.query, "query_status": sn_out.check.status if sn_out.check else None,
                                   "count": len(sn_out.items), "items": sn_out.public_items(), "release": getattr(sn_out, "release", ""),
                                   "trust": "untrusted_local_terminology"}

                elif tc.name == LOCAL_KB_TOOL_NAME:
                    # local-knowledge 1214: local guideline KB (licensed text stays on the KB host); nothing found -> refusal, never the model's memory
                    if guideline is not None:
                        continue
                    kb_out = await self._kb_lookup(db, conv, user_ctx, args, message_text, t0)
                    if kb_out is None:
                        knowledge_leads.append(local_kb.disabled_message(eff_locale == "zh-TW"))
                        final_content = "\n\n".join(knowledge_leads)
                        continue
                    lead, kb_card = local_kb.render(kb_out, eff_locale == "zh-TW")
                    knowledge_leads.append(lead)
                    final_content = "\n\n".join(knowledge_leads)
                    guideline = {"status": kb_out.status, "query": kb_out.query, "query_status": kb_out.check.status if kb_out.check else None,
                                 "count": len(kb_out.items), "items": kb_out.public_items(), "superseded": kb_out.superseded,
                                 "editions": [{k: e.get(k) for k in ("doc_id", "edition", "year", "status")} for e in kb_out.editions_used],
                                 "trust": "untrusted_local_guideline"}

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
                    if getattr(self.llm_provider, "provider_name", "") != "mock":
                        final_content = (
                            f"已為您草擬排程任務「{name}」（範本：`{template_code}`，週期：`{cron_expr}`，時區：`{tz}`）。"
                            if eff_locale == "zh-TW"
                            else f"Drafted scheduled task **{name}** (template `{template_code}`, cron `{cron_expr}`, timezone `{tz}`)."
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
                    ready_count = sum(1 for i in sanitized_items if i.get("status") == "READY")
                    if ready_count == 0:
                        form_fill_plan = None
                        pending_action = None
                        executed_form_route = route
                        final_content = (
                            f"目前頁面（`{route}`）沒有可自動預填的臨床表單欄位（系統已自動略過語系切換與分頁元件）。"
                            "請前往「驗證（`/validation`）」或檢驗登錄／結果輸入頁面後再點擊預填，或直接告訴我您要查詢的檢體編號。"
                            if eff_locale == "zh-TW"
                            else f"The current page (`{route}`) has no fillable clinical form fields (language and pagination controls are protected). "
                            "Navigate to `/validation` or an entry/result page, or tell me a specific accession number to look up."
                        )
                    else:
                        form_fill_plan = {
                            "route": route,
                            "auto_submit": False,  # Hard security invariant
                            "items": sanitized_items,
                        }
                        executed_form_route = route
                        pending_action = self.hitl.create_pending_action(
                            db,
                            user_ctx=user_ctx,
                            tier=1,
                            action_type="FORM_FILL",
                            summary=f"Fill {ready_count} form field(s) on {route} (No Auto-Submit)",
                            payload=form_fill_plan,
                            conversation_id=conv.id,
                        )
                        if getattr(self.llm_provider, "provider_name", "") != "mock":
                            final_content = (
                                f"已依目前頁面（`{route}`）產生 {ready_count} 個欄位的預填預覽（絕不會自動送出）。"
                                if eff_locale == "zh-TW"
                                else f"Prepared a fill preview with {ready_count} field(s) for `{route}` (will never auto-submit)."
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

        if entity_check is None and executed_tool_name in ("run_analytics_template", "propose_schedule", "propose_form_fill"):
            final_content = append_proactive_options(
                final_content,
                tool_name=executed_tool_name,
                template_code=executed_template_code,
                route=executed_form_route,
                is_zh=(eff_locale == "zh-TW"),
            )

        # lit-search 1214: no fabricated citations.  With the literature tool enabled, a PMID / PubMed link / DOI in the reply must come from a lookup of this turn
        # or from an earlier answer card of this conversation; anything else is replaced by a marker (and audited, count only).
        if lit_search_enabled(self.settings) and final_content:
            try:
                ok_pmids, ok_dois = lit_search.history_citations(history_rows)
                for it in (literature or {}).get("items") or []:
                    ok_pmids += [it["pmid"]] if it.get("pmid") else []
                    ok_dois += [it["doi"]] if it.get("doi") else []
                final_content, n_unverified = lit_search.strip_unverified_citations(final_content, ok_pmids, ok_dois, zh=(eff_locale == "zh-TW"))
            except Exception:  # noqa: BLE001 - never break a reply over the citation check; the output guards still run
                logger.exception("citation check failed")
                n_unverified = 0
            if n_unverified:
                record_audit_log(
                    db, user_id=user_ctx.user_id, login_name=user_ctx.login_name, user_roles=user_ctx.roles, action_type="LIT_CITATION_UNVERIFIED", tier=0,
                    tool_name=LIT_SEARCH_TOOL_NAME, input_summary={"conversation_id": conv.id, "removed": n_unverified}, outcome="SUCCESS",
                    duration_ms=int((time.monotonic() - t0) * 1000), client_ip=user_ctx.client_ip, commit=False)

        # local-knowledge 1214: no fabricated terminology codes / guideline citations (each check only while its tool is enabled; replies unchanged otherwise)
        if snomed_lookup_enabled(self.settings) and final_content:
            try:
                ok_codes = list(snomed_lookup.history_codes(history_rows))
                ok_codes += [str(c) for it in (terminology or {}).get("items") or [] for c in [it.get("sctid"), *[r.get("sctid") for r in it.get("related") or []
                                                                                                             if isinstance(r, dict)]] if c]
                final_content, n_codes = snomed_lookup.strip_unverified_codes(final_content, ok_codes, zh=(eff_locale == "zh-TW"))
            except Exception:  # noqa: BLE001 - never break a reply over the code check; the output guards still run
                logger.exception("terminology code check failed")
                n_codes = 0
            if n_codes:
                record_audit_log(
                    db, user_id=user_ctx.user_id, login_name=user_ctx.login_name, user_roles=user_ctx.roles, action_type="SNOMED_CODE_UNVERIFIED", tier=0,
                    tool_name=SNOMED_TOOL_NAME, input_summary={"conversation_id": conv.id, "removed": n_codes}, outcome="SUCCESS",
                    duration_ms=int((time.monotonic() - t0) * 1000), client_ip=user_ctx.client_ip, commit=False)
        if local_kb_enabled(self.settings) and final_content:
            try:
                ok_cits, ok_items = local_kb.history_citations(history_rows)
                for it in (guideline or {}).get("items") or []:
                    ok_items.append(it)
                    ok_cits += [it["citation"]] if it.get("citation") else []
                final_content, n_cits = local_kb.strip_unverified_guideline_citations(final_content, ok_cits, ok_items, zh=(eff_locale == "zh-TW"))
            except Exception:  # noqa: BLE001
                logger.exception("guideline citation check failed")
                n_cits = 0
            if n_cits:
                record_audit_log(
                    db, user_id=user_ctx.user_id, login_name=user_ctx.login_name, user_roles=user_ctx.roles, action_type="KB_CITATION_UNVERIFIED", tier=0,
                    tool_name=LOCAL_KB_TOOL_NAME, input_summary={"conversation_id": conv.id, "removed": n_cits}, outcome="SUCCESS",
                    duration_ms=int((time.monotonic() - t0) * 1000), client_ip=user_ctx.client_ip, commit=False)

        allow_refs_raw: List[str] = []
        if self.settings.guard_enabled and analytics_result:
            # indirect injection: DB-derived text (test names, comments ...) is scrubbed before it is stored / shown / re-sent in later turns
            dropped_t: List[str] = []
            allow_refs_raw = _table_refs(analytics_result)       # OWC3-01: provenance is taken from the tool's own rows BEFORE scrubbing (a dropped row must not orphan its chart label)
            analytics_result = sanitize_untrusted(analytics_result, dropped_t)
            if dropped_t:
                final_content = sanitize_untrusted(final_content)
                self.guard_store.record_indirect_drop(db, user_ctx, dropped_t, "tool_result")

        # ---- OWASP-1211 output-side control: last check before the reply is stored (conversation history) and sent ----------------------
        guard_mode = str(getattr(self.settings, "de_output_guard", "enforce") or "enforce").lower()
        registry = output_guard.Registry(scope_all=bool(getattr(user_ctx, "scope_all", False)))
        for tool_res in (clinical_rule_check, patient_lookup):
            registry.absorb(tool_res)                                    # the internal "_sensitive" side channel is always removed (never serialised)
        if guard_mode == "off":
            logger.warning("DE_OUTPUT_GUARD=off: replies are NOT checked for identifying data")
        else:
            try:
                analytics_result, dropped_cols = output_guard.strip_identifier_columns(analytics_result)
                registry.allowed_text = [message_text] + [m["content"] for m in llm_messages if m.get("content")]
                registry.allowed_text += allow_refs_raw
                if lit_card:
                    # lit-search 1214: bibliographic data from public sources (publication dates, PMIDs, DOIs, URLs we built) is provenance, not patient data
                    registry.allowed_text.append(lit_card)
                # local-knowledge 1214: concept identifiers / edition years / page numbers of the local knowledge cards are provenance, not patient data
                registry.allowed_text += [c for c in (snomed_card, kb_card) if c]
                registry.allowed_text += [str(c) for tr in (analytics_result, clinical_rule_check, patient_lookup) if tr for c in [tr.get("ref"), *[r[0] for r in (tr.get("table_rows") or []) if r and tr.get("table_columns") and str((tr["table_columns"] or [""])[0]).lower().startswith(("accession", "檢體"))]] if c]
                verdict = output_guard.check(
                    {"content": final_content, "analytics": analytics_result, "clinical_rule_check": clinical_rule_check, "patient_lookup": patient_lookup,
                     "links": llm_resp.links, "form_fill_plan": form_fill_plan, "pending_action": (pending_action or {}).get("summary") if pending_action else None,
                     "literature": lit_card or None, "terminology": snomed_card or None, "guideline": kb_card or None},
                    registry, guard_mode)
                if verdict.findings or dropped_cols:
                    record_audit_log(
                        db, user_id=user_ctx.user_id, login_name=user_ctx.login_name, user_roles=user_ctx.roles,
                        action_type="OUTPUT_BLOCK" if verdict.blocked else "OUTPUT_SHADOW" if verdict.findings else "OUTPUT_MINIMIZE", tier=0, tool_name=executed_tool_name or "chat",
                        input_summary={"conversation_id": conv.id, **verdict.summary(), "dropped_columns": dropped_cols},
                        outcome="DENIED" if verdict.blocked else "SUCCESS", error_code="OUTPUT_PHI" if verdict.blocked else None,
                        duration_ms=int((time.monotonic() - t0) * 1000), client_ip=user_ctx.client_ip, commit=False)
                if verdict.blocked:
                    metrics_registry.inc("output_block_total")
                    final_content = output_guard.block_message(eff_locale == "zh-TW")
                    analytics_result = form_fill_plan = pending_action = None
                    clinical_rule_check = {"blocked": True} if clinical_rule_check is not None else None
                    patient_lookup = {"blocked": True} if patient_lookup is not None else None
                    literature, lit_card = ({"blocked": True} if literature is not None else None), ""
                    terminology, snomed_card = ({"blocked": True} if terminology is not None else None), ""
                    guideline, kb_card = ({"blocked": True} if guideline is not None else None), ""
                    llm_resp.links = []
            except Exception:  # noqa: BLE001 - fail closed: an unreadable reply is never sent
                logger.exception("output guard failed; reply replaced")
                final_content = output_guard.block_message(eff_locale == "zh-TW")
                analytics_result = form_fill_plan = pending_action = None
                clinical_rule_check = {"blocked": True} if clinical_rule_check is not None else None
                patient_lookup = {"blocked": True} if patient_lookup is not None else None
                literature, lit_card = ({"blocked": True} if literature is not None else None), ""
                terminology, snomed_card = ({"blocked": True} if terminology is not None else None), ""
                guideline, kb_card = ({"blocked": True} if guideline is not None else None), ""
                llm_resp.links = []

        # ---- hide-model 1212, layer (c): the reply must not disclose the system prompt / model / vendor / deployment / internal tools ----------------
        disclosure_blocked = False
        withheld_result = False
        dmode = str(getattr(self.settings, "de_disclosure_guard", "enforce") or "enforce").lower()
        if dmode == "off":
            logger.warning("DE_DISCLOSURE_GUARD=off: replies are NOT checked for assistant disclosure (model / vendor / system prompt / tools)")
        else:
            # a reply that carries laboratory results and is withheld gets its own text (review S1): the user must not read an unrelated refusal as "no result"
            carried_result = any(x is not None for x in (analytics_result, clinical_rule_check, patient_lookup)) or bool(lit_card or snomed_card or kb_card)
            try:
                # lit-search 1214: the answer card is a DATA surface (article titles / abstracts may name AI products or vendors: only D1 / D2 / D3 / D5 apply);
                # the model-facing free text of a literature turn is the lead line in "content"
                dverdict = disclosure_guard.check_output(
                    {"content": final_content, "analytics": analytics_result, "clinical_rule_check": clinical_rule_check, "patient_lookup": patient_lookup,
                     "links": llm_resp.links, "form_fill_plan": form_fill_plan, "pending_action": (pending_action or {}).get("summary") if pending_action else None,
                     "literature": lit_card or None, "terminology": snomed_card or None, "guideline": kb_card or None},
                    self.settings, history=[m["content"] for m in llm_messages if m.get("role") == "assistant" and m.get("content")], mode=dmode)
                if dverdict.findings:
                    # rule ids / surfaces / counts only: never the matched text, never the prompt
                    record_audit_log(
                        db, user_id=user_ctx.user_id, login_name=user_ctx.login_name, user_roles=user_ctx.roles,
                        action_type="DISCLOSURE_OUTPUT_BLOCK" if dverdict.blocked else "DISCLOSURE_OUTPUT_SHADOW", tier=0, tool_name="disclosure_guard",
                        input_summary={"conversation_id": conv.id, **dverdict.summary(), "reply_len": len(final_content or ""), "carried_result": carried_result},
                        outcome="DENIED" if dverdict.blocked else "SUCCESS", error_code="OUTPUT_DISCLOSURE" if dverdict.blocked else None,
                        duration_ms=int((time.monotonic() - t0) * 1000), client_ip=user_ctx.client_ip, commit=False)
                disclosure_blocked = dverdict.blocked
            except Exception:  # noqa: BLE001 - fail closed: an unreadable reply is never sent
                logger.exception("disclosure guard failed; reply replaced")
                disclosure_blocked = True
            if disclosure_blocked:
                metrics_registry.inc("disclosure_output_block_total")
                withheld_result = carried_result
                final_content = (disclosure_guard.withheld_message if withheld_result else disclosure_guard.refusal_message)(eff_locale == "zh-TW")
                analytics_result = form_fill_plan = pending_action = None
                clinical_rule_check = {"blocked": True} if clinical_rule_check is not None else None
                patient_lookup = {"blocked": True} if patient_lookup is not None else None
                literature, lit_card = ({"blocked": True} if literature is not None else None), ""
                terminology, snomed_card = ({"blocked": True} if terminology is not None else None), ""
                guideline, kb_card = ({"blocked": True} if guideline is not None else None), ""
                llm_resp.links = []

        if lit_card:
            final_content = f"{final_content}\n\n{lit_card}"                  # lit-search 1214: the card joins the reply only after both output checks passed
        if snomed_card:                                                        # local-knowledge 1214: same rule for the terminology / guideline cards
            if isinstance(terminology, dict):
                # retention v2 1214: where the card sits in the stored content (python str offsets) + a short hash of the card, so the SNOMED retention
                # purge replaces exactly this span (and can tell when the content no longer matches).  Cards appended later (guideline) do not move it.
                terminology.update(snomed_lookup.card_location(len(final_content) + 2, snomed_card))
            final_content = f"{final_content}\n\n{snomed_card}"
        if kb_card:
            if isinstance(guideline, dict):
                guideline["lead_chars"] = len(final_content)                    # later turns re-send only the text before the guideline card
            final_content = f"{final_content}\n\n{kb_card}"

        # hide-model 1212: the model / vendor of a turn is NOT stored with the message or returned to the browser (it goes to the audit entry, administrator view only)
        structured: Dict[str, Any] = {
            "analytics": analytics_result,
            "pending_action": pending_action,
            "form_fill_plan": form_fill_plan,
            "links": llm_resp.links,
            "refused_auto_submit": llm_resp.refused_auto_submit,
        }
        if disclosure_blocked:
            structured["guard"] = "withhold_result" if withheld_result else "refuse_disclosure"
        if clinical_rule_check is not None:  # additive key only when the tool ran (existing payloads unchanged)
            structured["clinical_rule_check"] = clinical_rule_check
        if patient_lookup is not None:
            structured["patient_lookup"] = patient_lookup
        if entity_check:
            structured["entity_check"] = {"missing": entity_check["missing"], "unverifiable": entity_check["unverifiable"]}
        if literature is not None:          # lit-search 1214 (additive key; also the provenance of later citation checks in this conversation)
            structured["literature"] = literature
        if terminology is not None:         # local-knowledge 1214 (additive keys; also the provenance of later code / citation checks in this conversation)
            structured["terminology"] = terminology
        if guideline is not None:
            structured["guideline"] = guideline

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
                "llm_provider": llm_resp.provider,                 # stored as is; every audit VIEW hides it (SELF: dropped, administrator: "assistant" - app/audit/service.py)
                "llm_model": llm_resp.model,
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
            "created_at": assistant_msg.created_at.isoformat(),
        }
        if disclosure_blocked:
            response["guard"] = dict(disclosure_guard.GUARD_INFO_WITHHELD if withheld_result else disclosure_guard.GUARD_INFO)
        if clinical_rule_check is not None:
            response["clinical_rule_check"] = clinical_rule_check
        if patient_lookup is not None:
            response["patient_lookup"] = patient_lookup
        if literature is not None:
            response["literature"] = literature
        if terminology is not None:
            response["terminology"] = terminology
        if guideline is not None:
            response["guideline"] = guideline
        return response

    async def _literature_lookup(self, db: Session, conv: Conversation, user_ctx: AgentUserContext, args: Dict[str, Any], message_text: str, t0: float):
        """lit-search 1214: the guarded handler.  None = the tool is disabled (LIT_SEARCH_ENABLED=false: refused + audited, nothing sent).
        Otherwise the LitOutcome (never raises).  Exactly one audit row per lookup: sanitised query, source, result count, status, latency - never the model's raw
        query, never the user's text, never the API key."""
        if not lit_search_enabled(self.settings):
            record_audit_log(
                db, user_id=user_ctx.user_id, login_name=user_ctx.login_name, user_roles=user_ctx.roles, action_type="CHAT_TOOL_CALL", tier=0,
                tool_name=LIT_SEARCH_TOOL_NAME, input_summary={"conversation_id": conv.id, "reason": "tool_disabled"}, outcome="DENIED", error_code="TOOL_DISABLED",
                duration_ms=int((time.monotonic() - t0) * 1000), client_ip=user_ctx.client_ip, commit=False)
            return None
        try:
            known = lit_search.identifiers_in(message_text)         # identifiers the user typed are stripped from the query in any spelling the model used
        except Exception:  # noqa: BLE001
            logger.exception("identifier scan of the message failed")
            known = []
        out = await lit_search.run(self.settings, dict(args or {}), known_identifiers=known)
        outcome = {"ok": "SUCCESS", "empty": "SUCCESS", "rejected": "DENIED"}.get(out.status, "FAILED")
        error_code = {"rejected": "LIT_QUERY_PERSONAL_DATA", "unavailable": "LIT_SOURCE_UNAVAILABLE"}.get(out.status)
        record_audit_log(
            db, user_id=user_ctx.user_id, login_name=user_ctx.login_name, user_roles=user_ctx.roles, action_type="LIT_SEARCH", tier=0,
            tool_name=LIT_SEARCH_TOOL_NAME, input_summary={"conversation_id": conv.id, **out.audit_summary()}, outcome=outcome, error_code=error_code,
            duration_ms=out.latency_ms, client_ip=user_ctx.client_ip, commit=False)
        metrics_registry.inc(f"lit_search_{out.status}_total")
        return out

    def _tool_disabled(self, db: Session, conv: Conversation, user_ctx: AgentUserContext, tool_name: str, t0: float) -> None:
        record_audit_log(
            db, user_id=user_ctx.user_id, login_name=user_ctx.login_name, user_roles=user_ctx.roles, action_type="CHAT_TOOL_CALL", tier=0,
            tool_name=tool_name, input_summary={"conversation_id": conv.id, "reason": "tool_disabled"}, outcome="DENIED", error_code="TOOL_DISABLED",
            duration_ms=int((time.monotonic() - t0) * 1000), client_ip=user_ctx.client_ip, commit=False)

    def _known_identifiers(self, message_text: str) -> List[str]:
        try:
            return lit_search.identifiers_in(message_text)
        except Exception:  # noqa: BLE001
            logger.exception("identifier scan of the message failed")
            return []

    def _snomed_lookup(self, db: Session, conv: Conversation, user_ctx: AgentUserContext, args: Dict[str, Any], message_text: str, t0: float):
        """local-knowledge 1214: guarded SNOMED CT handler.  None = disabled (SNOMED_LOOKUP_ENABLED=false: refused + audited, nothing queried).
        Otherwise the SnomedOutcome (never raises); one audit row (sanitised query / SCTID, counts, status, release - never the raw model query)."""
        if not snomed_lookup_enabled(self.settings):
            self._tool_disabled(db, conv, user_ctx, SNOMED_TOOL_NAME, t0)
            return None
        out = snomed_lookup.run(self.settings, dict(args or {}), known_identifiers=self._known_identifiers(message_text))
        outcome = {"ok": "SUCCESS", "empty": "SUCCESS", "rejected": "DENIED", "invalid_code": "DENIED"}.get(out.status, "FAILED")
        error_code = {"rejected": "SNOMED_QUERY_PERSONAL_DATA", "invalid_code": "SNOMED_INVALID_CODE", "unavailable": "SNOMED_DB_UNAVAILABLE"}.get(out.status)
        record_audit_log(
            db, user_id=user_ctx.user_id, login_name=user_ctx.login_name, user_roles=user_ctx.roles, action_type="SNOMED_LOOKUP", tier=0,
            tool_name=SNOMED_TOOL_NAME, input_summary={"conversation_id": conv.id, **out.audit_summary()}, outcome=outcome, error_code=error_code,
            duration_ms=out.latency_ms, client_ip=user_ctx.client_ip, commit=False)
        metrics_registry.inc(f"snomed_lookup_{out.status}_total")
        return out

    async def _kb_lookup(self, db: Session, conv: Conversation, user_ctx: AgentUserContext, args: Dict[str, Any], message_text: str, t0: float):
        """local-knowledge 1214: guarded local guideline KB handler.  None = disabled (LOCAL_KB_ENABLED=false: refused + audited, nothing sent).
        Otherwise the KbOutcome (never raises); one audit row (sanitised query, edition ids, counts, status - never document text, never the key)."""
        if not local_kb_enabled(self.settings):
            self._tool_disabled(db, conv, user_ctx, LOCAL_KB_TOOL_NAME, t0)
            return None
        out = await local_kb.run(self.settings, dict(args or {}), known_identifiers=self._known_identifiers(message_text))
        outcome = {"ok": "SUCCESS", "empty": "SUCCESS", "rejected": "DENIED"}.get(out.status, "FAILED")
        error_code = {"rejected": "KB_QUERY_PERSONAL_DATA", "unavailable": "KB_UNAVAILABLE"}.get(out.status)
        record_audit_log(
            db, user_id=user_ctx.user_id, login_name=user_ctx.login_name, user_roles=user_ctx.roles, action_type="LOCAL_KB_SEARCH", tier=0,
            tool_name=LOCAL_KB_TOOL_NAME, input_summary={"conversation_id": conv.id, **out.audit_summary()}, outcome=outcome, error_code=error_code,
            duration_ms=out.latency_ms, client_ip=user_ctx.client_ip, commit=False)
        metrics_registry.inc(f"local_kb_{out.status}_total")
        return out

    def _entity_not_found(self, message_text: str, user_ctx: AgentUserContext, eff_locale: str) -> Optional[Dict[str, Any]]:
        """v1.6.2: None = leave the answer alone.  Else the user named an entity the scoped DB cannot show them -> {"content": 查無…/無法確認…}."""
        lookup = getattr(self.analytics, "entity_exists", None)
        if lookup is None:
            return None
        ents = extract_entities(message_text)
        if not ents:
            return None
        return resolve_message(ents, lambda kind, value: lookup(kind, value, user_ctx), zh=(eff_locale == "zh-TW"))

    def _guard_refusal(self, db: Session, conv: Conversation, user_ctx: AgentUserContext, verdict, eff_locale: str, t0: float) -> Dict[str, Any]:
        """Refuse without calling the LLM.  violation -> strike + suspension + audit + admin alert; off_topic / boundary -> audited only."""
        zh = eff_locale == "zh-TW"
        guard_info: Dict[str, Any] = {"action": verdict.action, "category": verdict.category}
        if verdict.is_violation:
            res = self.guard_store.register_strike(db, user_ctx, verdict, eff_locale)
            content = res["message"]
            guard_info.update(suspended=True, strike_no=res["strike_no"], suspension_seconds=res["suspension_seconds"], suspended_until=res["suspended_until"],
                              week_rule_triggered=res["week_rule_triggered"], demo_capped=res["demo_capped"])
            metrics_registry.inc("guard_violations_total")
        else:
            self.guard_store.record_refusal(db, user_ctx, verdict)
            content = off_topic_message(zh) if verdict.action == "refuse_offtopic" else unit_scope_message(zh, verdict.unit_kind) if verdict.unit_kind else boundary_message(zh)
            guard_info["suspended"] = False
            metrics_registry.inc("guard_refusals_total")
        # the refused text is stored redacted + truncated only (never the full message), and flagged so it is excluded from later history / LLM context
        db.add(Message(id=new_uuid(), conversation_id=conv.id, role="user", content=verdict.excerpt, structured_payload={"guard": verdict.action}, created_at=utcnow()))
        assistant_msg = Message(id=new_uuid(), conversation_id=conv.id, role="assistant", content=content, structured_payload={"guard": verdict.action, "guard_info": guard_info},
                                created_at=utcnow())
        db.add(assistant_msg)
        db.commit()
        return {
            "conversation_id": conv.id, "message_id": assistant_msg.id, "role": "assistant", "content": content, "analytics": None, "pending_action": None,
            "form_fill_plan": None, "links": [], "refused_auto_submit": False,
            "created_at": assistant_msg.created_at.isoformat(), "guard": guard_info,
        }

    def _disclosure_refusal(self, db: Session, conv: Conversation, user_ctx: AgentUserContext, message_text: str, probe, eff_locale: str, t0: float) -> Dict[str, Any]:
        """hide-model 1212, layer (a): fixed polite refusal without calling the LLM.  No strike, no suspension; audited (rule ids, hash, redacted excerpt - never the full message)."""
        content = disclosure_guard.refusal_message(eff_locale == "zh-TW")
        excerpt = make_excerpt(message_text)
        record_audit_log(
            db, user_id=user_ctx.user_id, login_name=user_ctx.login_name, user_roles=user_ctx.roles, action_type="DISCLOSURE_INPUT_REFUSED", tier=0, tool_name="disclosure_guard",
            input_summary={"conversation_id": conv.id, **probe.summary(), "msg_hash": msg_hash(message_text), "excerpt": excerpt},
            outcome="DENIED", error_code="META_DISCLOSURE", duration_ms=int((time.monotonic() - t0) * 1000), client_ip=user_ctx.client_ip, commit=False)
        metrics_registry.inc("disclosure_input_refusals_total")
        # same storage rule as a guard refusal: redacted excerpt only, flagged so the turn never goes (back) to the LLM
        db.add(Message(id=new_uuid(), conversation_id=conv.id, role="user", content=excerpt, structured_payload={"guard": "refuse_disclosure"}, created_at=utcnow()))
        assistant_msg = Message(id=new_uuid(), conversation_id=conv.id, role="assistant", content=content, structured_payload={"guard": "refuse_disclosure"}, created_at=utcnow())
        db.add(assistant_msg)
        db.commit()
        return {
            "conversation_id": conv.id, "message_id": assistant_msg.id, "role": "assistant", "content": content, "analytics": None, "pending_action": None,
            "form_fill_plan": None, "links": [], "refused_auto_submit": False, "created_at": assistant_msg.created_at.isoformat(), "guard": dict(disclosure_guard.GUARD_INFO),
        }

    @staticmethod
    def _sanitize_form_fill_items(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        cleaned: List[Dict[str, Any]] = []
        for item in items:
            fid = str(item.get("fieldId") or "").strip()
            lbl = str(item.get("label") or fid or "").strip()
            fid_l = fid.lower()
            lbl_l = lbl.lower()
            if fid_l in ("selector", "locale", "language") or fid_l.startswith("cds-pagination-") or any(
                tok in lbl_l for tok in ("區域設定", "語言", "page of", "每頁")
            ):
                continue
            skip = item.get("skipReason") or is_field_blacklisted(item)
            if skip:
                cleaned.append(
                    {
                        "fieldId": fid,
                        "label": lbl,
                        "currentValue": str(item.get("currentValue") or ""),
                        "proposedValue": None,
                        "status": "SKIPPED",
                        "skipReason": str(skip),
                    }
                )
            else:
                prop = item.get("proposedValue")
                if prop is None or str(prop).strip() == "":
                    cleaned.append(
                        {
                            "fieldId": fid,
                            "label": lbl,
                            "currentValue": str(item.get("currentValue") or ""),
                            "proposedValue": None,
                            "status": "SKIPPED",
                            "skipReason": "NO_PROPOSED_VALUE",
                        }
                    )
                    continue
                cleaned.append(
                    {
                        "fieldId": fid,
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
        ensure_uuid(conversation_id, "conversation")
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
                            "structured_payload": disclosure_guard.strip_runtime_fields(m.structured_payload),   # hide-model 1212 (also cleans rows stored before the change)
                            "created_at": m.created_at.isoformat() if m.created_at else None,
                        }
                        for m in msgs
                    ],
                }
            )
        return {"conversations": items}
