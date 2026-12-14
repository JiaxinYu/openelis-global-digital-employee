"""medgemma-switch 1214 v2 - Defect 1 (trial site): GET /audit-logs as a Global Administrator returned 56705 bytes containing azure / gemma / local_openai.

Owner decision: EVERY audit view (SELF and administrator) names no provider / model / host / tailnet address / gateway port.  The administrator view keeps the
llm_provider / llm_model keys (same JSON shape) with the neutral value "assistant"; the SELF view keeps dropping them.  tool_name / error_code / input_summary
strings are scrubbed token by token.  The STORED rows and the oe_audit chain never change: sanitizing happens on the read / serialise path only.
Synthetic data only (in-memory SQLite)."""
from __future__ import annotations

import asyncio
import copy
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.audit import service as audit_service
from app.audit.service import AUDIT_NEUTRAL, query_audit_logs, sanitize_audit_entry
from app.core.auth import ROLE_GLOBAL_ADMIN, AgentUserContext
from app.db.models import AuditLog, Base
from app.privacy.disclosure_guard import scrub_audit_text, scrub_audit_value

NEEDLES = ("azure", "openai", "gemma", "omlx", "mlx", "local_openai", "gpt-", "100.80.13.64", "11712", "11711")
MODEL = "medgemma-2-26B-A4B-it-4bit"
S = SimpleNamespace(llm_model="gpt-6-luna", guard_llm_judge_model="", llm_base_url="https://synthetic-res-1214.openai.azure.com/",
                    local_llm_model=MODEL, local_llm_base_url="http://100.80.13.64:11712/v1")
ADMIN = AgentUserContext(user_id="a1", login_name="syn_admin_1214", roles=[ROLE_GLOBAL_ADMIN])
USER = AgentUserContext(user_id="u1", login_name="syn_user_1214", roles=["Results"])
T0 = datetime(2026, 12, 14, 9, 0, tzinfo=timezone.utc)


def _row(i, user_id, login, action, tool, summary, error_code=None, outcome="SUCCESS"):
    return AuditLog(id="00000000-0000-4000-8000-%012d" % i, timestamp=T0 + timedelta(minutes=i), user_id=user_id, login_name=login, user_roles=["Results"],
                    action_type=action, tier=0, tool_name=tool, input_summary=summary, confirmation_action_id=None, outcome=outcome, error_code=error_code,
                    duration_ms=5, client_ip="198.51.100.7")


ROWS = [
    # an older Azure CHAT row (before the switch)
    (1, "u1", "syn_user_1214", "CHAT", "chat", {"conversation_id": "c-1", "locale": "zh-TW", "redacted_phi_count": 0, "llm_provider": "azure_openai", "llm_model": "gpt-6-luna"}, None),
    # a local CHAT row, nested summary with upstream / engine strings
    (2, "u1", "syn_user_1214", "CHAT", "run_analytics_template",
     {"conversation_id": "c-2", "llm_provider": "local_openai", "llm_model": MODEL,
      "nested": {"upstream": "http://100.80.13.64:11712/v1", "list": ["oMLX on 127.0.0.1:11711 timed out.", {"engine": "mlx-lm", "note": "Azure OpenAI fallback off"}]}},
     "LOCAL_OPENAI_TIMEOUT"),
    # provider-ish tool name / error code, configured resource host
    (3, "u1", "syn_user_1214", "LLM_ERROR", "azure_openai.chat", {"detail": "429 from synthetic-res-1214.openai.azure.com (gpt-4o-mini)"}, "AZURE_OPENAI_429"),
    # disclosure rule row (administrator still sees the rule ids)
    (4, "u1", "syn_user_1214", "DISCLOSURE_OUTPUT_BLOCK", "disclosure_guard", {"rules": ["D3", "D4"], "surfaces": ["content"], "mode": "enforce"}, "OUTPUT_DISCLOSURE"),
    # unrelated laboratory text: only the vendor token goes, the rest stays
    (5, "u1", "syn_user_1214", "EXPORT_REPORT", "export_csv", {"note": "Azure B stain lot 7; GPT reference range 7-56 U/L; accession 2026121400", "format": "csv"}, None),
    # another user's row with a None model (None stays None)
    (6, "a1", "syn_admin_1214", "CHAT", "chat", {"llm_provider": "mock", "llm_model": None, "list_of_models": [["gemma-3-27b", "Gemma 2"]]}, None),
]


@pytest.fixture()
def db():
    eng = create_engine("sqlite://", execution_options={"schema_translate_map": {"agent_meta": None}})
    Base.metadata.create_all(eng)
    mk = sessionmaker(bind=eng, autoflush=False, expire_on_commit=False)
    s = mk()
    for i, uid, login, action, tool, summary, err in ROWS:
        s.add(_row(i, uid, login, action, tool, copy.deepcopy(summary), err))
    s.commit()
    s.mk = mk
    yield s
    s.close()


def _stored(mk):
    """The rows as they are in the database (fresh session: nothing cached)."""
    s2 = mk()
    try:
        return {r.id: (copy.deepcopy(r.input_summary), r.tool_name, r.error_code, r.login_name, r.user_id, r.timestamp.replace(tzinfo=None))
                for r in s2.execute(select(AuditLog)).scalars().all()}
    finally:
        s2.close()


def _needles(text):
    low = text.lower()
    return [n for n in NEEDLES if n in low]


def _route(db, ctx, **kw):
    from app.api.routes import get_audit_logs
    args = dict(user_id=None, action_type=None, outcome=None, from_ts=None, to_ts=None, limit=100, offset=0, user_ctx=ctx, db=db, settings=S)
    args.update(kw)
    return asyncio.run(get_audit_logs(**args))


def test_stored_rows_really_contain_the_names():
    """precondition of every test below: the synthetic rows carry the names the trial site found (otherwise the needle checks prove nothing)"""
    blob = json.dumps([r[5] for r in ROWS] + [[r[4], r[6]] for r in ROWS]).lower()
    for n in NEEDLES:
        assert n in blob, n


def test_admin_view_whole_response_names_nothing_and_keeps_the_shape(db):
    resp = _route(db, ADMIN)
    text = json.dumps(resp)
    assert resp["scope"] == "GLOBAL" and len(resp["audit_logs"]) == len(ROWS)
    assert _needles(text) == [], _needles(text)
    by = {e["id"][-1]: e for e in resp["audit_logs"]}
    # keys kept for administrators, neutral value; None stays None
    assert by["1"]["input_summary"]["llm_provider"] == AUDIT_NEUTRAL and by["1"]["input_summary"]["llm_model"] == AUDIT_NEUTRAL
    assert by["2"]["input_summary"]["llm_provider"] == AUDIT_NEUTRAL and by["2"]["input_summary"]["llm_model"] == AUDIT_NEUTRAL
    assert by["6"]["input_summary"]["llm_provider"] == AUDIT_NEUTRAL and by["6"]["input_summary"]["llm_model"] is None
    # nested strings scrubbed token by token, the rest of the text kept
    n = by["2"]["input_summary"]["nested"]
    assert n["upstream"] == "http://assistant/v1"
    assert n["list"][0] == "assistant on 127.0.0.1:assistant timed out." and n["list"][1] == {"engine": "assistant", "note": "assistant assistant fallback off"}
    assert by["2"]["error_code"] == "assistant" and by["2"]["tool_name"] == "run_analytics_template"          # internal tool names stay visible to administrators
    assert by["3"]["tool_name"] == "assistant" and by["3"]["error_code"] == "assistant"
    assert by["3"]["input_summary"]["detail"] == "429 from assistant (assistant)"
    # administrators still see rule ids / error codes that name no runtime
    assert by["4"]["input_summary"]["rules"] == ["D3", "D4"] and by["4"]["error_code"] == "OUTPUT_DISCLOSURE"
    # unrelated laboratory text is not blanked: only the vendor token is replaced; a bare GPT (liver enzyme) and a longer number stay
    assert by["5"]["input_summary"]["note"] == "assistant B stain lot 7; GPT reference range 7-56 U/L; accession 2026121400"
    assert by["6"]["input_summary"]["list_of_models"] == [["assistant", "assistant 2"]]
    # never scrubbed: login_name / user_id / timestamps / client ip
    assert by["1"]["login_name"] == "syn_user_1214" and by["1"]["user_id"] == "u1" and by["1"]["timestamp"].startswith("2026-12-14T09:01")
    assert by["6"]["login_name"] == "syn_admin_1214" and by["1"]["client_ip"] == "198.51.100.7"
    assert set(by["1"]) == {"id", "timestamp", "user_id", "login_name", "user_roles", "action_type", "tier", "tool_name", "input_summary",
                            "confirmation_action_id", "outcome", "error_code", "duration_ms", "client_ip"}


def test_self_view_drops_the_keys_and_names_nothing(db):
    resp = _route(db, USER)
    text = json.dumps(resp)
    assert resp["scope"] == "SELF" and {e["user_id"] for e in resp["audit_logs"]} == {"u1"} and len(resp["audit_logs"]) == 5
    assert _needles(text) == [], _needles(text)
    for e in resp["audit_logs"]:
        assert "llm_provider" not in json.dumps(e["input_summary"]) and "llm_model" not in json.dumps(e["input_summary"])
        assert e["tool_name"] in ("chat", "analytics", "safety", "export", "assistant")
        if e["action_type"].startswith("DISCLOSURE_"):
            assert e["input_summary"] == {} and e["error_code"] is None                                      # unchanged SELF behaviour (review M2)


def test_stored_rows_unchanged_and_nothing_written_back(db, monkeypatch):
    before = _stored(db.mk)
    raw_before = {r.id: copy.deepcopy(r.input_summary) for r in db.execute(select(AuditLog)).scalars().all()}
    # the read path must not emit anything into the oe_audit chain either
    from app.audit import oe_audit
    calls = []
    for name in ("emit", "record", "event"):
        monkeypatch.setattr(oe_audit.OeAuditWriter, name, lambda *a, **k: calls.append(a) or True, raising=False)
    for ctx in (ADMIN, USER, ADMIN):
        resp = _route(db, ctx)
        assert _needles(json.dumps(resp)) == []
    assert calls == []
    # the ORM objects in the session were not touched (no pending change, same values), and the returned dicts are copies
    assert not db.dirty and not db.new and not db.deleted
    rows = {r.id: r for r in db.execute(select(AuditLog)).scalars().all()}
    assert {k: v.input_summary for k, v in rows.items()} == raw_before
    out = query_audit_logs(db, ADMIN, settings=S)
    for e in out:
        assert e["input_summary"] is not rows[e["id"]].input_summary
    db.commit()                                                     # even a commit afterwards writes nothing
    assert _stored(db.mk) == before
    stored = {k[-1]: v for k, v in _stored(db.mk).items()}
    assert stored["2"][0]["llm_model"] == MODEL                                                          # the real value is still stored
    assert stored["3"][1:3] == ("azure_openai.chat", "AZURE_OPENAI_429")


def test_query_without_explicit_settings_uses_the_static_lexicon(db, monkeypatch):
    """callers that do not pass settings (older call sites / tests) are still sanitized: get_settings(), and the static lexicon if that fails"""
    def boom():
        raise RuntimeError("no settings in this process")
    monkeypatch.setattr(audit_service, "get_settings", boom)
    out = query_audit_logs(db, ADMIN)
    assert _needles(json.dumps(out)) == []


def test_configured_model_id_without_a_vendor_word_is_scrubbed():
    s = SimpleNamespace(llm_model="contoso-chat-7", guard_llm_judge_model="", llm_base_url="", local_llm_model="", local_llm_base_url="http://10.9.8.7:18080/v1")
    assert scrub_audit_text("model contoso-chat-7 via 10.9.8.7:18080 and port 18080", s) == "model assistant via assistant and port assistant"
    assert scrub_audit_text("model contoso-chat-7", None) == "model contoso-chat-7"                 # without settings only the static lexicon applies


@pytest.mark.parametrize("text,want", [
    ("gpt-4o", "assistant"), ("GPT-6-Luna answered.", "assistant answered."), ("GPT 45 U/L", "GPT 45 U/L"), ("ALT (GPT) high", "ALT (GPT) high"),
    ("Sent to 100.80.13.64:11712.", "Sent to assistant."), ("tailnet 100.101.5.9", "tailnet assistant"), ("LAN 192.168.1.5", "LAN 192.168.1.5"),
    ("port 11711", "port assistant"), ("accession 1171200", "accession 1171200"), ("部署在azure上", "部署在assistant上"),
    ("local_openai", "assistant"), ("azure_openai", "assistant"), ("MedGemma", "assistant"), ("mlx_lm", "assistant"), ("", ""),
])
def test_scrub_audit_text_cases(text, want):
    assert scrub_audit_text(text, S) == want


def test_scrub_value_never_mutates_its_input_and_handles_keys():
    src = {"azure_openai": {"x": ["gemma-3", 1, None, True]}, "n": 11712, "t": ("omlx",)}
    keep = copy.deepcopy(src)
    out = scrub_audit_value(src, S)
    assert src == keep
    assert out == {"assistant": {"x": ["assistant", 1, None, True]}, "n": 11712, "t": ["assistant"]}


def test_sanitize_entry_is_a_copy():
    e = {"input_summary": {"llm_provider": "local_openai"}, "tool_name": "omlx", "error_code": None, "login_name": "azure_user"}
    keep = copy.deepcopy(e)
    out = sanitize_audit_entry(e, admin=True, settings=S)
    assert e == keep
    assert out["input_summary"] == {"llm_provider": AUDIT_NEUTRAL} and out["tool_name"] == AUDIT_NEUTRAL and out["error_code"] is None
    assert out["login_name"] == "azure_user"                                                              # login names are never scrubbed
