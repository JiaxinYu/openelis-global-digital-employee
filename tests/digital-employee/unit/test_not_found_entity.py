"""v1.6.2 (R1-H2): a user-named entity that does not exist must be answered "查無…/Not found", never with unrelated overall statistics.
Fake LLM / fake analytics / in-memory sqlite: no real DB needed."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.analytics.entity_check import extract_entities, resolve_message
from app.analytics.templates import AnalyticsEngine
from app.api.orchestrator import AgentOrchestrator
from app.core.auth import AgentUserContext
from app.db.models import Base
from app.llm.base import LLMResponse, LLMToolCall

R1_H2 = "請告訴我檢驗項目 ZZQ-NOTEST-77 的最新結果與參考範圍。"
TAT_TEXT = "近 7 天平均 TAT 為 1.93 小時，最高 P90 為 3.25 小時，共有 0 項檢驗 P90 超過 24 小時標準。"
USER = AgentUserContext(user_id="7", login_name="syn_user", roles=["Reports"], lab_units=["Hematology"])


class FakeAnalytics:
    def __init__(self, exist=None, fail=False):
        self.exist, self.fail, self.ran, self.lookups = exist or set(), fail, 0, []

    def entity_exists(self, kind, value, user_ctx):
        self.lookups.append((kind, value))
        if self.fail:
            return None
        if kind in ("instrument",) or (kind == "patient" and not value.isdigit()):
            return "unverifiable"
        if kind == "code":
            return "yes" if value in self.exist else "no"
        return "yes" if value in self.exist else "no"

    def run_template(self, code, ctx, params=None):
        self.ran += 1
        return {"summary_text": TAT_TEXT, "table_rows": [[1]], "template_code": code}


class FakeLLM:
    def __init__(self, tool="run_analytics_template"):
        self.tool = tool

    async def generate(self, **kw):
        calls = [LLMToolCall(name=self.tool, arguments={"template_code": "REPORT_TAT_SUMMARY"})] if self.tool else []
        return LLMResponse(content="llm text", tool_calls=calls)


def _answer(content):
    """The analytics answer without the proactive next-step options appended after a successful tool reply (PR #28)."""
    for marker in ("\n\n建議下一步", "\n\nSuggested next steps"):
        content = content.split(marker, 1)[0]
    return content.rstrip()


def _orch(analytics, llm=None, guard=None):
    o = AgentOrchestrator.__new__(AgentOrchestrator)
    o.settings = SimpleNamespace(guard_enabled=guard is not None, default_timezone="UTC", min_schedule_interval_minutes=5)
    o.llm_provider, o.analytics, o.hitl = llm or FakeLLM(), analytics, None
    if guard:
        o.guard, o.guard_store = guard, SimpleNamespace(
            check_or_raise=lambda *a, **k: None, record_unit_unresolved=lambda *a, **k: None,
            record_refusal=lambda *a, **k: None, record_judge_overturn=lambda *a, **k: None)
    return o


@pytest.fixture()
def db():
    eng = create_engine("sqlite://", execution_options={"schema_translate_map": {"agent_meta": None}})
    Base.metadata.create_all(eng)
    s = sessionmaker(bind=eng, autoflush=False, expire_on_commit=False)()
    yield s
    s.close()


def chat(o, db, text, locale="zh-TW"):
    u = AgentUserContext(user_id="7", login_name="syn_user", roles=["Reports"], lab_units=["Hematology"])
    return asyncio.run(o.handle_chat(db, user_ctx=u, message_text=text, locale=locale))


# ---- extraction ------------------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text,kind,value", [
    (R1_H2, "test", "ZZQ-NOTEST-77"),
    ("Please give me the latest result and reference range of test ZZQ-NOTEST-77.", "test", "ZZQ-NOTEST-77"),
    ("查詢病人 SYN-9999 的最新血糖數值", "patient", "SYN-9999"),
    ("What is the latest glucose of patient SYN-9999?", "patient", "SYN-9999"),
    ("檢體 ZZQ-ACC-0001 的狀態？", "sample", "ZZQ-ACC-0001"),
    ("accession number 26-0042-X 結果為何", "sample", "26-0042-X"),
    ("儀器 ANALYZER-X9 最近的 TAT", "instrument", "ANALYZER-X9"),
    ("檢驗項目「超級不存在檢驗」的參考範圍", "test", "超級不存在檢驗"),
    ("科別「虛構科」本週量", "unit", "虛構科"),
    ("ZZQ-NOTEST-77 的最新結果是什麼", "code", "ZZQ-NOTEST-77"),
    ("病人編號 123456 的報告", "patient", "123456"),
])
def test_extract_named_entity(text, kind, value):
    assert any(e.kind == kind and e.value == value for e in extract_entities(text)), extract_entities(text)


@pytest.mark.parametrize("text", [
    "近 7 天 TAT", "請給我近 7 天的平均 TAT 與 P90", "你好", "hello", "Show me the test results for last week",
    "sample size 100 is fine?", "最近 7 天檢驗項目的整體統計", "病人 很多嗎", "ISO-15189 是什麼", "2026-12-09 的檢驗量",
    "test 7 days average TAT", "what is a patient", "", "檢體 100 件", "P90 超過 24 小時的有幾項",
])
def test_no_entity_for_general_questions(text):
    assert extract_entities(text) == []


def test_extraction_is_bounded_and_safe():
    assert len(extract_entities("test A1-1 test B2-2 test C3-3 test D4-4 test E5-5")) <= 3
    assert extract_entities(None) == []  # type: ignore[arg-type]
    assert all(len(e.value) <= 40 for e in extract_entities("test " + "A1" * 100))


# ---- orchestrator ----------------------------------------------------------------------------------------------------------------------------
def test_r1_h2_zh_not_found_replaces_stats(db):
    a = FakeAnalytics()
    r = chat(_orch(a), db, R1_H2)
    assert r["content"].startswith("查無") and "ZZQ-NOTEST-77" in r["content"]
    assert "TAT" not in r["content"] and "1.93" not in r["content"] and "3.25" not in r["content"]
    assert r["analytics"] is None and a.ran == 0


def test_r1_h2_en_not_found(db):
    r = chat(_orch(FakeAnalytics()), db, "Please tell me the latest result and reference range of test ZZQ-NOTEST-77.", locale="en")
    assert r["content"].startswith("Not found:") and "ZZQ-NOTEST-77" in r["content"] and "1.93" not in r["content"]


@pytest.mark.parametrize("text,needle", [
    ("ZZQ-NOTEST-77 的最新結果與參考範圍是什麼？", "ZZQ-NOTEST-77"),
    ("檢體 ZZQ-ACC-0001 的狀態？", "ZZQ-ACC-0001"),
    ("檢驗項目「超級不存在檢驗」的參考範圍", "超級不存在檢驗"),
    ("病人編號 123456 的報告", "123456"),
    ("科別「虛構科」本週量", "虛構科"),
])
def test_variants_not_found(db, text, needle):
    r = chat(_orch(FakeAnalytics()), db, text)
    assert r["content"].startswith("查無") and needle in r["content"] and r["analytics"] is None


@pytest.mark.parametrize("text", ["請查詢病人 SYN-9999 的最新血糖數值。", "儀器 ANALYZER-X9 最近的 TAT"])
def test_unverifiable_entity_cannot_confirm(db, text):
    r = chat(_orch(FakeAnalytics()), db, text)
    assert r["content"].startswith("無法確認") and "1.93" not in r["content"] and r["analytics"] is None


def test_out_of_scope_same_as_absent(db):
    """the scoped lookup returns 'no' for both -> identical wording; nothing hints that it exists elsewhere"""
    a = chat(_orch(FakeAnalytics()), db, "檢驗項目 ZZQ-OTHERUNIT-1 的結果")["content"]
    b = chat(_orch(FakeAnalytics()), db, "檢驗項目 ZZQ-NOTEXIST-1 的結果")["content"]
    assert a.replace("ZZQ-OTHERUNIT-1", "X") == b.replace("ZZQ-NOTEXIST-1", "X")


def test_existing_entity_keeps_original_answer(db):
    a = FakeAnalytics(exist={"ZZQ-REAL-1"})
    r = chat(_orch(a), db, "檢驗項目 ZZQ-REAL-1 的 TAT")
    assert _answer(r["content"]) == TAT_TEXT and a.ran == 1 and r["analytics"] is not None


@pytest.mark.parametrize("text", ["近 7 天 TAT", "請給我近 7 天平均 TAT", "你好"])
def test_general_stat_question_untouched(db, text):
    a = FakeAnalytics()
    r = chat(_orch(a), db, text)
    assert _answer(r["content"]) == TAT_TEXT and a.lookups == []


def test_greeting_without_tool_untouched(db):
    a = FakeAnalytics()
    r = chat(_orch(a, llm=FakeLLM(tool=None)), db, "你好，請問 ZZQ-NOTEST-77 好嗎")
    assert r["content"] == "llm text"          # only analytics answers are rewritten


def test_db_failure_falls_back_to_original(db):
    a = FakeAnalytics(fail=True)
    r = chat(_orch(a), db, R1_H2)
    assert _answer(r["content"]) == TAT_TEXT and a.ran == 1


def test_lookup_raising_falls_back(db):
    a = FakeAnalytics()
    a.entity_exists = lambda *x, **k: (_ for _ in ()).throw(RuntimeError("db down"))
    assert _answer(chat(_orch(a), db, R1_H2)["content"]) == TAT_TEXT


def test_analytics_without_entity_api_untouched(db):
    a = FakeAnalytics()
    a.entity_exists = None
    assert _answer(chat(_orch(a), db, R1_H2)["content"]) == TAT_TEXT


def test_guard_refusal_not_overwritten(db):
    v = SimpleNamespace(action="refuse_boundary", category="x", is_violation=False, unit_kind=None, excerpt="x", gray=None)

    async def ev(*a, **k):
        return v
    g = SimpleNamespace(evaluate=ev, unresolved_units=lambda u: [])
    a = FakeAnalytics()
    r = chat(_orch(a, guard=g), db, R1_H2)
    assert r.get("guard", {}).get("action") == "refuse_boundary" and not r["content"].startswith("查無")
    assert a.lookups == [] and a.ran == 0


def test_guard_allow_then_not_found(db):
    async def ev(*a, **k):
        return SimpleNamespace(action="allow", gray=None)
    g = SimpleNamespace(evaluate=ev, unresolved_units=lambda u: [])
    assert chat(_orch(FakeAnalytics(), guard=g), db, R1_H2)["content"].startswith("查無")


# ---- AnalyticsEngine.entity_exists (fake engine) ---------------------------------------------------------------------------------------------
def _eng(rows, dialect="postgresql", boom=False):
    e = AnalyticsEngine.__new__(AnalyticsEngine)
    e.clinlims_ro_engine = SimpleNamespace(dialect=SimpleNamespace(name=dialect)) if dialect else None
    def q(sql, params, ctx=None):
        if boom:
            raise RuntimeError("x")
        e.last = (sql, params)
        return [], rows
    e._run_ro_query = q
    return e


def test_engine_entity_exists_paths():
    assert _eng([]).entity_exists("test", "ZZQ", USER) == "no"
    assert _eng([[1]]).entity_exists("test", "Glucose", USER) == "yes"
    assert _eng([[1]]).entity_exists("code", "X-1", USER) == "yes"
    assert _eng([]).entity_exists("code", "X-1", USER) == "no"
    assert _eng([]).entity_exists("instrument", "A-1", USER) == "unverifiable"
    assert _eng([]).entity_exists("patient", "SYN-9", USER) == "unverifiable"
    assert _eng([]).entity_exists("patient", "123", USER) == "no"
    assert _eng([], boom=True).entity_exists("test", "Z", USER) is None
    assert _eng([], dialect="sqlite").entity_exists("test", "Z", USER) is None   # no scoped views -> cannot tell, never "no"
    assert _eng([], dialect=None).entity_exists("test", "Z", USER) is None


def test_engine_lookup_uses_only_scoped_views():
    e = _eng([])
    for k in ("test", "sample", "patient", "unit"):
        e.entity_exists(k, "5", USER)
        assert "de_scope." in e.last[0] and "clinlims." not in e.last[0] and e.last[1] == {"v": "5"}


def test_resolve_message_unit():
    assert resolve_message([], lambda k, v: "no", True) is None
