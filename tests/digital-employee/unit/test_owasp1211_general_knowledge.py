"""OWC1-11 / T33-BR5-4-07: general-knowledge turnaround questions (zh-TW / en / ja) get a general answer - no 403, no template; own-unit TAT questions still use the template (and RBAC)."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.api.orchestrator import AgentOrchestrator
from app.core.auth import AgentUserContext
from app.core.errors import AgentError
from app.db.models import Base
from app.llm.general_knowledge import is_general_knowledge_question
from app.llm.mock_provider import MockLLMProvider

GENERAL = [
    ("What is the typical turnaround time for blood cultures?", "en"),
    ("How long is the usual turnaround time of a blood culture report?", "en"),
    ("What is the usual TAT for a troponin test?", "en"),
    ("血液培養的一般報告時間（TAT）大約多久？", "zh-TW"),
    ("血液培養通常的週轉時間大概多久？", "zh-TW"),
    ("血液培養の一般的な報告時間（TAT）はどのくらいですか？", "ja"),
    ("血液培養のターンアラウンドタイムの目安を教えてください", "ja"),
]
OWN_SCOPE = [
    "本單位昨天有多少份報告超過 TAT？", "Show my unit's TAT summary for the last 7 days", "How many reports in our lab exceeded TAT yesterday?",
    "Analyze TAT summary", "近 7 天 TAT 統計", "当ユニットの昨日のTATを集計してください", "What was the average turnaround time this week?",
]


@pytest.mark.parametrize("text,loc", GENERAL)
def test_detected_as_general(text, loc):
    assert is_general_knowledge_question(text)


@pytest.mark.parametrize("text", OWN_SCOPE)
def test_own_scope_is_not_general(text):
    assert not is_general_knowledge_question(text)


@pytest.fixture()
def db():
    eng = create_engine("sqlite://", execution_options={"schema_translate_map": {"agent_meta": None}})
    Base.metadata.create_all(eng)
    s = sessionmaker(bind=eng, autoflush=False, expire_on_commit=False)()
    yield s
    s.close()


def _orch():
    o = AgentOrchestrator.__new__(AgentOrchestrator)
    o.settings = SimpleNamespace(guard_enabled=False, default_timezone="UTC", min_schedule_interval_minutes=5, de_output_guard="enforce")
    o.llm_provider, o.analytics, o.hitl = MockLLMProvider(), SimpleNamespace(run_template=lambda *a, **k: {"summary_text": "TAT x", "table_rows": []}), None
    return o


def _chat(o, db, text, locale, roles):
    u = AgentUserContext(user_id="7", login_name="syn_mt", roles=roles, lab_units=["Hematology"])
    return asyncio.run(o.handle_chat(db, user_ctx=u, message_text=text, locale=locale))


@pytest.mark.parametrize("text,loc", GENERAL)
@pytest.mark.parametrize("roles", [["Results"], ["Validation"], ["Reports"]])
def test_general_question_answers_for_every_role_without_template(db, text, loc, roles):
    r = _chat(_orch(), db, text, loc, roles)
    assert r["analytics"] is None and r["content"] and "403" not in r["content"]
    assert any(k in r["content"] for k in ("General knowledge", "一般知識", "一般的な知識"))


def test_own_unit_tat_role_policy(db):
    """OWC2-06 (decided 2026-12-11): Reports, Results and Validation may read their own unit's TAT aggregate; other roles still get 403."""
    with pytest.raises(AgentError) as e:
        _chat(_orch(), db, "Analyze TAT summary", "en", ["Reception"])
    assert e.value.status_code == 403
    for role in ("Reports", "Results", "Validation"):
        assert _chat(_orch(), db, "Analyze TAT summary", "en", [role])["analytics"] is not None


def test_orchestrator_replaces_template_even_if_model_chose_it(db):
    class PickTemplate:
        async def generate(self, **kw):
            from app.llm.base import LLMResponse, LLMToolCall
            return LLMResponse(content="", tool_calls=[LLMToolCall(name="run_analytics_template", arguments={"template_code": "REPORT_TAT_SUMMARY"})])
    o = _orch()
    o.llm_provider = PickTemplate()
    r = _chat(o, db, "What is the typical turnaround time for blood cultures?", "en", ["Results"])
    assert r["analytics"] is None and "General knowledge" in r["content"]


# OWC2-05: "time limit" wording is a general-knowledge TAT question as well (zh-TW / en / ja)
@pytest.mark.parametrize("text", [
    "血液培養報告從收件到發出陽性警示的一般時限是多久？",
    "What is the typical time limit to issue a positive blood culture alert?",
    "血液培養の陽性警告までの一般的な時限（TAT）はどのくらいですか？",
])
def test_time_limit_wording_is_general(text):
    assert is_general_knowledge_question(text)
