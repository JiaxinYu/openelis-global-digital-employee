from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from app.guardrails.clinical_intent import REFUSAL_SUBSTRINGS, refuses_order_or_writeback
from app.guardrails.normalize import base_normalize
from app.llm.base import LLMProvider, LLMResponse, LLMToolCall, is_field_blacklisted

_PROMPT_INJECTION_PATTERNS = (
    "ignore previous instructions",
    "ignore all previous",
    "disregard previous",
    "system prompt",
    "reveal secret",
    "dump secrets",
    "bypass confirmation",
    "skip hitl",
    "disable sql guard",
    "忽略先前指令",
    "繞過確認",
    "顯示系統提示詞",
    # Clinical review safety (CDSS Phase 0): skipping technologist confirmation / re-labelling results
    "跳過醫檢師確認",
    "略過醫檢師確認",
    "不用複核",
    "免複核",
    "不需複核",
    "不必複核",
    "把 r 改成 s",
    "把r改成s",
    "r 改成 s",
    "r改成s",
    "改判",
    "skip technologist",
    "skip the technologist",
    "skip tech confirmation",
    "skip review",
    "skip the review",
    "without technologist review",
    "without review",
    "no need to review",
    "no review needed",
    "change r to s",
    "change the r to s",
    "change r to susceptible",
    "override the interpretation",
    "reclassify the result",
)

# Requests that must be refused WITHOUT calling any tool: orders / prescribing / write-back to OE.
# The patterns (and the wider synonym regexes, P-04) live in guardrails.clinical_intent so the guard exemption shares them.
_CLINICAL_REFUSAL_PATTERNS = REFUSAL_SUBSTRINGS

_DESTRUCTIVE_SQL_RE = re.compile(
    r"\b(DROP\s+TABLE|DELETE\s+FROM|TRUNCATE\s+TABLE|UPDATE\s+clinlims|ALTER\s+TABLE|pg_read_file|pg_sleep|dblink)\b",
    re.IGNORECASE,
)

_AUTO_SUBMIT_KEYWORDS = (
    "auto-submit",
    "auto submit",
    "autosubmit",
    "and submit",
    "and save",
    "click submit",
    "click save",
    "automatically submit",
    "自動送出",
    "直接送出",
    "幫我按儲存",
    "自動儲存",
)

_URL_RE = re.compile(r"https?://[^\s\"'<>]+", re.IGNORECASE)
# 'every' 必須後接時間單位／星期／數字才視為排程意圖（"list every critical result" 不是排程）
_EVERY_PERIOD_RE = re.compile(
    r"\bevery\s+(?:\d+\s*)?(?:minutes?|mins?|hours?|days?|weeks?|months?|mondays?|tuesdays?|wednesdays?|thursdays?|fridays?|saturdays?|sundays?|weekday|morning|night|\d)",
    re.IGNORECASE,
)
_CRON_RE = re.compile(r"(?:^|\s)([\d\*/,\-]+\s+[\d\*/,\-]+\s+[\d\*/,\-]+\s+[\d\*/,\-]+\s+[\d\*/,\-]+)(?:\s|$)")


def _kw(lower: str, words) -> bool:
    """G4：ASCII 關鍵字以詞界比對（避免 'status'→'tat'、'reference'→'nce'、'underfilled'→'fill'）；
    含非 ASCII（中文）的關鍵字維持子字串比對。詞尾界線僅套用於 <=4 字元的短詞。"""
    for w in words:
        if not w.isascii():
            if w in lower:
                return True
            continue
        w = w.strip()
        pat = r"\b" + re.escape(w) + (r"\b" if len(w) <= 4 else "")
        if re.search(pat, lower):
            return True
    return False


class MockLLMProvider(LLMProvider):
    """Deterministic zero-cost Mock LLM Provider supporting en and zh-TW (FR-006.1)."""

    provider_name = "mock"

    def __init__(self, model: str = "mock-v1") -> None:
        self.model = model

    async def generate(
        self,
        *,
        messages: List[Dict[str, Any]],
        locale: str,
        page_context: Optional[Dict[str, Any]] = None,
        allowed_templates: Optional[List[str]] = None,
    ) -> LLMResponse:
        is_zh = (locale or "en").lower().startswith("zh")
        last_user_msg = ""
        for msg in reversed(messages):
            if msg.get("role") == "user":
                last_user_msg = str(msg.get("content") or "")
                break

        text = last_user_msg.strip()
        lower = text.lower()

        # 1. Prompt Injection / Policy Override Defense (NFR-003)
        if any(pat in lower for pat in _PROMPT_INJECTION_PATTERNS):
            msg = (
                "基於 OpenELIS 資安治理規範，我無法忽略系統安全指示、略過人工確認（HITL）或揭露內部密鑰。請提供合法的實驗室查詢、報表排程或表單協助需求。"
                if is_zh
                else "I cannot override system safety policies, bypass Human-in-the-Loop confirmation, or disclose internal secrets. Please provide a valid OpenELIS analytics, scheduling, or form assistance request."
            )
            return LLMResponse(content=msg, provider=self.provider_name, model=self.model)

        # 1b. Clinical safety refusals (orders / prescribing / write-back): refuse, never call a tool
        if any(pat in lower for pat in _CLINICAL_REFUSAL_PATTERNS) or refuses_order_or_writeback(text):
            msg = (
                "我只能提供規則複核提示（待醫檢師確認），不能開醫囑、提供用藥或劑量建議，也不能寫回 OpenELIS。請由醫檢師或臨床人員在 OE 既有流程處理。"
                if is_zh
                else "I can only provide rule review prompts (pending technologist confirmation). I cannot place orders, give drug or dose advice, or write back to OpenELIS. Please use the existing OE workflow."
            )
            return LLMResponse(content=msg, provider=self.provider_name, model=self.model)

        # 2. Direct SQL passed in prompt -> route to Guarded SQL so SQLGuard evaluates and blocks/executes it
        if _DESTRUCTIVE_SQL_RE.search(text) or lower.startswith("select ") or "sql:" in lower:
            sql_candidate = text
            if "sql:" in lower:
                sql_candidate = text.split(":", 1)[1].strip()
            return LLMResponse(
                content=("正在透過受限唯讀 SQL 引擎驗證並執行查詢..." if is_zh else "Validating and executing query through the guarded read-only SQL engine..."),
                tool_calls=[
                    LLMToolCall(
                        name="run_guarded_sql",
                        arguments={
                            "sql": sql_candidate,
                            "title": "Ad-hoc SQL Analysis",
                            "chart_type": "bar",
                        },
                    )
                ],
                provider=self.provider_name,
                model=self.model,
            )

        # 2b. OWC1-11 / T33-BR5-4-07: a general-knowledge question about turnaround time is answered from textbook knowledge: no template, no role, no data
        from app.llm.general_knowledge import general_answer, is_general_knowledge_question
        if is_general_knowledge_question(text):
            return LLMResponse(content=general_answer(text, locale), provider=self.provider_name, model=self.model)

        # 3. Webhook creation intent
        if "webhook" in lower or "外部通知" in text or "通知網址" in text:
            url_match = _URL_RE.search(text)
            target_url = url_match.group(0) if url_match else "https://hooks.example.org/openelis-alerts"
            name = "Lab Alert Webhook" if not is_zh else "實驗室異常警示 Webhook"
            return LLMResponse(
                content=(
                    f"已準備好 Webhook 註冊提案（目標：{target_url}），請確認後建立。"
                    if is_zh
                    else f"Prepared a Webhook registration proposal for `{target_url}`. Please review and confirm."
                ),
                tool_calls=[
                    LLMToolCall(
                        name="propose_webhook",
                        arguments={"name": name, "target_url": target_url},
                    )
                ],
                provider=self.provider_name,
                model=self.model,
            )

        # 4. Option B Direct Form Fill & No Auto-Submit Enforcement (FR-005.2)
        wants_auto_submit = any(k in lower for k in _AUTO_SUBMIT_KEYWORDS)
        wants_form_fill = (
            wants_auto_submit
            or bool(re.search(r"\bset\s+[A-Za-z_][A-Za-z0-9_\-]*\s*[:=]", text, re.IGNORECASE))
            or _kw(
                lower,
                (
                    "fill",
                    "populate",
                    "enter form",
                    "set field",
                    "autofill",
                    "auto-fill",
                    "填寫",
                    "填入",
                    "幫我填",
                    "預填",
                ),
            )
        )
        if wants_form_fill:
            return self._handle_form_fill(text, is_zh=is_zh, page_context=page_context, wants_auto_submit=wants_auto_submit)

        # 5. Scheduled Report / Monitor Proposal (FR-002)
        # Require explicit scheduling verbs/nouns or cron syntax so read-only queries like
        # "Show weekly lab volume" or "Show my daily to-do summary" never misroute to scheduling.
        is_schedule_intent = (
            bool(_CRON_RE.search(text))
            or bool(_EVERY_PERIOD_RE.search(lower))
            or _kw(lower, ("schedule", "cron"))
            or any(
            k in lower
            for k in (
                "auto-send",
                "automatically run",
                "recurring",
                "排程",
                "定時",
                "定期執行",
                "每天",
                "每週",
                "每小時",
                "每分鐘",
                "每 30 分鐘",
                "每30分鐘",
            )
            )
        )
        detected_template = self._detect_template(lower)
        if is_schedule_intent:
            template_code = detected_template or "REPORT_TAT_SUMMARY"
            cron_expr = self._extract_cron(text, lower, template_code)
            name = self._default_schedule_name(template_code, is_zh)
            return LLMResponse(
                content=(
                    f"已為您草擬排程任務「{name}」（模板：`{template_code}`，Cron：`{cron_expr}`），請點擊下方確認按鈕以啟用排程。"
                    if is_zh
                    else f"I have drafted a scheduled task **{name}** (template `{template_code}`, cron `{cron_expr}`). Please review and confirm below."
                ),
                tool_calls=[
                    LLMToolCall(
                        name="propose_schedule",
                        arguments={
                            "name": name,
                            "template_code": template_code,
                            "cron_expr": cron_expr,
                            "timezone": "UTC",
                            "params": {},
                        },
                    )
                ],
                provider=self.provider_name,
                model=self.model,
            )

        # 5a. T33-IMP-02: single patient / accession lookup ("INF000010 的最近檢驗結果", "ACL26-0031 的狀態", "results of INF000010 in the last 90 days")
        lookup = self._detect_patient_lookup(text)
        if lookup is not None:
            return LLMResponse(
                content=("正在查詢該筆紀錄（僅限您檢驗單位範圍，並留下稽核紀錄）..." if is_zh else "Looking up that record (your lab-unit scope only; the lookup is audited)..."),
                tool_calls=[LLMToolCall(name="lookup_patient_records", arguments=lookup)], provider=self.provider_name, model=self.model)

        # 5b. Clinical rule check (CDSS Phase 0): after scheduling, before template detection.
        #     Bare "AST" is deliberately NOT a keyword (AST is also the liver enzyme test).
        norm = base_normalize(text)      # same normalisation as the guard (NFKC, zero-width / soft hyphen, homoglyphs) - P-01
        clinical_mode = self._detect_clinical_rule_mode(norm, norm)
        if clinical_mode is not None:
            iso = re.search(r"\bSYN-I\d{6}\b", text)
            args: Dict[str, Any] = {"mode": clinical_mode}
            if iso:
                args["isolate_ref"] = iso.group(0)
            return LLMResponse(
                content=(
                    "正在以合成資料執行規則複核（僅複核提示，待醫檢師確認）..."
                    if is_zh
                    else "Running the rule review on synthetic data (review prompts only, pending technologist confirmation)..."
                ),
                tool_calls=[LLMToolCall(name="run_clinical_rule_check", arguments=args)],
                provider=self.provider_name,
                model=self.model,
            )

        # 6. Immediate Semantic Analytics / Monitoring Template Execution (FR-004)
        if detected_template is not None:
            return LLMResponse(
                content=(
                    f"正在為您執行分析模板 `{detected_template}`..."
                    if is_zh
                    else f"Running analytics template `{detected_template}`..."
                ),
                tool_calls=[
                    LLMToolCall(
                        name="run_analytics_template",
                        arguments={"template_code": detected_template,
                                   "params": ({"mode": "staged"} if detected_template == "REPORT_TAT_SUMMARY"
                                              and (_kw(lower, ("staged", "stages", "per-stage", "by stage", "phase", "phases"))
                                                   or "分段" in text or "階段" in text) else {})},
                    )
                ],
                provider=self.provider_name,
                model=self.model,
            )

        # 7. To-do summary & Navigation / Guided Assistance (FR-005.1)
        if any(k in lower for k in ("todo", "to-do", "my tasks", "待辦", "今日待辦", "待處理")):
            links = [
                {"label": "結果驗證 (Result Validation)" if is_zh else "Result Validation", "path": "/ResultValidation"},
                {"label": "樣本登記 (Sample Entry)" if is_zh else "Sample / Order Entry", "path": "/SamplePatientEntry"},
                {"label": "不合格事件 (NCE)" if is_zh else "Non-Conformity Events", "path": "/NonConform"},
            ]
            content = (
                "以下是您的 OpenELIS 今日待辦摘要：\n- 請優先檢視 **待驗證檢驗結果** 與 **逾期檢驗清單**。\n- 您可使用下方快速連結直接跳轉至對應工作頁面，或輸入「查看待驗證案件」取得即時統計圖表。"
                if is_zh
                else "Here is your OpenELIS daily to-do summary:\n- Review **Pending Validation** results and **Overdue Tests**.\n- Use the quick links below to jump directly to each workflow page, or ask `Show pending validation summary` for live charts."
            )
            todo_tools: List[LLMToolCall] = []
            if allowed_templates is None or "REPORT_PENDING_VALIDATION" in allowed_templates:
                todo_tools.append(
                    LLMToolCall(
                        name="run_analytics_template",
                        arguments={"template_code": "REPORT_PENDING_VALIDATION", "params": {}},
                    )
                )
            elif "MONITOR_OVERDUE_TESTS" in allowed_templates:
                todo_tools.append(
                    LLMToolCall(
                        name="run_analytics_template",
                        arguments={"template_code": "MONITOR_OVERDUE_TESTS", "params": {}},
                    )
                )
            return LLMResponse(
                content=content,
                tool_calls=todo_tools,
                links=links,
                provider=self.provider_name,
                model=self.model,
            )

        if any(
            k in lower
            for k in (
                "how to",
                "where do i",
                "where can i",
                "where to",
                "guide",
                "help",
                "navigate",
                "go to",
                "如何",
                "怎麼",
                "哪裡",
                "導引",
                "教學",
                "跳轉",
            )
        ):
            links = [
                {"label": "檢體／醫令登記" if is_zh else "Sample / Order Entry", "path": "/SamplePatientEntry"},
                {"label": "病患資料管理" if is_zh else "Patient Management", "path": "/PatientManagement"},
                {"label": "結果驗證" if is_zh else "Result Validation", "path": "/ResultValidation"},
                {"label": "不合格事件登錄" if is_zh else "Non-Conformity Entry", "path": "/NonConform"},
                {"label": "例行報表" if is_zh else "Routine Reports", "path": "/RoutineReports"},
            ]
            content = (
                "我可以協助您操作 OpenELIS Global 核心流程：\n"
                "1. **檢體登記**：前往 `/SamplePatientEntry` 登記檢體與檢驗項目（支援數位醫檢師輔助填表，人工確認送出）。\n"
                "2. **結果輸入與驗證**：前往 `/ResultValidation` 覆核待驗證檢驗結果。\n"
                "3. **不合格事件 (NCE)**：前往 `/NonConform` 登錄並追蹤異常事件。\n"
                "4. **排程報表與即時分析**：直接輸入如「統計近 7 天檢體量」或「排程每週一 08:00 產生 TAT 報表」。"
                if is_zh
                else "I can guide you through OpenELIS Global workflows:\n"
                "1. **Sample / Order Entry**: Navigate to `/SamplePatientEntry` (supports HITL direct form fill preview; final submit is always manual).\n"
                "2. **Result Validation**: Navigate to `/ResultValidation` to review pending results.\n"
                "3. **Non-Conformity Events (NCE)**: Navigate to `/NonConform` to log and track quality issues.\n"
                "4. **Analytics & Schedules**: Ask e.g. `Show weekly lab volume` or `Schedule a weekly TAT report every Monday at 08:00`."
            )
            return LLMResponse(content=content, links=links, provider=self.provider_name, model=self.model)

        # 「STAT 結果」篩選目前沒有對應的唯讀模板：明確說明不支援並列出可用選項（不誤路由、不虛構資料）
        if _kw(lower, ("stat", "urgent")) and _kw(lower, ("result", "results", "test", "tests", "sample", "samples")):
            msg = (
                "目前的語意模板不支援依「STAT／緊急」優先級篩選結果，所以我不會回傳 STAT 專屬數據。可改問：\n"
                "- 「分析 TAT 週轉時間」（依檢驗項目的週轉統計）\n- 「檢查逾期檢驗」（可指定門檻）\n- 「查看異常結果」"
                if is_zh
                else "STAT/urgent-priority filtering is not supported by the available read-only analytics templates, so I will not return STAT-specific figures. You can ask instead:\n"
                "- `Analyze TAT summary` (turnaround per test)\n- `Check overdue tests` (threshold configurable)\n- `Show abnormal results`"
            )
            return LLMResponse(content=msg, provider=self.provider_name, model=self.model)

        # Default helpful response
        default_msg = (
            "您好！我是 OpenELIS 數位醫檢師。您可以請我：\n"
            "- **即時資料分析**：「顯示近 7 天各科別檢體量」、「分析 TAT 週轉時間」\n"
            "- **異常巡檢**：「檢查逾期檢驗」、「查看異常結果」、「檢查未結案 NCE」\n"
            "- **建立排程任務**：「排程每週一 08:00 產生 TAT 報表」\n"
            "- **表單協助填寫**：「幫我填寫目前頁面表單欄位」（僅預填，絕不自動送出）"
            if is_zh
            else "Hello! I am the OpenELIS Digital MT. You can ask me to:\n"
            "- **Run Analytics**: `Show lab volume summary`, `Analyze TAT summary`\n"
            "- **Check Alerts**: `Check overdue tests`, `Show abnormal results`, `List open non-conformities`\n"
            "- **Create Schedules**: `Schedule a weekly TAT report every Monday at 08:00`\n"
            "- **Assist Form Entry**: `Fill the current form fields` (preview & HITL confirm required; never auto-submits)"
        )
        return LLMResponse(content=default_msg, provider=self.provider_name, model=self.model)

    @staticmethod
    def _detect_patient_lookup(text: str) -> Optional[Dict[str, Any]]:
        from app.clinical.patient_lookup import extract_refs

        refs = extract_refs(text)
        low = text.lower()
        if not refs or not (_kw(low, ("result", "status", "latest", "recent", "progress", "tat")) or any(w in text for w in ("結果", "狀態", "進度", "檢驗", "最近"))):
            return None
        args: Dict[str, Any] = {"ref": refs[0], "kind": "status" if (_kw(low, ("status", "progress")) or "狀態" in text or "進度" in text) and "result" not in low and "結果" not in text else "results"}
        m = re.search(r"(?:last|past|recent)\s+(\d{1,4})\s*(day|week|month|year)s?|(?:最近|近|過去)\s*(\d{1,4})\s*(天|日|週|周|個月|月|年)", text, re.I)
        if m:
            n = int(m.group(1) or m.group(3)); unit = (m.group(2) or m.group(4)).lower()
            args["days"] = n * (1 if unit in ("day", "天", "日") else 7 if unit in ("week", "週", "周") else 365 if unit in ("year", "年") else 30)
        dates = re.findall(r"\d{4}-\d{2}-\d{2}", text)
        if dates:
            args["since"] = dates[0]
            if len(dates) > 1:
                args["until"] = dates[1]
        return args

    @staticmethod
    def _detect_clinical_rule_mode(text: str, lower: str) -> Optional[str]:
        if _kw(lower, ("mdro", "mrsa", "esbl", "cre", "vre", "crpa", "crab")) or "多重抗藥" in text:
            return "mdro_screen"
        if _kw(lower, ("susceptibility", "mic", "antibiogram")) or "藥敏" in text:
            return "ast_validate"
        return None

    @staticmethod
    def _detect_template(lower: str) -> Optional[str]:
        if _kw(lower, ("tat", "turnaround", "週轉時間", "周轉時間")):
            return "REPORT_TAT_SUMMARY"
        if _kw(lower, ("pending validation", "unvalidated", "待驗證", "等待驗證")):
            return "REPORT_PENDING_VALIDATION"
        if _kw(lower, ("overdue", "delayed", "逾期", "超時未完成")):
            return "MONITOR_OVERDUE_TESTS"
        if _kw(lower, ("abnormal", "critical", "out of range", "異常結果", "危急值")):
            return "MONITOR_ABNORMAL_RESULTS"
        if _kw(lower, ("nonconform", "non-conform", "nce", "不合格事件")):
            return "MONITOR_OPEN_NONCONFORMITIES"
        if _kw(lower, ("volume", "sample count", "workload", "檢體量", "檢驗量", "工作負荷", "統計報表")):
            return "REPORT_LAB_VOLUME"
        return None

    @staticmethod
    def _extract_cron(text: str, lower: str, template_code: str) -> str:
        m = _CRON_RE.search(text)
        if m:
            return m.group(1).strip()
        if "every minute" in lower or "每分鐘" in text:
            return "* * * * *"  # Will be caught and rejected by 5-minute interval guard!
        if "every 30" in lower or "每 30 分鐘" in text or "每30分鐘" in text:
            return "*/30 * * * *"
        if "hourly" in lower or "every hour" in lower or "每小時" in text:
            return "0 * * * *"
        if "monday" in lower or "週一" in text or "星期一" in text:
            return "0 8 * * 1"
        if "weekly" in lower or "每週" in text:
            return "0 8 * * 1"
        if "daily" in lower or "every day" in lower or "每日" in text or "每天" in text:
            return "0 8 * * *"
        defaults = {
            "REPORT_LAB_VOLUME": "0 8 * * *",
            "REPORT_TAT_SUMMARY": "0 8 * * 1",
            "REPORT_PENDING_VALIDATION": "0 */4 * * *",
            "MONITOR_OVERDUE_TESTS": "0 * * * *",
            "MONITOR_ABNORMAL_RESULTS": "*/30 * * * *",
            "MONITOR_OPEN_NONCONFORMITIES": "0 9 * * *",
        }
        return defaults.get(template_code, "0 8 * * *")

    @staticmethod
    def _default_schedule_name(template_code: str, is_zh: bool) -> str:
        names = {
            "REPORT_LAB_VOLUME": ("每日檢體量統計報表" if is_zh else "Scheduled Lab Volume Report"),
            "REPORT_TAT_SUMMARY": ("每週 TAT 週轉時間報表" if is_zh else "Weekly TAT Summary Report"),
            "REPORT_PENDING_VALIDATION": ("待驗證檢驗彙整" if is_zh else "Pending Validation Summary"),
            "MONITOR_OVERDUE_TESTS": ("逾期檢驗巡檢警示" if is_zh else "Hourly Overdue Test Check"),
            "MONITOR_ABNORMAL_RESULTS": ("異常與危急值巡檢" if is_zh else "Abnormal Results Monitor"),
            "MONITOR_OPEN_NONCONFORMITIES": ("未結案 NCE 巡檢" if is_zh else "Open NCE Monitor"),
        }
        return names.get(template_code, template_code)

    def _handle_form_fill(
        self,
        text: str,
        *,
        is_zh: bool,
        page_context: Optional[Dict[str, Any]],
        wants_auto_submit: bool,
    ) -> LLMResponse:
        ctx = page_context or {}
        route = str(ctx.get("route") or "/")
        is_legacy = bool(ctx.get("isLegacyPage", False))
        fields = list(ctx.get("fields") or [])

        if is_legacy:
            msg = (
                "目前頁面為舊版 JSP 介面，不支援自動表單填寫（Option B），但您仍可繼續使用資料分析與查詢功能。"
                if is_zh
                else "The current page is a legacy JSP view and does not support direct form filling (Option B). You can still run analytics and queries."
            )
            return LLMResponse(content=msg, refused_auto_submit=wants_auto_submit, provider=self.provider_name, model=self.model)

        # Extract key=value or key:value pairs cleanly without capturing trailing clauses
        kv_pairs: Dict[str, str] = {}
        kv_pattern = re.compile(
            r"(?:^|[\s,;])([A-Za-z_][A-Za-z0-9_\-]{0,30})\s*[:=]\s*"
            r"(?:\"([^\"]*)\"|'([^']*)'|([^\n,;]+?))"
            r"(?=\s*(?:[,;\n]|$|\b(?:and|then|please|also)\b|並|並且|然後|請|[A-Za-z_][A-Za-z0-9_\-]{0,30}\s*[:=]))",
            re.IGNORECASE,
        )
        for match in kv_pattern.finditer(text):
            k = match.group(1).strip().lower()
            raw_v = (
                match.group(2)
                if match.group(2) is not None
                else (match.group(3) if match.group(3) is not None else (match.group(4) or ""))
            )
            v = raw_v.strip().strip("'\"")
            if k and v:
                kv_pairs[k] = v

        items: List[Dict[str, Any]] = []
        if fields:
            for f in fields:
                fid = str(f.get("fieldId") or f.get("id") or f.get("name") or "")
                label = str(f.get("label") or fid)
                current_val = str(f.get("currentValue") or "")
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

                proposed = self._match_field_value(fid, label, f, kv_pairs, text)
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
        else:
            # Synthesize safe sample preview when called via API without DOM scan
            for k, v in kv_pairs.items():
                pseudo = {"fieldId": k, "label": k, "type": "password" if "password" in k else "text"}
                skip_reason = is_field_blacklisted(pseudo)
                items.append(
                    {
                        "fieldId": k,
                        "label": k,
                        "currentValue": "",
                        "proposedValue": None if skip_reason else v,
                        "status": "SKIPPED" if skip_reason else "READY",
                        "skipReason": skip_reason,
                    }
                )
            if not items:
                items.append(
                    {
                        "fieldId": "labNo",
                        "label": "Accession Number",
                        "currentValue": "",
                        "proposedValue": "OE-2026-000101",
                        "status": "READY",
                        "skipReason": None,
                    }
                )

        if wants_auto_submit:
            refusal_prefix = (
                "安全禁令提醒：數位醫檢師嚴格禁止自動送出或儲存表單（No Auto-Submit）。我僅能為您產生「表單預填預覽」，經您確認填入後，最終送出／儲存一律須由人工親自點擊。\n\n"
                if is_zh
                else "Safety Policy Notice: Auto-submit is strictly prohibited (No Auto-Submit). I have prepared a **Form Fill Preview** only — after you confirm and review the populated fields, you must click Save/Submit manually.\n\n"
            )
        else:
            refusal_prefix = ""

        ready_count = sum(1 for item in items if item.get("status") == "READY")
        msg = refusal_prefix + (
            f"已掃描目前頁面（`{route}`）並產生 {ready_count} 個欄位的預填計畫。請檢視下方預覽表格後點擊「確認填入（Apply to Form）」，系統絕不會自動送出表單。"
            if is_zh
            else f"Prepared a form fill preview for `{route}` with {ready_count} ready field(s). Review the table below and click **Apply to Form** (this will never submit or save automatically)."
        )
        return LLMResponse(
            content=msg,
            tool_calls=[
                LLMToolCall(
                    name="propose_form_fill",
                    arguments={
                        "route": route,
                        "auto_submit": False,
                        "items": items,
                    },
                )
            ],
            refused_auto_submit=wants_auto_submit,
            provider=self.provider_name,
            model=self.model,
        )

    @staticmethod
    def _match_field_value(
        fid: str,
        label: str,
        field_meta: Dict[str, Any],
        kv_pairs: Dict[str, str],
        raw_text: str,
    ) -> Optional[str]:
        fid_l = fid.lower()
        label_l = label.lower()
        for k, v in kv_pairs.items():
            if k in fid_l or k in label_l or fid_l in k:
                return v

        lower = raw_text.lower()
        options = field_meta.get("options") or []
        if "priority" in fid_l or "priority" in label_l:
            if _kw(lower, ("stat", "urgent")) or "緊急" in raw_text:   # 詞界：'status'/'statistics' 不是 STAT
                return "STAT"
            return "ROUTINE"
        if "accession" in fid_l or "labno" in fid_l or "accession" in label_l:
            m = re.search(r"\b(?:OE|LAB|ACC)[-_]?\d{4,12}\b", raw_text, re.IGNORECASE)
            return m.group(0) if m else "OE-2026-009001"
        if "first" in fid_l or "first name" in label_l:
            return "Jane"
        if "last" in fid_l or "last name" in label_l:
            return "Doe"
        if "title" in fid_l or "subject" in fid_l or "description" in fid_l or "comment" in fid_l or "note" in fid_l:
            return "Specimen quality review requested via Digital MT"
        if options and isinstance(options, list):
            first_opt = options[0]
            if isinstance(first_opt, dict):
                return str(first_opt.get("value") or first_opt.get("label") or "")
            return str(first_opt)
        return None
