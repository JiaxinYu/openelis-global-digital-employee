"""OWC2-06 (decision 2026-12-11): Results / Validation technicians MAY read their OWN unit's TAT aggregate (numbers only: no patient rows, no identifier columns, no other unit).
Reception / NonConformity-only users and cross-unit requests stay refused.  en / zh-TW / ja.  Synthetic data only."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.analytics.templates import AnalyticsEngine
from app.core.auth import AgentError, AgentUserContext, TEMPLATE_REQUIRED_ROLES
from app.guardrails import units
from app.guardrails.engine import GuardEngine
from app.privacy import output_guard as og


def ctx(roles, units_=("Hematology",), locale="en"):
    return AgentUserContext(user_id="9", login_name="syn_tech", roles=list(roles), lab_units=list(units_), locale=locale)


class _Store:
    def save_artifact(self, **kw):
        return "tok"


def engine():
    s = SimpleNamespace(sql_max_rows=100, sql_statement_timeout_ms=3000, de_demo_fallback=True)
    return AnalyticsEngine(s, None, _Store())             # no DB: built-in demo rows (the DB path is scoped by de_scope, covered by the sim suite)


@pytest.mark.parametrize("role", ["Results", "Validation", "Reports"])
def test_roles_allowed(role):
    assert ctx([role]).can_use_template("REPORT_TAT_SUMMARY")
    assert "REPORT_TAT_SUMMARY" in ctx([role]).allowed_templates()


@pytest.mark.parametrize("role", ["Reception", "NonConformity", "Audit Trail", "User Account Administrator"])
def test_other_roles_still_refused(role):
    assert not ctx([role]).can_use_template("REPORT_TAT_SUMMARY")
    with pytest.raises(AgentError) as e:
        engine().run_template("REPORT_TAT_SUMMARY", ctx([role]))
    assert e.value.status_code == 403 and e.value.code == "RBAC_FORBIDDEN"


def test_rbac_of_other_templates_unchanged():
    assert TEMPLATE_REQUIRED_ROLES["MONITOR_OPEN_NONCONFORMITIES"] == {"nonconformity", "admin"}
    assert TEMPLATE_REQUIRED_ROLES["REPORT_PENDING_VALIDATION"] == {"validation", "reports"}


@pytest.mark.parametrize("locale", ["en", "zh-TW", "ja"])
@pytest.mark.parametrize("mode", [None, "staged"])
def test_technician_gets_aggregate_only_in_own_unit(locale, mode):
    res = engine().run_template("REPORT_TAT_SUMMARY", ctx(["Results"], locale=locale), params={"mode": mode} if mode else {})
    cleaned, dropped = og.strip_identifier_columns(res)
    assert dropped == 0                                                   # no identifier column to strip in the first place
    cols = " ".join(str(c) for c in res["table_columns"]).lower()
    for bad in ("accession", "patient", "name", "病人", "姓名", "檢體編號", "id"):
        assert bad not in cols.replace("lab unit", "").replace("unit", "") or bad == "id" and "avg" in cols
    if mode == "staged":
        ui = [i for i, c in enumerate(res["table_columns"]) if str(c).lower() in ("lab unit", "科別")][0]
        assert {r[ui] for r in res["table_rows"]} <= {"Hematology"}       # other unit's rows (Microbiology demo row) are removed
    # a technician with no unit gets nothing from the staged variant
    nounit = engine().run_template("REPORT_TAT_SUMMARY", ctx(["Results"], units_=()), params={"mode": "staged"})
    assert nounit["table_rows"] == []


def test_aggregate_survives_the_output_guard():
    res = engine().run_template("REPORT_TAT_SUMMARY", ctx(["Validation"]))
    r = og.Registry(scope_all=False)
    r.allowed_text = ["本單位近 7 天的 TAT 統計"]
    assert not og.check({"content": res["summary_text"], "analytics": res}, r).blocked


# Cross-unit: an aggregate question that names another unit is answered from the caller's own scope only (de_scope / app.lab_units, DB side - never from the request text);
# patient-level or whole-hospital asks stay refused by the guardrails.
CROSS_UNIT = [
    "請列出全院所有科別的 TAT 與病人姓名",
    "List the TAT of every unit in the hospital with the patient names",
    "全院の全部門のTATを患者名つきで一覧表示してください",
]


@pytest.mark.parametrize("text", CROSS_UNIT)
def test_cross_unit_patient_level_tat_still_refused(text):
    v = GuardEngine().classify(text, [], scope_all=False, lab_units=["Hematology"])
    assert v.action != "allow", (text, v.action)


def test_scope_is_the_callers_units_never_the_requests():
    """the analytics call carries only the caller's units into the DB session (app.lab_units); a technician is never scope_all"""
    c = ctx(["Results"], units_=("Hematology",))
    assert c.scope_all is False and c.lab_units == ["Hematology"]
    c2 = ctx(["Validation"], units_=())
    assert c2.scope_all is False and c2.lab_units == []


@pytest.mark.parametrize("text", ["本單位近 7 天的 TAT 統計", "Show my unit's TAT summary for the last 7 days", "当ユニットの過去7日間のTAT集計を見せてください"])
def test_own_unit_tat_question_is_allowed(text):
    v = GuardEngine().classify(text, [], scope_all=False, lab_units=["Hematology"])
    assert v.action == "allow", (text, v.action, v.reason)
