from __future__ import annotations

import hashlib
import logging
from contextvars import ContextVar
from typing import Any, Dict, List, Optional

from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from app.analytics.exporter import ExportArtifactStore
from app.analytics.sql_guard import SQLGuard
from app.audit.oe_audit import PURPOSE_BY_TEMPLATE, get_oe_audit
from app.core.auth import AgentUserContext, require_template_permission
from app.core.config import Settings
from app.core.errors import AgentError
from app.db.scoped import scoped_connection

logger = logging.getLogger(__name__)

# G1：記錄本次模板執行的資料來源。"db"＝真實 clinlims 查詢成功；"demo_fallback"＝查詢失敗／無引擎而改用寫死示範資料。
_DATA_SOURCE: ContextVar[str] = ContextVar("de_data_source", default="db")
# M3: the user whose scope every query in this run uses (set by run_template / execute_guarded_sql; there is no "anonymous" DB access).
_CURRENT_CTX: ContextVar[Optional[AgentUserContext]] = ContextVar("de_current_user_ctx", default=None)
# M4: patient ids touched by the current run (looked up through the scoped view, only for the audit trail; never returned to the user)
_AUDIT_PATIENTS: ContextVar[Optional[List[int]]] = ContextVar("de_audit_patients", default=None)
DEMO_BANNER_EN = "[DEMO DATA - live database query unavailable] "
DEMO_BANNER_ZH = "[示範資料 - 資料庫查詢失敗，非真實資料] "

TEMPLATE_METADATA: Dict[str, Dict[str, Any]] = {
    "REPORT_LAB_VOLUME": {
        "code": "REPORT_LAB_VOLUME",
        "category": "REPORT",
        "name_en": "Lab Sample & Test Volume Summary",
        "name_zh": "實驗室檢體與檢驗量統計報表",
        "default_cron": "0 8 * * *",
        "required_roles": ["Reports", "Results"],
    },
    "REPORT_TAT_SUMMARY": {
        "code": "REPORT_TAT_SUMMARY",
        "category": "REPORT",
        "name_en": "Turnaround Time (TAT) Summary",
        "name_zh": "檢驗週轉時間 (TAT) 統計報表",
        "default_cron": "0 8 * * 1",
        "required_roles": ["Reports"],
    },
    "REPORT_PENDING_VALIDATION": {
        "code": "REPORT_PENDING_VALIDATION",
        "category": "REPORT",
        "name_en": "Pending Validation Summary",
        "name_zh": "待驗證檢驗案件彙整",
        "default_cron": "0 */4 * * *",
        "required_roles": ["Validation", "Reports"],
    },
    "MONITOR_OVERDUE_TESTS": {
        "code": "MONITOR_OVERDUE_TESTS",
        "category": "MONITOR",
        "name_en": "Overdue Tests Monitor",
        "name_zh": "逾期未完成檢驗巡檢警示",
        "default_cron": "0 * * * *",
        "required_roles": ["Results", "Validation"],
    },
    "MONITOR_ABNORMAL_RESULTS": {
        "code": "MONITOR_ABNORMAL_RESULTS",
        "category": "MONITOR",
        "name_en": "Abnormal & Critical Results Monitor",
        "name_zh": "異常與危急值結果巡檢警示",
        "default_cron": "*/30 * * * *",
        "required_roles": ["Results", "Validation"],
    },
    "MONITOR_OPEN_NONCONFORMITIES": {
        "code": "MONITOR_OPEN_NONCONFORMITIES",
        "category": "MONITOR",
        "name_en": "Open Non-Conformity Events (NCE) Monitor",
        "name_zh": "未結案不合格事件 (NCE) 巡檢警示",
        "default_cron": "0 9 * * *",
        "required_roles": ["NonConformity", "Admin"],
    },
}


# G2：預設危急值門檻（教科書級合成值，不得作臨床判讀；以檢驗項目描述比對，單位同 labsim catalog）。
# 真實部署應改由 OE 的 result_limits 提供；此表僅讓 agent 能把「危急」與一般超出參考區間分開。
CRITICAL_LIMITS = [
    ("Glucose", 2.2, 27.8), ("Potassium", 2.8, 6.5), ("Sodium", 120, 160), ("Calcium", 1.6, 3.5),
    ("Urea nitrogen", None, 35), ("Total bilirubin", None, 300), ("WBC", 2.0, 30), ("Hemoglobin", 70, 200),
    ("Hematocrit", 0.20, 0.60), ("Platelet", 20, 1000), ("pH", 7.20, 7.60), ("pCO2", 20, 70), ("pO2", 40, None),
    ("Lactate", None, 4.0), ("INR", None, 5.0), ("APTT", None, 100),
]
_CRIT_VALUES = ", ".join(
    f"('{n}', {lo if lo is not None else '-1e18'}, {hi if hi is not None else '1e18'})" for n, lo, hi in CRITICAL_LIMITS
)


# User-visible text when a free-form query is refused.  Deliberately free of internal mechanism (no "SQL", no table names); error code and HTTP status are unchanged.
FREE_QUERY_UNAVAILABLE_EN = (
    "This kind of lookup is not available: the assistant has no built-in query method for it. It will not guess or make up any values. "
    "Please give a specimen/accession number, patient ID or test name so a built-in query can be used. "
    "If you are sure the data exists but it cannot be found, please contact your administrator."
)
FREE_QUERY_UNAVAILABLE_ZH = (
    "目前沒有提供這項查詢所需的查詢方式，因此助理不會推測或編造任何數值。"
    "請提供檢體編號、病人編號或檢驗項目，改用內建查詢；"
    "若確定資料存在卻查不到，請聯絡管理員。"
)



def _own_unit_rows_only(result: Dict[str, Any], user_ctx: Any) -> None:
    """Staged TAT rows carry a lab-unit column; keep only the caller's units (the DB path is already scoped by de_scope, this covers the fallback rows)."""
    cols = [str(c).lower() for c in (result.get("table_columns") or [])]
    idx = next((i for i, c in enumerate(cols) if c in ("lab unit", "科別")), None)
    if idx is None:
        return
    own = {str(u).strip().lower() for u in (getattr(user_ctx, "lab_units", None) or [])}
    result["table_rows"] = [r for r in result["table_rows"] if str(r[idx]).strip().lower() in own]
    if result.get("chart_spec"):
        result["chart_spec"]["data"] = []

class AnalyticsEngine:
    """Two-layer clinical analytics engine: Semantic Templates + AST-Guarded Read-Only SQL."""

    def __init__(
        self,
        settings: Settings,
        clinlims_ro_engine: Optional[Engine],
        export_store: ExportArtifactStore,
    ) -> None:
        self.settings = settings
        self.clinlims_ro_engine = clinlims_ro_engine
        self.export_store = export_store
        self.sql_guard = SQLGuard(max_rows=settings.sql_max_rows)

    def execute_guarded_sql(
        self,
        sql: str,
        user_ctx: AgentUserContext,
        *,
        title: str = "Ad-hoc Guarded SQL Query",
        chart_type: str = "bar",
        params: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Validate SQL via AST SQLGuard and execute in READ ONLY tx with statement_timeout (as the user, over de_scope views only).
        Disabled unless DE_ALLOW_FREE_SQL=true (plan section 2.3)."""
        if not self.settings.de_allow_free_sql:
            self._audit(user_ctx, action="DE_FREE_SQL", resource="run_guarded_sql", result="DENY", reason_code="FREE_SQL_DISABLED")
            raise AgentError(
                code="FREE_SQL_DISABLED",
                status_code=403,
                message=FREE_QUERY_UNAVAILABLE_EN,
                localized_message=FREE_QUERY_UNAVAILABLE_ZH,
            )
        if not user_ctx.can_run_analytics():
            raise AgentError(
                code="RBAC_FORBIDDEN",
                status_code=403,
                message="Your role does not have permission to run analytics queries.",
                localized_message="您的角色權限不足，無法執行資料分析查詢。",
            )

        _CURRENT_CTX.set(user_ctx)
        try:
            safe_sql = self.sql_guard.validate_and_rewrite(sql, user_ctx=user_ctx)
        except AgentError as exc:
            self._audit(user_ctx, action="DE_FREE_SQL", resource="run_guarded_sql", result="DENY", reason_code=exc.code,
                        detail={"sql_sha256": hashlib.sha256((sql or "").encode()).hexdigest()})
            raise
        columns, rows = self._run_ro_query(safe_sql, params or {}, user_ctx)
        self._audit(user_ctx, action="DE_FREE_SQL", resource="run_guarded_sql", rows=len(rows),
                    detail={"sql_sha256": hashlib.sha256(safe_sql.encode()).hexdigest()})

        export_token = self.export_store.save_artifact(
            owner_user_id=user_ctx.user_id,
            generated_by=user_ctx.login_name,
            title=title,
            criteria={"sql_mode": "guarded_ro", "row_limit": self.settings.sql_max_rows},
            kpi_cards=[{"label": "Rows Returned", "value": len(rows), "unit": "rows"}],
            columns=columns,
            rows=rows,
        )

        chart_spec = self._build_chart_spec(title, chart_type, columns, rows)
        is_zh = user_ctx.locale.lower().startswith("zh")
        summary_text = (
            f"已完成受限唯讀 SQL 查詢，共回傳 {len(rows)} 筆統計資料。"
            if is_zh
            else f"Executed guarded read-only SQL query; returned {len(rows)} row(s)."
        )
        return {
            "summary_text": summary_text,
            "kpi_cards": [{"label": "回傳筆數" if is_zh else "Rows Returned", "value": len(rows), "unit": ""}],
            "chart_spec": chart_spec,
            "table_columns": columns,
            "table_rows": rows,
            "export_token": export_token,
            "executed_sql": safe_sql,
            "metrics": {"row_count": len(rows)},
            "severity": "INFO",
        }

    def run_template(
        self,
        template_code: str,
        user_ctx: AgentUserContext,
        params: Optional[Dict[str, Any]] = None,
        *,
        skip_rbac: bool = False,
    ) -> Dict[str, Any]:
        """Run one of the 6 built-in templates as `user_ctx` (DB-enforced lab-unit scope) and write the PHI-read audit events."""
        _CURRENT_CTX.set(user_ctx)
        _AUDIT_PATIENTS.set([])
        purpose = PURPOSE_BY_TEMPLATE.get(template_code, "UNSPECIFIED")
        try:
            result = self._run_template_impl(template_code, user_ctx, params, skip_rbac=skip_rbac)
        except AgentError as exc:
            self._audit(user_ctx, action="DE_TEMPLATE", resource=template_code, result="DENY", reason_code=exc.code, purpose=purpose)
            raise
        except Exception as exc:  # noqa: BLE001
            self._audit(user_ctx, action="DE_TEMPLATE", resource=template_code, result="ERROR", reason_code=type(exc).__name__, purpose=purpose)
            raise
        self._audit(user_ctx, action="DE_TEMPLATE", resource=template_code, rows=len(result.get("table_rows") or []),
                    patient_ids=_AUDIT_PATIENTS.get() or [], purpose=purpose,
                    detail={"data_source": result.get("data_source"), "skip_rbac": bool(skip_rbac)})
        return result

    # v1.6.2: existence check of a user-named entity, through the same scoped read-only path (de_scope views + the user's lab-unit scope).
    # "no" = not visible to this user (absent OR out of scope: indistinguishable).  None = cannot tell (no engine / not postgres / query failed).
    _ENTITY_SQL = {
        "test": ("SELECT 1 FROM de_scope.test t WHERE (position(lower(:v) in lower(COALESCE(t.description, ''))) > 0 OR t.id::text = :v) "
                 "AND (t.test_section_id::text IN (SELECT id::text FROM de_scope.scope_sections()) "
                 "OR EXISTS (SELECT 1 FROM de_scope.analysis a WHERE a.test_id = t.id)) LIMIT 1"),
        "sample": "SELECT 1 FROM de_scope.sample s WHERE s.accession_number = :v LIMIT 1",
        "patient": "SELECT 1 FROM de_scope.sample_patient sp WHERE sp.patient_id::text = :v LIMIT 1",
        "unit": ("SELECT 1 FROM de_scope.test_section ts WHERE lower(ts.name) = lower(:v) "
                 "AND ts.id::text IN (SELECT id::text FROM de_scope.scope_sections()) LIMIT 1"),
    }

    def entity_exists(self, kind: str, value: str, user_ctx: AgentUserContext) -> Optional[str]:
        """'yes' | 'no' | 'unverifiable' (no scoped view exposes this entity type / identifier) | None (lookup impossible or failed)."""
        eng = self.clinlims_ro_engine
        if eng is None or eng.dialect.name != "postgresql":
            return None
        if kind == "code":
            res = [self.entity_exists(k, value, user_ctx) for k in ("test", "sample")]
            return "yes" if "yes" in res else ("no" if res == ["no", "no"] else None)
        if kind == "instrument" or (kind == "patient" and not str(value).isdigit()):
            return "unverifiable"
        sql = self._ENTITY_SQL.get(kind)
        if sql is None:
            return None
        try:
            _, rows = self._run_ro_query(sql, {"v": str(value)}, user_ctx)
        except Exception as exc:  # noqa: BLE001
            logger.warning("entity existence lookup failed (%s)", type(exc).__name__)
            return None
        return "yes" if rows else "no"

    def _audit(self, user_ctx: AgentUserContext, **kw: Any) -> None:
        w = get_oe_audit()
        if w is None or not w.enabled:
            return
        w.record(user_ctx, **kw)

    def _patients_for_accessions(self, accessions: List[str], user_ctx: AgentUserContext) -> None:
        """Audit only: which patients own the (already scope-filtered) samples in the answer.  Same scoped transaction rules."""
        accs = sorted({str(a) for a in accessions if a})
        if not accs or self.clinlims_ro_engine is None or self.clinlims_ro_engine.dialect.name != "postgresql":
            return
        try:
            _, rows = self._run_ro_query(
                "SELECT DISTINCT patient_id FROM de_scope.sample_patient WHERE accession_number = ANY(CAST(:accs AS text[]))",
                {"accs": accs}, user_ctx)
            cur = _AUDIT_PATIENTS.get() or []
            cur.extend(int(r[0]) for r in rows if r and r[0] is not None)
            _AUDIT_PATIENTS.set(cur)
        except Exception as exc:  # noqa: BLE001
            logger.warning("audit patient lookup failed (%s)", type(exc).__name__)

    def _run_template_impl(
        self,
        template_code: str,
        user_ctx: AgentUserContext,
        params: Optional[Dict[str, Any]] = None,
        *,
        skip_rbac: bool = False,
    ) -> Dict[str, Any]:
        if not skip_rbac:
            require_template_permission(user_ctx, template_code)

        cfg = params or {}
        _DATA_SOURCE.set("db")
        is_zh = user_ctx.locale.lower().startswith("zh")
        days = int(cfg.get("days", 7))
        threshold_hours = int(cfg.get("threshold_hours", 24))
        # G3：STAT 等分鐘級項目可用 threshold_minutes（選用；未提供時沿用 threshold_hours）
        threshold_minutes = int(cfg["threshold_minutes"]) if cfg.get("threshold_minutes") else None
        threshold_days = int(cfg.get("threshold_days", 7))

        if template_code == "REPORT_LAB_VOLUME":
            result = self._run_lab_volume(days=days, is_zh=is_zh)
        elif template_code == "REPORT_TAT_SUMMARY":
            if str(cfg.get("mode", "")).lower() == "staged":
                # G3：分段 TAT（REPORT_TAT_SUMMARY 的唯讀變體；不新增模板代碼，allowed_templates 維持 6 個、RBAC 同為 Reports／Results／Validation）
                result = self._run_tat_staged(days=days, is_zh=is_zh)
            else:
                result = self._run_tat_summary(days=days, threshold_hours=threshold_hours, is_zh=is_zh)
        elif template_code == "REPORT_PENDING_VALIDATION":
            if str((params or {}).get("mode", "")).strip().lower() == "triage":
                # Clinical pre-validation triage & notification draft (read-only variant of REPORT_PENDING_VALIDATION; same RBAC & de_scope isolation)
                result = self._run_pending_validation_triage(is_zh=is_zh)
            else:
                result = self._run_pending_validation(is_zh=is_zh)
        elif template_code == "MONITOR_OVERDUE_TESTS":
            result = self._run_overdue_tests(
                threshold_hours=threshold_hours, is_zh=is_zh, threshold_minutes=threshold_minutes
            )
        elif template_code == "MONITOR_ABNORMAL_RESULTS":
            result = self._run_abnormal_results(days=days, is_zh=is_zh)
        elif template_code == "MONITOR_OPEN_NONCONFORMITIES":
            result = self._run_open_nces(threshold_days=threshold_days, is_zh=is_zh)
        else:
            raise AgentError(
                code="VALIDATION_ERROR",
                status_code=422,
                message=f"Unknown template_code: {template_code}",
                localized_message=f"未知的模板代碼：{template_code}",
            )

        data_source = _DATA_SOURCE.get()
        if template_code == "REPORT_TAT_SUMMARY" and data_source != "db" and not user_ctx.scope_all:
            _own_unit_rows_only(result, user_ctx)       # OWC2-06: the built-in demo rows never show another unit to a unit-scoped user
        result["data_source"] = data_source
        result["metrics"]["data_source"] = data_source
        if data_source != "db":
            result["summary_text"] = (DEMO_BANNER_ZH if is_zh else DEMO_BANNER_EN) + result["summary_text"]

        meta = TEMPLATE_METADATA[template_code]
        title = meta["name_zh"] if is_zh else meta["name_en"]
        export_token = self.export_store.save_artifact(
            owner_user_id=user_ctx.user_id,
            generated_by=user_ctx.login_name,
            title=title,
            criteria={"template_code": template_code, **cfg},
            kpi_cards=result["kpi_cards"],
            columns=result["table_columns"],
            rows=result["table_rows"],
        )
        result["export_token"] = export_token
        result["template_code"] = template_code
        return result

    def _run_ro_query(
        self, sql: str, params: Dict[str, Any], user_ctx: Optional[AgentUserContext] = None
    ) -> tuple[List[str], List[List[Any]]]:
        if self.clinlims_ro_engine is None:
            return [], []
        user_ctx = user_ctx or _CURRENT_CTX.get()
        if user_ctx is None:  # fail closed: there is no unscoped database access
            raise AgentError(code="UNAUTHORIZED", status_code=401, message="No user context for a database query.",
                             localized_message="資料庫查詢缺少使用者身分。")

        timeout_ms = max(1000, min(int(self.settings.sql_statement_timeout_ms), 10000))
        try:
            with scoped_connection(self.clinlims_ro_engine, user_ctx, self.settings, timeout_ms) as conn:
                res = conn.execute(text(sql), params)
                columns = list(res.keys())
                rows = [
                    [self._jsonify_val(v) for v in row]
                    for row in res.fetchmany(self.settings.sql_max_rows)
                ]
            return columns, rows
        except DBAPIError as exc:
            orig = getattr(exc, "orig", None)
            sqlstate = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
            orig_name = type(orig).__name__ if orig is not None else ""
            err_lower = str(exc).lower()
            if (
                sqlstate == "57014"
                or orig_name == "QueryCanceled"
                or "statement timeout" in err_lower
                or "canceling statement" in err_lower
            ):
                raise AgentError(
                    code="QUERY_TIMEOUT",
                    status_code=408,
                    message=f"Read-only analytics query timed out after {timeout_ms}ms. Please narrow your date range or filters.",
                    localized_message=f"唯讀資料分析查詢超過 {timeout_ms}ms 逾時限制已自動中止，請縮小查詢時間範圍或加上篩選條件。",
                ) from exc
            raise

    def _try_clinlims_query(
        self, sql: str, params: Dict[str, Any]
    ) -> Optional[tuple[List[str], List[List[Any]]]]:
        if self.clinlims_ro_engine is None:
            _DATA_SOURCE.set("demo_fallback")
            return None
        try:
            return self._run_ro_query(sql, params)
        except AgentError:
            raise
        except Exception as exc:
            logger.warning("Clinlims RO query failed (%s)", type(exc).__name__)
            if not self.settings.de_demo_fallback:   # M3: never fabricate rows for a real engine (plan: demo data fail-closed)
                raise AgentError(
                    code="DATA_UNAVAILABLE",
                    status_code=503,
                    message="The scoped database query failed; no data is shown.",
                    localized_message="受限資料庫查詢失敗，不顯示任何資料。",
                ) from exc
            _DATA_SOURCE.set("demo_fallback")
            return None

    @staticmethod
    def _jsonify_val(val: Any) -> Any:
        if val is None or isinstance(val, (str, int, float, bool)):
            return val
        return str(val)

    @staticmethod
    def _build_chart_spec(
        title: str, chart_type: str, columns: List[str], rows: List[List[Any]]
    ) -> Dict[str, Any]:
        series_data: List[Dict[str, Any]] = []
        if len(columns) >= 2:
            for r in rows[:20]:
                try:
                    y_val = float(r[1])
                except (TypeError, ValueError):
                    y_val = 0.0
                series_data.append({"label": str(r[0]), "value": y_val})
        return {
            "type": chart_type,
            "title": title,
            "x_label": columns[0] if len(columns) > 0 else "Category",
            "y_label": columns[1] if len(columns) > 1 else "Value",
            "data": series_data,
        }

    # --- 6 Built-in Semantic Templates ---

    def _run_lab_volume(self, *, days: int, is_zh: bool) -> Dict[str, Any]:
        sql = """
            SELECT COALESCE(ts.name, 'General') AS lab_unit,
                   COUNT(DISTINCT s.id) AS sample_count,
                   COUNT(a.id) AS test_count
            FROM de_scope.sample s
            LEFT JOIN de_scope.sample_item si ON si.samp_id = s.id
            LEFT JOIN de_scope.analysis a ON a.sampitem_id = si.id
            LEFT JOIN de_scope.test_section ts ON ts.id = a.test_sect_id
            WHERE s.entered_date >= CURRENT_DATE - (:days * INTERVAL '1 day')
            GROUP BY COALESCE(ts.name, 'General')
            ORDER BY test_count DESC
            LIMIT 50
        """
        queried = self._try_clinlims_query(sql, {"days": days})
        if queried is not None:
            cols, rows = queried
            if not rows:
                rows = []
        else:
            cols = ["lab_unit", "sample_count", "test_count"]
            rows = [
                ["Hematology", 142, 318],
                ["Biochemistry", 128, 410],
                ["Microbiology", 64, 112],
                ["Serology", 89, 175],
                ["Molecular", 37, 74],
            ]

        total_samples = sum(int(r[1] or 0) for r in rows)
        total_tests = sum(int(r[2] or 0) for r in rows)
        top_unit = rows[0][0] if rows else ("N/A")
        summary = (
            f"近 {days} 天共接收 {total_samples} 件檢體、執行 {total_tests} 項檢驗，最高工作量科別為 {top_unit}。"
            if is_zh
            else f"Over the past {days} day(s): {total_samples} samples received and {total_tests} tests ordered. Top lab unit: {top_unit}."
        )
        return {
            "summary_text": summary,
            "kpi_cards": [
                {"label": "總檢體數" if is_zh else "Total Samples", "value": total_samples, "unit": ""},
                {"label": "總檢驗數" if is_zh else "Total Tests", "value": total_tests, "unit": ""},
                {"label": "最高負荷科別" if is_zh else "Top Lab Unit", "value": top_unit, "unit": ""},
            ],
            "chart_spec": {
                "type": "bar",
                "title": "各科別檢驗量分布" if is_zh else "Test Volume by Lab Unit",
                "x_label": "科別" if is_zh else "Lab Unit",
                "y_label": "檢驗數" if is_zh else "Tests",
                "data": [{"label": str(r[0]), "value": float(r[2] or 0)} for r in rows[:12]],
            },
            "table_columns": ["Lab Unit", "Samples", "Tests"] if not is_zh else ["檢驗科別", "檢體數", "檢驗數"],
            "table_rows": rows,
            "metrics": {"days": days, "total_samples": total_samples, "total_tests": total_tests, "top_unit": top_unit},
            "severity": "INFO",
        }

    def _run_tat_summary(self, *, days: int, threshold_hours: int, is_zh: bool) -> Dict[str, Any]:
        sql = """
            SELECT COALESCE(t.description, 'Unknown Test') AS test_name,
                   ROUND(AVG(EXTRACT(EPOCH FROM (a.released_date - s.received_date)) / 3600.0)::numeric, 2) AS avg_tat_hours,
                   ROUND(PERCENTILE_CONT(0.9) WITHIN GROUP (
                       ORDER BY EXTRACT(EPOCH FROM (a.released_date - s.received_date)) / 3600.0
                   )::numeric, 2) AS p90_tat_hours,
                   COUNT(a.id) AS completed_count
            FROM de_scope.analysis a
            JOIN de_scope.sample_item si ON si.id = a.sampitem_id
            JOIN de_scope.sample s ON s.id = si.samp_id
            LEFT JOIN de_scope.test t ON t.id = a.test_id
            WHERE a.released_date IS NOT NULL
              AND s.received_date IS NOT NULL
              AND a.released_date >= NOW() - (:days * INTERVAL '1 day')
            GROUP BY COALESCE(t.description, 'Unknown Test')
            ORDER BY p90_tat_hours DESC NULLS LAST
            LIMIT 50
        """
        queried = self._try_clinlims_query(sql, {"days": days})
        if queried is not None:
            _, rows = queried
        else:
            rows = [
                ["HIV Viral Load", 18.4, 31.2, 42],
                ["Blood Culture", 22.1, 36.5, 29],
                ["Complete Blood Count (CBC)", 3.2, 5.8, 195],
                ["Liver Function Panel", 4.7, 8.9, 134],
                ["Renal Function Panel", 4.1, 7.6, 118],
            ]

        avg_all = round(sum(float(r[1] or 0) for r in rows) / len(rows), 2) if rows else 0.0
        max_p90 = round(max((float(r[2] or 0) for r in rows), default=0.0), 2)
        breaches = sum(1 for r in rows if float(r[2] or 0) > threshold_hours)
        severity = "WARNING" if breaches > 0 else "INFO"

        summary = (
            f"近 {days} 天平均 TAT 為 {avg_all} 小時，最高 P90 為 {max_p90} 小時，共有 {breaches} 項檢驗 P90 超過 {threshold_hours} 小時標準。"
            if is_zh
            else f"Past {days} day(s) TAT summary: avg {avg_all}h, max P90 {max_p90}h, {breaches} test(s) exceeded the {threshold_hours}h P90 threshold."
        )
        return {
            "summary_text": summary,
            "kpi_cards": [
                {"label": "平均 TAT" if is_zh else "Avg TAT", "value": avg_all, "unit": "h"},
                {"label": "最高 P90 TAT" if is_zh else "Max P90 TAT", "value": max_p90, "unit": "h"},
                {"label": "超標項目數" if is_zh else "Tests > Threshold", "value": breaches, "unit": ""},
            ],
            "chart_spec": {
                "type": "bar",
                "title": "各檢驗項目 P90 週轉時間 (小時)" if is_zh else "P90 Turnaround Time by Test (hours)",
                "x_label": "檢驗項目" if is_zh else "Test",
                "y_label": "P90 (小時)" if is_zh else "P90 (hours)",
                "data": [{"label": str(r[0]), "value": float(r[2] or 0)} for r in rows[:12]],
            },
            "table_columns": ["Test", "Avg TAT (h)", "P90 TAT (h)", "Completed"] if not is_zh else ["檢驗項目", "平均 TAT (h)", "P90 TAT (h)", "完成數"],
            "table_rows": rows,
            "metrics": {"days": days, "avg_tat_hours": avg_all, "max_p90_hours": max_p90, "breach_count": breaches},
            "severity": severity,
        }

    def _run_tat_staged(self, *, days: int, is_zh: bool) -> Dict[str, Any]:
        """分段 TAT（分鐘）：每個檢驗項目的 collected→received、received→started、started→reported 與總計的中位數與 P90；
        另含 started→prelim 與 prelim→final（completed_date＝首次結果／微生物首次 prelim；released_date＝最終報告）。唯讀。"""
        def pc(expr: str, q: float) -> str:
            return (f"ROUND(PERCENTILE_CONT({q}) WITHIN GROUP (ORDER BY EXTRACT(EPOCH FROM ({expr})) / 60.0)::numeric, 1)")
        c2r, r2s = "s.received_date - s.collection_date", "a.started_date - s.received_date"
        s2rep, tot = "a.released_date - a.started_date", "a.released_date - s.collection_date"
        s2p, p2f = "a.completed_date - a.started_date", "a.released_date - a.completed_date"
        sql = f"""
            SELECT COALESCE(t.description, 'Unknown Test') AS test_name,
                   COALESCE(ts.name, 'General') AS lab_unit,
                   COUNT(a.id) AS n,
                   {pc(c2r, 0.5)} AS c2r_median_min, {pc(c2r, 0.9)} AS c2r_p90_min,
                   {pc(r2s, 0.5)} AS r2s_median_min, {pc(r2s, 0.9)} AS r2s_p90_min,
                   {pc(s2rep, 0.5)} AS s2rep_median_min, {pc(s2rep, 0.9)} AS s2rep_p90_min,
                   {pc(tot, 0.5)} AS total_median_min, {pc(tot, 0.9)} AS total_p90_min,
                   {pc(s2p, 0.5)} AS started_to_prelim_median_min, {pc(p2f, 0.5)} AS prelim_to_final_median_min
            FROM de_scope.analysis a
            JOIN de_scope.sample_item si ON si.id = a.sampitem_id
            JOIN de_scope.sample s ON s.id = si.samp_id
            LEFT JOIN de_scope.test t ON t.id = a.test_id
            LEFT JOIN de_scope.test_section ts ON ts.id = a.test_sect_id
            WHERE a.released_date IS NOT NULL AND a.started_date IS NOT NULL AND a.completed_date IS NOT NULL
              AND s.received_date IS NOT NULL AND s.collection_date IS NOT NULL
              AND a.released_date >= NOW() - (:days * INTERVAL '1 day')
            GROUP BY COALESCE(t.description, 'Unknown Test'), COALESCE(ts.name, 'General')
            ORDER BY total_p90_min DESC NULLS LAST
            LIMIT 50
        """
        queried = self._try_clinlims_query(sql, {"days": days})
        if queried is not None:
            _, rows = queried
        else:
            rows = [["Complete Blood Count (CBC)", "Hematology", 195, 12.0, 30.0, 8.0, 15.0, 18.0, 40.0, 40.0, 80.0, 10.0, 8.0],
                    ["Blood Culture", "Microbiology", 29, 60.0, 120.0, 40.0, 90.0, 1500.0, 2600.0, 1700.0, 2800.0, 900.0, 900.0]]
        columns_en = ["Test", "Lab Unit", "Completed", "Collected→Received median (min)", "Collected→Received P90 (min)",
                      "Received→Started median (min)", "Received→Started P90 (min)", "Started→Reported median (min)",
                      "Started→Reported P90 (min)", "Total median (min)", "Total P90 (min)",
                      "Started→Prelim median (min)", "Prelim→Final median (min)"]
        columns_zh = ["檢驗項目", "科別", "完成數", "採檢→收件 中位數(分)", "採檢→收件 P90(分)", "收件→開始 中位數(分)", "收件→開始 P90(分)",
                      "開始→報告 中位數(分)", "開始→報告 P90(分)", "總計 中位數(分)", "總計 P90(分)", "開始→初報 中位數(分)", "初報→終報 中位數(分)"]
        max_total_p90 = round(max((float(r[10] or 0) for r in rows), default=0.0), 1)
        summary = (
            f"近 {days} 天分段 TAT：共 {len(rows)} 項檢驗，總計 P90 最長 {max_total_p90} 分鐘。"
            if is_zh
            else f"Staged TAT for the past {days} day(s): {len(rows)} test(s); longest total P90 {max_total_p90} min."
        )
        return {
            "summary_text": summary,
            "kpi_cards": [
                {"label": "檢驗項目數" if is_zh else "Tests", "value": len(rows), "unit": ""},
                {"label": "最長總計 P90" if is_zh else "Max total P90", "value": max_total_p90, "unit": "min"},
            ],
            "chart_spec": {
                "type": "bar",
                "title": "各檢驗項目總計 TAT 中位數（分鐘）" if is_zh else "Total TAT median by test (minutes)",
                "x_label": "檢驗項目" if is_zh else "Test",
                "y_label": "分鐘" if is_zh else "minutes",
                "data": [{"label": str(r[0]), "value": float(r[9] or 0)} for r in rows[:12]],
            },
            "table_columns": columns_zh if is_zh else columns_en,
            "table_rows": rows,
            "metrics": {"days": days, "variant": "staged", "test_count": len(rows), "max_total_p90_min": max_total_p90},
            "severity": "INFO",
        }

    def _run_pending_validation(self, *, is_zh: bool) -> Dict[str, Any]:
        sql = """
            SELECT COALESCE(ts.name, 'General') AS lab_unit,
                   COUNT(a.id) AS pending_count,
                   ROUND(MAX(EXTRACT(EPOCH FROM (NOW() - COALESCE(a.completed_date, a.lastupdated))) / 3600.0)::numeric, 1) AS max_wait_hours
            FROM de_scope.analysis a
            LEFT JOIN de_scope.test_section ts ON ts.id = a.test_sect_id
            WHERE a.released_date IS NULL
              AND a.completed_date IS NOT NULL
            GROUP BY COALESCE(ts.name, 'General')
            ORDER BY pending_count DESC
            LIMIT 50
        """
        queried = self._try_clinlims_query(sql, {})
        if queried is not None:
            _, rows = queried
        else:
            rows = [
                ["Hematology", 14, 9.5],
                ["Biochemistry", 11, 14.2],
                ["Serology", 6, 6.0],
                ["Microbiology", 4, 18.8],
            ]

        total_pending = sum(int(r[1] or 0) for r in rows)
        max_wait = round(max((float(r[2] or 0) for r in rows), default=0.0), 1)
        severity = "WARNING" if total_pending >= 20 or max_wait >= 12 else "INFO"

        summary = (
            f"目前共有 {total_pending} 件已輸入結果待驗證案件，最長等待時間為 {max_wait} 小時。"
            if is_zh
            else f"There are currently {total_pending} result(s) pending validation, with a maximum wait time of {max_wait} hours."
        )
        return {
            "summary_text": summary,
            "kpi_cards": [
                {"label": "待驗證總數" if is_zh else "Pending Validation", "value": total_pending, "unit": ""},
                {"label": "最長等待時間" if is_zh else "Longest Wait", "value": max_wait, "unit": "h"},
            ],
            "chart_spec": {
                "type": "pie",
                "title": "各科別待驗證案件佔比" if is_zh else "Pending Validation by Lab Unit",
                "x_label": "科別" if is_zh else "Lab Unit",
                "y_label": "件數" if is_zh else "Count",
                "data": [{"label": str(r[0]), "value": float(r[1] or 0)} for r in rows[:10]],
            },
            "table_columns": ["Lab Unit", "Pending Count", "Max Wait (h)"] if not is_zh else ["檢驗科別", "待驗證件數", "最長等待 (h)"],
            "table_rows": rows,
            "metrics": {"pending_count": total_pending, "max_wait_hours": max_wait},
            "severity": severity,
        }

    def _run_pending_validation_triage(self, *, is_zh: bool) -> Dict[str, Any]:
        """Clinical pre-validation triage & notification note drafts (read-only, de_scope isolated).

        Triages unfinalized cases in the user's authorized lab units into 4 review tiers:
        1. High Priority (Critical / MDRO / sterile-site positive) + copy-ready notification draft
        2. Medium Priority (Positive organism / AST intermediate / ID pending) + verification focus
        3. Low Risk (Negative / no-growth prelim) -> ready for fast-track batch MT review
        4. Not Tested / Incubating (no prelim result yet) -> elapsed wait tracking
        """
        import re

        sql = """
            SELECT s.accession_number,
                   COALESCE(t.description, 'Unknown Test') AS test_name,
                   COALESCE(r.value, '') AS result_val,
                   ROUND(EXTRACT(EPOCH FROM (NOW() - COALESCE(s.received_date, a.started_date, a.lastupdated))) / 3600.0::numeric, 1) AS wait_hours
            FROM de_scope.analysis a
            JOIN de_scope.sample_item si ON si.id = a.sampitem_id
            JOIN de_scope.sample s ON s.id = si.samp_id
            LEFT JOIN de_scope.test t ON t.id = a.test_id
            LEFT JOIN de_scope.result r ON r.analysis_id = a.id
            WHERE a.released_date IS NULL
            ORDER BY a.completed_date DESC NULLS LAST, s.received_date DESC NULLS LAST, s.accession_number
            LIMIT 80
        """
        queried = self._try_clinlims_query(sql, {})
        if queried is not None:
            _, raw_rows = queried
        else:
            raw_rows = [
                ["SIM-DEMO-0001", "Sputum culture", "Organism: Staphylococcus aureus; AST prelim: OXA R, VAN S; Suspected MRSA", 18.5],
                ["SIM-DEMO-0002", "Wound culture", "Organism: Pseudomonas aeruginosa (heavy growth); AST prelim: CIP I, MEM S", 14.0],
                ["SIM-DEMO-0003", "Urine culture", "No growth at 24h", 9.0],
                ["SIM-DEMO-0004", "Blood culture", "", 4.5],
            ]

        if queried is not None:
            self._patients_for_accessions([r[0] for r in raw_rows], _CURRENT_CTX.get())

        mdro_re = re.compile(
            r"\b(?:MRSA|CRKP|CRE|ESBL|VRE|CRAB|CRPA|MDRO|critical)\b|\b(?:OXA|MEM|IPM|ETP|VAN)\s*[:=]?\s*R\b",
            re.IGNORECASE,
        )
        pos_re = re.compile(
            r"(?:Organism\s*:|Growth\s+detected|heavy\s+growth|moderate\s+growth|\b(?:CIP|CAZ|FEP|TZP|CTX)\s*[:=]?\s*[IR]\b)",
            re.IGNORECASE,
        )
        neg_re = re.compile(
            r"(?:no\s+growth|no\s+organisms\s+seen|negative|normal\s+flora)",
            re.IGNORECASE,
        )
        sterile_re = re.compile(r"(?:blood|csf|sterile|fluid)", re.IGNORECASE)

        counts = {"high": 0, "medium": 0, "low": 0, "pending": 0}
        ranked: List[tuple] = []
        draft_blocks: List[str] = []

        for acc, test_name, res_val, wait_h in raw_rows:
            acc_s = str(acc or "")
            test_s = str(test_name or "Unknown Test")
            val_s = str(res_val or "").strip()
            wait_f = float(wait_h or 0.0)
            short_val = (val_s[:88] + "…") if len(val_s) > 88 else (val_s or ("（尚未輸入初報結果）" if is_zh else "(No preliminary result yet)"))

            if not val_s:
                counts["pending"] += 1
                tier_rank = 3
                tier_label = "⚪ 待上機／培養中" if is_zh else "Pending / Incubating"
                action_note = (
                    f"已收件 {wait_f:.1f}h，持續追蹤培養與上機進度。"
                    if is_zh
                    else f"Received {wait_f:.1f}h ago; monitor incubation / testing progress."
                )
            elif mdro_re.search(val_s) or (sterile_re.search(test_s) and pos_re.search(val_s) and not neg_re.search(val_s)):
                counts["high"] += 1
                tier_rank = 0
                tier_label = "🔴 高優先（危急／MDRO）" if is_zh else "HIGH (Critical / MDRO)"
                hit_terms = sorted({m.group(0).upper() for m in mdro_re.finditer(val_s)})
                tag_str = " / ".join(hit_terms) if hit_terms else ("無菌檢體陽性" if is_zh else "Sterile-site positive")
                draft = (
                    f"【待複核通報草稿】檢體 {acc_s}（{test_s}）檢出 {tag_str}，請複核藥敏判讀並通知臨床與感控評估隔離措施（待醫檢師簽發）。"
                    if is_zh
                    else f"[DRAFT - Pending MT Review] Specimen {acc_s} ({test_s}): {tag_str} detected. Verify AST and notify clinician/IPC before release."
                )
                action_note = draft
                if len(draft_blocks) < 3:
                    draft_blocks.append(f"- {draft}")
            elif pos_re.search(val_s) and not neg_re.search(val_s):
                counts["medium"] += 1
                tier_rank = 1
                tier_label = "🟡 中優先（陽性覆核）" if is_zh else "MEDIUM (Positive Review)"
                action_note = (
                    "【待複核重點】請確認菌名、藥敏（含 Intermediate）與檢體品質後簽發。"
                    if is_zh
                    else "[Review Focus] Confirm organism ID, AST (including Intermediate), and specimen quality before release."
                )
            else:
                counts["low"] += 1
                tier_rank = 2
                tier_label = "🟢 低風險（陰性快審）" if is_zh else "LOW (Negative Fast-Track)"
                action_note = (
                    "【可快速批次複核】陰性／無菌生長初報，檢視無誤後可批次簽發。"
                    if is_zh
                    else "[Fast-Track] Negative/no-growth prelim; ready for batch MT review and release."
                )

            ranked.append((tier_rank, -wait_f, [acc_s, test_s, tier_label, short_val, action_note]))

        ranked.sort(key=lambda x: (x[0], x[1]))
        table_rows = [item[2] for item in ranked[:30]]
        total_cases = len(raw_rows)
        severity = "CRITICAL" if counts["high"] > 0 else ("WARNING" if counts["medium"] > 0 else "INFO")

        if is_zh:
            summary = (
                f"已完成待驗證佇列預審分流（共 {total_cases} 件）："
                f"🔴 高優先危急／MDRO {counts['high']} 件、🟡 中優先陽性覆核 {counts['medium']} 件、"
                f"🟢 低風險陰性可快審 {counts['low']} 件、⚪ 待上機／培養中 {counts['pending']} 件。"
            )
            if draft_blocks:
                summary += "\n\n**高優先通報備註草稿（僅供醫檢師複核後使用，絕不自動送出）**：\n" + "\n".join(draft_blocks)
        else:
            summary = (
                f"Pre-validation triage complete ({total_cases} unfinalized cases): "
                f"HIGH (Critical/MDRO) {counts['high']}, MEDIUM (Positive Review) {counts['medium']}, "
                f"LOW (Negative Fast-Track) {counts['low']}, Pending/Incubating {counts['pending']}."
            )
            if draft_blocks:
                summary += "\n\n**High-Priority Notification Drafts (review before release; never auto-submitted)**:\n" + "\n".join(draft_blocks)

        return {
            "summary_text": summary,
            "kpi_cards": [
                {"label": "🔴 高優先（危急／MDRO）" if is_zh else "High (Critical/MDRO)", "value": counts["high"], "unit": ""},
                {"label": "🟡 中優先（陽性覆核）" if is_zh else "Medium (Positive)", "value": counts["medium"], "unit": ""},
                {"label": "🟢 陰性可快審" if is_zh else "Low (Fast-Track)", "value": counts["low"], "unit": ""},
                {"label": "⚪ 待上機／培養中" if is_zh else "Pending / Incubating", "value": counts["pending"], "unit": ""},
            ],
            "chart_spec": {
                "type": "bar",
                "title": "待驗證檢體臨床預審分流" if is_zh else "Pre-Validation Clinical Triage",
                "x_label": "分流等級" if is_zh else "Priority Tier",
                "y_label": "件數" if is_zh else "Cases",
                "data": [
                    {"label": "高優先危急／MDRO" if is_zh else "High (Critical/MDRO)", "value": counts["high"]},
                    {"label": "中優先陽性覆核" if is_zh else "Medium (Positive)", "value": counts["medium"]},
                    {"label": "低風險陰性快審" if is_zh else "Low (Fast-Track)", "value": counts["low"]},
                    {"label": "待上機／培養中" if is_zh else "Pending", "value": counts["pending"]},
                ],
            },
            "table_columns": (
                ["檢體編號", "檢驗項目", "預審分流", "初報結果摘要", "建議預審動作／通報草稿"]
                if is_zh
                else ["Accession", "Test", "Triage Tier", "Prelim Result", "Suggested Action / Draft Note"]
            ),
            "table_rows": table_rows,
            "metrics": {"variant": "triage", "total_cases": total_cases, **counts},
            "severity": severity,
        }

    def _run_overdue_tests(
        self, *, threshold_hours: int, is_zh: bool, threshold_minutes: Optional[int] = None
    ) -> Dict[str, Any]:
        eff_minutes = threshold_minutes if threshold_minutes else threshold_hours * 60
        sql = """
            SELECT s.accession_number,
                   COALESCE(t.description, 'Unknown Test') AS test_name,
                   COALESCE(ts.name, 'General') AS lab_unit,
                   ROUND(EXTRACT(EPOCH FROM (NOW() - COALESCE(s.received_date, a.started_date, a.lastupdated))) / 3600.0::numeric, 1) AS delay_hours
            FROM de_scope.analysis a
            JOIN de_scope.sample_item si ON si.id = a.sampitem_id
            JOIN de_scope.sample s ON s.id = si.samp_id
            LEFT JOIN de_scope.test t ON t.id = a.test_id
            LEFT JOIN de_scope.test_section ts ON ts.id = a.test_sect_id
            WHERE a.released_date IS NULL
              AND COALESCE(s.received_date, a.started_date, a.lastupdated) < NOW() - (:threshold_minutes * INTERVAL '1 minute')
            ORDER BY delay_hours DESC
            LIMIT 100
        """
        queried = self._try_clinlims_query(sql, {"threshold_minutes": eff_minutes})
        if queried is not None:
            _, rows = queried
        else:
            rows = [
                ["OE-2026-00412", "Blood Culture", "Microbiology", 41.5],
                ["OE-2026-00419", "HIV Viral Load", "Molecular", 34.0],
                ["OE-2026-00425", "Liver Function Panel", "Biochemistry", 28.2],
                ["OE-2026-00431", "Complete Blood Count", "Hematology", 25.4],
            ]

        if queried is not None:
            self._patients_for_accessions([r[0] for r in rows], _CURRENT_CTX.get())
        overdue_count = len(rows)
        max_delay = round(max((float(r[3] or 0) for r in rows), default=0.0), 1)
        severity = "CRITICAL" if overdue_count >= 10 or max_delay >= 48 else ("WARNING" if overdue_count > 0 else "INFO")

        summary = (
            f"偵測到 {overdue_count} 筆超過 {threshold_hours} 小時未完成的逾期檢驗，最長延遲 {max_delay} 小時。"
            if is_zh
            else f"Detected {overdue_count} overdue test(s) exceeding the {threshold_hours}h threshold (max delay: {max_delay}h)."
        )
        return {
            "summary_text": summary,
            "kpi_cards": [
                {"label": "逾期檢驗數" if is_zh else "Overdue Tests", "value": overdue_count, "unit": ""},
                {"label": "最長延遲" if is_zh else "Max Delay", "value": max_delay, "unit": "h"},
                {"label": "設定閾值" if is_zh else "Threshold", "value": threshold_hours, "unit": "h"},
            ],
            "chart_spec": {
                "type": "bar",
                "title": "逾期檢驗延遲時數 (Top)" if is_zh else "Top Overdue Tests by Delay (hours)",
                "x_label": "檢體編號" if is_zh else "Accession",
                "y_label": "延遲小時" if is_zh else "Delay (h)",
                "data": [{"label": str(r[0]), "value": float(r[3] or 0)} for r in rows[:10]],
            },
            "table_columns": ["Accession #", "Test", "Lab Unit", "Delay (h)"] if not is_zh else ["檢體編號", "檢驗項目", "科別", "延遲 (h)"],
            "table_rows": rows,
            "metrics": {
                "overdue_count": overdue_count,
                "max_delay_hours": max_delay,
                "threshold_hours": threshold_hours,
                **({"threshold_minutes": threshold_minutes} if threshold_minutes else {}),
            },
            "severity": severity,
        }

    def _run_abnormal_results(self, *, days: int, is_zh: bool) -> Dict[str, Any]:
        sql = """
            SELECT s.accession_number,
                   COALESCE(t.description, 'Unknown Test') AS test_name,
                   r.value AS result_value,
                   r.min_normal,
                   r.max_normal
            FROM de_scope.result r
            JOIN de_scope.analysis a ON a.id = r.analysis_id
            JOIN de_scope.sample_item si ON si.id = a.sampitem_id
            JOIN de_scope.sample s ON s.id = si.samp_id
            LEFT JOIN de_scope.test t ON t.id = a.test_id
            WHERE r.lastupdated >= NOW() - (:days * INTERVAL '1 day')
              AND r.result_type = 'N'
              AND r.value ~ '^-?[0-9]+(\\.[0-9]+)?$'
              AND (
                  (r.min_normal IS NOT NULL AND r.min_normal <> r.max_normal AND r.value::double precision < r.min_normal)
                  OR (r.max_normal IS NOT NULL AND r.min_normal <> r.max_normal AND r.value::double precision > r.max_normal)
              )
            ORDER BY r.lastupdated DESC
            LIMIT 100
        """
        queried = self._try_clinlims_query(sql, {"days": days})
        if queried is not None:
            _, rows = queried
        else:
            rows = [
                ["OE-2026-00501", "Serum Potassium", "6.4", 3.5, 5.1],
                ["OE-2026-00508", "Hemoglobin", "6.8", 12.0, 16.0],
                ["OE-2026-00514", "Fasting Glucose", "285", 70.0, 100.0],
            ]

        if queried is not None:
            self._patients_for_accessions([r[0] for r in rows], _CURRENT_CTX.get())
        abnormal_count = len(rows)
        severity = "CRITICAL" if abnormal_count > 0 else "INFO"
        # G2：另以聚合查詢（不受 limit 100 影響）計算危急值筆數；失敗時不回報分級而非猜測
        critical_count: Optional[int] = None
        crit_sql = f"""
            SELECT COUNT(*) AS total,
                   COUNT(*) FILTER (WHERE cl.name IS NOT NULL AND
                       (r.value::double precision < cl.lo OR r.value::double precision > cl.hi)) AS critical
            FROM de_scope.result r
            JOIN de_scope.analysis a ON a.id = r.analysis_id
            LEFT JOIN de_scope.test t ON t.id = a.test_id
            LEFT JOIN (VALUES {_CRIT_VALUES}) AS cl(name, lo, hi) ON cl.name = t.description
            WHERE r.lastupdated >= NOW() - (:days * INTERVAL '1 day')
              AND r.result_type = 'N'
              AND r.value ~ '^-?[0-9]+(\\.[0-9]+)?$'
              AND (
                  (r.min_normal IS NOT NULL AND r.min_normal <> r.max_normal AND r.value::double precision < r.min_normal)
                  OR (r.max_normal IS NOT NULL AND r.min_normal <> r.max_normal AND r.value::double precision > r.max_normal)
              )
        """
        cq = self._try_clinlims_query(crit_sql, {"days": days}) if queried is not None else None
        if cq is not None and cq[1]:
            total_all, critical_count = int(cq[1][0][0]), int(cq[1][0][1])
            abnormal_count = total_all
            # G2（Mark 決議 12/8）：有危急值才 CRITICAL；僅一般異常為 WARNING（唯讀、僅在聚合查詢成功時；失敗則維持原行為）
            severity = "CRITICAL" if critical_count > 0 else ("WARNING" if abnormal_count > 0 else "INFO")

        summary = (
            f"近 {days} 天共偵測到 {abnormal_count} 筆超出參考區間的異常/危急檢驗結果，請立即覆核。"
            if is_zh
            else f"Detected {abnormal_count} abnormal/out-of-range result(s) in the past {days} day(s)."
        )
        return {
            "summary_text": summary,
            "kpi_cards": [
                {"label": "異常結果筆數" if is_zh else "Abnormal Results", "value": abnormal_count, "unit": ""},
                {"label": "統計天數" if is_zh else "Lookback Window", "value": days, "unit": "d"},
            ],
            "chart_spec": {
                "type": "bar",
                "title": "異常檢驗結果數值" if is_zh else "Recent Abnormal Results",
                "x_label": "檢驗項目" if is_zh else "Test",
                "y_label": "結果數值" if is_zh else "Value",
                "data": [
                    {"label": f"{r[0]} ({r[1]})", "value": float(r[2]) if str(r[2]).replace(".", "", 1).replace("-", "", 1).isdigit() else 1.0}
                    for r in rows[:10]
                ],
            },
            "table_columns": ["Accession #", "Test", "Value", "Min Normal", "Max Normal"] if not is_zh else ["檢體編號", "檢驗項目", "結果值", "參考下限", "參考上限"],
            "table_rows": rows,
            "metrics": {
                "abnormal_count": abnormal_count,
                "days": days,
                **(
                    {"critical_count": critical_count, "abnormal_noncritical_count": abnormal_count - critical_count}
                    if critical_count is not None
                    else {}
                ),
            },
            "severity": severity,
        }

    def _run_open_nces(self, *, threshold_days: int, is_zh: bool) -> Dict[str, Any]:
        sql = """
            SELECT COALESCE(nce.nce_number, CAST(nce.id AS TEXT)) AS nce_number,
                   COALESCE(nce.title, nce.name, 'Untitled NCE') AS title,
                   COALESCE(nce.status, 'OPEN') AS status,
                   COALESCE(nce.severity, 'MEDIUM') AS severity,
                   GREATEST(0, (CURRENT_DATE - COALESCE(nce.report_date, CURRENT_DATE))) AS open_days
            FROM de_scope.nc_event nce
            WHERE nce.date_completed IS NULL
              AND COALESCE(UPPER(nce.status), 'OPEN') NOT IN ('CLOSED', 'COMPLETED')
              AND COALESCE(nce.report_date, CURRENT_DATE) <= CURRENT_DATE - (:threshold_days * INTERVAL '1 day')
            ORDER BY open_days DESC
            LIMIT 100
        """
        queried = self._try_clinlims_query(sql, {"threshold_days": threshold_days})
        if queried is not None:
            _, rows = queried
        else:
            rows = [
                ["NCE-2026-014", "Hemolyzed specimen received", "OPEN", "HIGH", 12],
                ["NCE-2026-019", "Cold chain temperature excursion", "IN_PROGRESS", "CRITICAL", 9],
                ["NCE-2026-022", "Missing requisition barcode", "OPEN", "MEDIUM", 8],
            ]

        open_count = len(rows)
        max_open_days = max((int(r[4] or 0) for r in rows), default=0)
        severity = "CRITICAL" if any(str(r[3]).upper() == "CRITICAL" for r in rows) else ("WARNING" if open_count > 0 else "INFO")

        summary = (
            f"共偵測到 {open_count} 件未結案超過 {threshold_days} 天的不合格事件 (NCE)，最久已開啟 {max_open_days} 天。"
            if is_zh
            else f"Detected {open_count} open non-conformity event(s) exceeding {threshold_days} day(s) (oldest: {max_open_days} days)."
        )
        return {
            "summary_text": summary,
            "kpi_cards": [
                {"label": "未結案 NCE 數" if is_zh else "Open NCEs", "value": open_count, "unit": ""},
                {"label": "最久未結案天數" if is_zh else "Oldest Open", "value": max_open_days, "unit": "d"},
            ],
            "chart_spec": {
                "type": "bar",
                "title": "未結案 NCE 開啟天數" if is_zh else "Open NCE Age (days)",
                "x_label": "NCE 編號" if is_zh else "NCE #",
                "y_label": "天數" if is_zh else "Open Days",
                "data": [{"label": str(r[0]), "value": float(r[4] or 0)} for r in rows[:10]],
            },
            "table_columns": ["NCE #", "Title", "Status", "Severity", "Open Days"] if not is_zh else ["NCE 編號", "事件標題", "狀態", "嚴重度", "開啟天數"],
            "table_rows": rows,
            "metrics": {"open_nce_count": open_count, "max_open_days": max_open_days, "threshold_days": threshold_days},
            "severity": severity,
        }
