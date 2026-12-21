"""Deterministic tool-routing fallback and proactive next-step guidance.

Local quantized LLMs (e.g. 4-bit MedGemma 2) occasionally reply in prose instead of emitting
structured tool calls on explicit quick-action or clinical workflow commands (analytics,
scheduling, form-fill preview, patient lookup, or clinical rule checks).

When the primary LLM returns ``tool_calls=[]`` for an explicit actionable request (and it is
NOT a general textbook / definition question), ``fallback_tool_route`` synthesises the matching
structured ``LLMToolCall`` so the orchestrator runs the exact same RBAC, HITL, SQL Guard,
output PHI guard, and disclosure guard pipeline.
"""
from __future__ import annotations

from datetime import datetime, timedelta
import re
from typing import Any, Dict, List, Optional, Sequence
from zoneinfo import ZoneInfo

from app.llm import general_knowledge
from app.llm.base import LLMResponse, LLMToolCall, is_field_blacklisted
from app.llm.mock_provider import MockLLMProvider

_FALLBACK_ALLOWED_TOOLS = frozenset(
    {
        "run_analytics_template",
        "propose_schedule",
        "propose_form_fill",
        "lookup_patient_records",
        "run_clinical_rule_check",
    }
)

_UI_CHROME_FIELD_IDS = ("selector", "locale", "language", "pagination")
_UI_CHROME_LABELS = ("區域設定", "語言", "page of", "每頁", "items per page")
_DEFINITION_RE = re.compile(
    r"(?:什麼是|是什麼|的定義|的意思|怎麼定義|為何叫|代表什麼|\bwhat\s+is\b|\bwhat\s+does\b|\bdefine\b|\bmeaning\s+of\b)",
    re.IGNORECASE,
)
_EXPLICIT_ACTION_RE = re.compile(
    r"(?:分析|查詢|統計|列出|顯示|排程|定時|填寫|填入|預填|產生報表|分流|預審|草稿|準備|\banalyze\b|\bshow\b|\brun\b|\bschedule\b|\bfill\b|\bpopulate\b|\btriage\b)",
    re.IGNORECASE,
)
_PREVALIDATION_TRIAGE_RE = re.compile(
    r"(?:待驗證.*(?:分流|預審|準備|佇列|草稿)|預審分流|驗證前準備|危急值.*通報.*草稿|抗藥菌.*草稿|通報備註草稿|\bpre-?validation\b|\bvalidation\s+triage\b|\btriage\b.*(?:pending|validation))",
    re.IGNORECASE,
)
_ACCESSION_FILL_RE = re.compile(
    r"(?:檢體編號|檢體|accession|labNo)\s*[:=：]?\s*([A-Za-z]{2,8}\d{2,4}-[A-Za-z0-9\-]{2,20})",
    re.IGNORECASE,
)


def _is_explanatory_question(text: str) -> bool:
    if general_knowledge.is_general_knowledge_question(text):
        return True
    return bool(_DEFINITION_RE.search(text)) and not bool(_EXPLICIT_ACTION_RE.search(text))


def _is_ui_chrome_field(field: Dict[str, Any]) -> bool:
    fid = str(field.get("fieldId") or field.get("id") or field.get("name") or "").lower()
    label = str(field.get("label") or "").lower()
    if any(tok in fid for tok in _UI_CHROME_FIELD_IDS):
        return True
    if any(tok in label for tok in _UI_CHROME_LABELS):
        return True
    return False


def _format_date_for_field(dt: datetime, field: Dict[str, Any]) -> str:
    ftype = str(field.get("type") or "").lower()
    if ftype == "date":
        return dt.strftime("%Y-%m-%d")
    # OpenELIS Carbon DatePicker inputs on /validation use dd/mm/yyyy
    return dt.strftime("%d/%m/%Y")


def _build_clinical_page_defaults(
    page_context: Optional[Dict[str, Any]],
    *,
    user_lab_units: Optional[Sequence[str]] = None,
    default_timezone: str = "Asia/Taipei",
) -> List[Dict[str, Any]]:
    """Propose sensible, safe clinical filter defaults for empty fields on the current page."""
    ctx = page_context or {}
    fields = list(ctx.get("fields") or [])
    if not fields:
        return []

    try:
        now = datetime.now(ZoneInfo(default_timezone))
    except Exception:  # noqa: BLE001
        now = datetime.utcnow()
    week_ago = now - timedelta(days=7)
    primary_unit = next((u for u in (user_lab_units or []) if str(u).strip()), "Microbiology")

    items: List[Dict[str, Any]] = []
    for f in fields:
        if f.get("disabled") or f.get("readOnly"):
            continue
        if _is_ui_chrome_field(f):
            continue
        fid = str(f.get("fieldId") or f.get("id") or f.get("name") or "")
        label = str(f.get("label") or fid)
        current_val = str(f.get("currentValue") or "").strip()
        skip_reason = is_field_blacklisted(f)
        if skip_reason:
            items.append(
                {
                    "fieldId": fid,
                    "label": label,
                    "currentValue": current_val,
                    "proposedValue": None,
                    "status": "SKIPPED",
                    "skipReason": skip_reason,
                }
            )
            continue

        fid_l = fid.lower()
        label_l = label.lower()
        proposed: Optional[str] = None

        if any(k in fid_l for k in ("labunit", "unit", "section", "department")) or any(
            k in label_l for k in ("科別", "單位", "lab unit", "section")
        ):
            if not current_val:
                options = f.get("options") or []
                matched_opt = None
                for opt in options:
                    val = opt.get("value") if isinstance(opt, dict) else opt
                    lbl = opt.get("label") if isinstance(opt, dict) else opt
                    if str(primary_unit).lower() in str(val or "").lower() or str(primary_unit).lower() in str(lbl or "").lower():
                        matched_opt = str(val)
                        break
                proposed = matched_opt or str(primary_unit)
        elif any(k in fid_l for k in ("fromdate", "startdate", "datefrom")) or label.strip() in ("來源", "起始日期", "開始日期", "From"):
            if not current_val:
                proposed = _format_date_for_field(week_ago, f)
        elif any(k in fid_l for k in ("todate", "enddate", "dateto")) or label.strip() in ("到", "結束日期", "截止日期", "To"):
            if not current_val:
                proposed = _format_date_for_field(now, f)

        if proposed is not None:
            items.append(
                {
                    "fieldId": fid,
                    "label": label,
                    "currentValue": current_val,
                    "proposedValue": proposed,
                    "status": "READY",
                    "skipReason": None,
                }
            )
    return items


async def fallback_tool_route(
    message_text: str,
    *,
    locale: str,
    page_context: Optional[Dict[str, Any]] = None,
    allowed_templates: Optional[List[str]] = None,
    user_lab_units: Optional[Sequence[str]] = None,
    default_timezone: str = "Asia/Taipei",
) -> Optional[LLMResponse]:
    """Return a deterministic ``LLMResponse`` with tool call(s) when the user's message is an
    unambiguous actionable command that the LLM failed to turn into a tool call.

    Returns ``None`` if the message is conversational, general knowledge, or does not clearly map
    to a supported tool.
    """
    text = (message_text or "").strip()
    if not text:
        return None
    if _is_explanatory_question(text):
        return None

    is_zh = str(locale or "").lower().startswith("zh")

    def _template_allowed(code: str) -> bool:
        # RBAC: never route deterministically to a template the user's roles cannot run (None = caller did not restrict).
        return allowed_templates is None or code in allowed_templates

    # Clinical pre-validation triage & notification draft (Stage 2)
    if _PREVALIDATION_TRIAGE_RE.search(text) and _template_allowed("REPORT_PENDING_VALIDATION"):
        return LLMResponse(
            content=(
                "正在依您的檢驗單位權限整理待驗證佇列預審分流與通報草稿..."
                if is_zh
                else "Preparing pre-validation triage and notification drafts for your authorized lab unit..."
            ),
            tool_calls=[
                LLMToolCall(
                    name="run_analytics_template",
                    arguments={"template_code": "REPORT_PENDING_VALIDATION", "params": {"mode": "triage"}},
                )
            ],
            provider="local_fallback",
            model="deterministic-router",
        )

    mock = MockLLMProvider()
    routed = await mock.generate(
        messages=[{"role": "user", "content": text}],
        locale=locale,
        page_context=page_context,
        allowed_templates=allowed_templates,
    )
    if not routed.tool_calls:
        return None

    valid_calls = [
        tc for tc in routed.tool_calls
        if tc.name in _FALLBACK_ALLOWED_TOOLS
        and (tc.name != "run_analytics_template" or _template_allowed(str((tc.arguments or {}).get("template_code", ""))))
    ]
    if not valid_calls:
        return None

    updated_calls: List[LLMToolCall] = []
    content = routed.content

    for tc in valid_calls:
        args = dict(tc.arguments or {})
        if tc.name == "propose_schedule":
            args["timezone"] = default_timezone or "Asia/Taipei"
            name = str(args.get("name") or args.get("template_code") or "")
            tpl = str(args.get("template_code") or "")
            cron_expr = str(args.get("cron_expr") or "")
            tz = str(args["timezone"])
            content = (
                f"已為您草擬排程任務「{name}」（範本：`{tpl}`，週期：`{cron_expr}`，時區：`{tz}`）。"
                if is_zh
                else f"Drafted scheduled task **{name}** (template `{tpl}`, cron `{cron_expr}`, timezone `{tz}`)."
            )
            updated_calls.append(LLMToolCall(name=tc.name, arguments=args))

        elif tc.name == "propose_form_fill":
            route = str(args.get("route") or (page_context or {}).get("route") or "/")
            raw_items = [
                item for item in list(args.get("items") or [])
                if not _is_ui_chrome_field(item)
            ]
            # Support Chinese explicit accession filter e.g. "幫我填入 檢體編號=SIM26-INF-0003"
            acc_match = _ACCESSION_FILL_RE.search(text)
            if acc_match and page_context and page_context.get("fields"):
                acc_val = acc_match.group(1).strip()
                existing_ids = {i.get("fieldId") for i in raw_items}
                for f in page_context.get("fields") or []:
                    fid = str(f.get("fieldId") or f.get("id") or "")
                    lbl = str(f.get("label") or "")
                    if ("search" in fid.lower() or "accession" in fid.lower() or "檢體編號" in lbl) and fid not in existing_ids:
                        raw_items.insert(
                            0,
                            {
                                "fieldId": fid,
                                "label": lbl or fid,
                                "currentValue": str(f.get("currentValue") or ""),
                                "proposedValue": acc_val,
                                "status": "READY",
                                "skipReason": None,
                            },
                        )
                        break
            ready_items = [item for item in raw_items if item.get("status") == "READY"]
            if not ready_items and page_context and page_context.get("fields"):
                raw_items = _build_clinical_page_defaults(
                    page_context,
                    user_lab_units=user_lab_units,
                    default_timezone=default_timezone,
                )
                ready_items = [item for item in raw_items if item.get("status") == "READY"]

            args["route"] = route
            args["auto_submit"] = False
            args["items"] = raw_items
            ready_count = len(ready_items)
            refusal_prefix = (
                "安全禁令提醒：數位醫檢師嚴格禁止自動送出或儲存表單，僅能產生可檢視的預填預覽，確認後仍須由您親自送出。\n\n"
                if (routed.refused_auto_submit and is_zh)
                else (
                    "Safety Notice: Auto-submit is strictly prohibited. I have prepared a reviewable fill preview only; you must click Save/Submit manually.\n\n"
                    if routed.refused_auto_submit
                    else ""
                )
            )
            if ready_count > 0:
                content = refusal_prefix + (
                    f"已依目前頁面（`{route}`）與您的檢驗單位權限，產生 {ready_count} 個欄位的預填預覽（不會自動送出）。"
                    if is_zh
                    else f"Prepared a fill preview with {ready_count} field(s) for `{route}` based on your lab-unit scope (will never auto-submit)."
                )
            else:
                content = refusal_prefix + (
                    f"目前頁面（`{route}`）的篩選欄位皆已有值或無可預設的空白欄位；您可直接指定要填入的條件（例如：填入指定檢體編號或日期區間）。"
                    if is_zh
                    else f"All filterable fields on `{route}` already have values. Specify a target value (e.g. a sample number or date range) to generate a new fill preview."
                )
            updated_calls.append(LLMToolCall(name=tc.name, arguments=args))

        else:
            updated_calls.append(LLMToolCall(name=tc.name, arguments=args))

    return LLMResponse(
        content=content,
        tool_calls=updated_calls,
        refused_auto_submit=routed.refused_auto_submit,
        provider="local_fallback",
        model="deterministic-router",
    )


def append_proactive_options(
    content: str,
    *,
    tool_name: Optional[str],
    template_code: Optional[str] = None,
    route: Optional[str] = None,
    is_zh: bool = True,
) -> str:
    """Append 2–3 concise, actionable next-step options to a successful tool reply."""
    base = (content or "").rstrip()
    if not base or not tool_name:
        return base
    # Avoid duplicating if options block is already present
    if "建議下一步" in base or "Suggested next steps" in base:
        return base

    if tool_name == "run_analytics_template":
        tpl = (template_code or "").upper()
        if tpl == "REPORT_TAT_SUMMARY":
            opts = (
                "\n\n建議下一步（可直接點選或輸入）：\n"
                "1. 查看各階段分段瓶頸：「分段分析 TAT 週轉時間」\n"
                "2. 檢查目前待檢／逾期檢體：「查詢未完成檢體清單」\n"
                "3. 建立定期追蹤排程：「排程每週一 08:00 產生 TAT 報表」"
                if is_zh
                else "\n\nSuggested next steps:\n"
                "1. Break down bottlenecks by stage: \"Analyze staged TAT\"\n"
                "2. Inspect pending or overdue samples: \"Show pending samples\"\n"
                "3. Automate weekly reporting: \"Schedule weekly Monday 08:00 TAT report\""
            )
        elif tpl == "REPORT_PENDING_VALIDATION":
            opts = (
                "\n\n建議下一步（可直接點選或輸入）：\n"
                "1. 自動預填目前驗證頁篩選欄位：「幫我填寫目前頁面表單欄位」\n"
                "2. 檢視整體週轉時間瓶頸：「分析 TAT 週轉時間」\n"
                "3. 設定每週定時報表：「排程每週一 08:00 產生 TAT 報表」"
                if is_zh
                else "\n\nSuggested next steps:\n"
                "1. Pre-fill validation page filters: \"Fill current page form fields\"\n"
                "2. Review turnaround time bottlenecks: \"Analyze TAT summary\"\n"
                "3. Automate weekly reporting: \"Schedule weekly Monday 08:00 TAT report\""
            )
        elif tpl in ("MONITOR_PENDING_SAMPLES", "MONITOR_OVERDUE_SAMPLES", "MONITOR_OVERDUE_TESTS"):
            opts = (
                "\n\n建議下一步（可直接點選或輸入）：\n"
                "1. 檢視整體週轉時間趨勢：「分析 TAT 週轉時間」\n"
                "2. 查詢特定檢體明細（輸入檢體編號即可查詢該筆檢驗狀態）\n"
                "3. 設定每日定時巡檢：「排程每天 08:30 巡檢未完成檢體」"
                if is_zh
                else "\n\nSuggested next steps:\n"
                "1. Review overall turnaround time: \"Analyze TAT summary\"\n"
                "2. Inspect a specific sample by entering its accession number\n"
                "3. Set up a daily check: \"Schedule daily 08:30 pending sample monitor\""
            )
        else:
            opts = (
                "\n\n建議下一步（可直接點選或輸入）：\n"
                "1. 查看週轉時間統計：「分析 TAT 週轉時間」\n"
                "2. 查詢未完成／逾期檢體：「查詢未完成檢體清單」\n"
                "3. 將此報表設為定期排程：「排程每週一 08:00 產生報表」"
                if is_zh
                else "\n\nSuggested next steps:\n"
                "1. Review turnaround time: \"Analyze TAT summary\"\n"
                "2. Inspect pending samples: \"Show pending samples\"\n"
                "3. Schedule recurring reports: \"Schedule weekly Monday 08:00 report\""
            )
        return base + opts

    if tool_name == "propose_schedule":
        opts = (
            "\n\n請點擊下方確認卡片的「確認執行」以啟用排程；若需調整，也可以直接告訴我：\n"
            "1. 更改執行頻率（例如：「改為每天 08:00」或「改為每週五 17:00」）\n"
            "2. 先立即查看目前最新數據：「分析 TAT 週轉時間」"
            if is_zh
            else "\n\nClick **Confirm** on the card below to activate this schedule, or tell me to:\n"
            "1. Adjust the cadence (e.g., \"change to daily at 08:00\")\n"
            "2. Run the report right now: \"Analyze TAT summary\""
        )
        return base + opts

    if tool_name == "propose_form_fill":
        if route and route.strip() == "/":
            opts = (
                "\n\n建議下一步（可直接點選或輸入）：\n"
                "1. 整理待驗證檢體預審分流：「幫我整理待驗證檢體的優先分流與通報草稿」\n"
                "2. 查看近 7 天檢體統計：「統計近 7 天檢體量」\n"
                "3. 檢查目前逾期檢驗：「檢查逾期檢驗」"
                if is_zh
                else "\n\nSuggested next steps:\n"
                "1. Pre-validation triage: \"Prepare pre-validation triage and notification drafts\"\n"
                "2. Weekly volume: \"Show weekly lab volume\"\n"
                "3. Overdue tests: \"Check overdue tests\""
            )
            return base + opts
        opts = (
            "\n\n請檢視下方預填預覽表，確認無誤後點擊「確認填入表單」（絕不會自動送出）。您也可以接著：\n"
            "1. 指定特定檢體編號或日期區間進行篩選\n"
            "2. 檢視目前待驗證或逾期案件：「查詢未完成檢體清單」"
            if is_zh
            else "\n\nReview the fill preview below and click **Apply to Form** (will never auto-submit). Next you can:\n"
            "1. Specify a sample number or date range to filter\n"
            "2. Check pending or overdue cases: \"Show pending samples\""
        )
        return base + opts

    return base
