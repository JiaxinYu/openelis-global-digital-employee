"""kb-retention 1214 through the real FastAPI app (SQLite, synthetic data, guardrails ON, LLM_PROVIDER=local_openai against the localhost mock oMLX server).

A stub guideline KB answers with SYNTHETIC rows ("SYNTHETIC TEST GUIDELINE - FAKE VALUES") that carry a unique marker in every quoted field.  Covers:
  * a full guideline turn writes no quoted text to agent_meta.audit_logs, guard_event or the oe_audit event stream (captured at the writer);
  * after the retention period the purge (the app's own purger, injected clock) leaves the lead + placeholder + citations; the conversation read endpoint
    renders it (200, no quoted text, no tool name / model name), and the next turn in the same conversation still works;
  * the purger thread runs with ENABLE_SCHEDULER=false and LOCAL_KB_ENABLED=false and stops with the app; LOCAL_KB_PURGE_ENABLED=false switches it off;
  * the purge audit row passes the SELF / administrator audit views (no model name, no content)."""
from __future__ import annotations

import importlib.util
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from conftest import admin_headers, chat, headers
from sqlalchemy import create_engine, text

from app.audit.oe_audit import OeAuditWriter
from app.llm import local_kb as lk
from app.llm.base import LOCAL_KB_TOOL_NAME
from app.maintenance import kb_retention as kr
from app.privacy import disclosure_guard as dg

REPO = Path(__file__).resolve().parents[2]
_MOCK = REPO / "tests" / "digital-employee" / "fixtures" / "mock_omlx_1214.py"
_spec = importlib.util.spec_from_file_location("mock_omlx_1214_ret", _MOCK)
mock_omlx = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mock_omlx)

MODEL = "medgemma-2-26B-A4B-it-4bit"
MARK = "ZQXRETFLOW1214"
QUESTION = "What are the antimicrobial susceptibility breakpoints for Fakecillin in the synthetic Pseudomonas-like organism according to our local guideline?"
QUOTED = (MARK, "MKAG1214F", "MZS1214F", "MMR1214F", "Synthetic comment", "prose passage")


def _results(settings, body):
    return {"status": "ok", "superseded": False, "retrieval": {"lexical": 2},
            "editions_used": [{"doc_id": "SYN-M100", "edition": "Synthetic 30th ed.", "year": 2020, "status": "current", "citation_name": "SYN M100"}],
            "results": [
                {"doc_id": "SYN-M100", "edition": "Synthetic 30th ed.", "year": 2020, "status": "current", "kind": "table_row", "table_id": "2B-1",
                 "organism_group": "Synthetic group", "agent": "Fakecillin MKAG1214F", "page_start": 4, "page_end": 4, "disk_content": "100 ug",
                 "zone": {"S": ">=22 MZS1214F", "I": "18-21", "R": "<=17"}, "mic": {"S": "<=8", "I": "16", "R": ">=32 MMR1214F"}, "citation_name": "SYN M100",
                 "comments": [{"ref": 11, "text": f"Synthetic comment {MARK} eleven, fake value for tests."}]},
                {"doc_id": "SYN-M100", "edition": "Synthetic 30th ed.", "year": 2020, "status": "current", "kind": "prose", "table_id": "2A", "page_start": 2,
                 "page_end": 3, "section": "Synthetic section", "citation_name": "SYN M100",
                 "text": f"SYNTHETIC TEST GUIDELINE - FAKE VALUES prose passage {MARK} about a fake organism."}]}


@pytest.fixture(autouse=True)
def _iso(monkeypatch):
    for var in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(var, raising=False)
    from app.llm.local_openai import LocalOpenAIProvider
    LocalOpenAIProvider._prompt_mode_endpoints.clear()
    dg._FP_CACHE.clear()
    monkeypatch.setattr(lk, "_local", _results)
    yield


@pytest.fixture()
def oe_events(monkeypatch):
    """Every event the app hands to the oe_audit writer (the DB computes the chain; here we only need what would be written)."""
    got = []
    monkeypatch.setattr(OeAuditWriter, "enabled", property(lambda self: True))
    monkeypatch.setattr(OeAuditWriter, "_send", lambda self, events: got.extend(events))
    return got


@pytest.fixture()
def omlx():
    srv = mock_omlx.MockOMLX(model_id=MODEL).start()
    yield srv
    srv.stop()


def _app(settings, omlx, **extra):
    from app.main import create_app
    s = settings.model_copy(update={"llm_provider": "local_openai", "local_llm_base_url": omlx.base_url, "local_llm_model": MODEL,
                                    "local_llm_ready_cache_seconds": 0.0, "local_llm_tools": "native", "local_kb_enabled": True, "local_kb_mode": "local",
                                    "local_kb_db_path": "unused", **extra})
    return create_app(s)


def _db(settings):
    return create_engine(settings.database_url, execution_options={"schema_translate_map": {"agent_meta": None}})


def _dump(eng, table):
    with eng.connect() as c:
        return "\n".join(json.dumps(dict(r), sort_keys=True, default=str, ensure_ascii=False) for r in c.execute(text(f"SELECT * FROM {table}")).mappings())


def test_turn_audit_clean_then_purge_read_and_continue(settings, omlx, oe_events):
    from fastapi.testclient import TestClient
    omlx.script = [{"status": 200, "json": mock_omlx.chat_reply(None, [mock_omlx.native_call(LOCAL_KB_TOOL_NAME, {"query": "Fakecillin Pseudomonas-like organism"})])}]
    app = _app(settings, omlx)
    eng = _db(settings)
    with TestClient(app) as c:
        j = chat(c, QUESTION).json()
        assert j.get("guard") is None and MARK in j["content"], j
        cit = j["guideline"]["items"][0]["citation"]
        # (5) nothing quoted in any audit store of the turn
        for table in ("audit_logs", "guard_event"):
            dump = _dump(eng, table)
            assert all(q not in dump for q in QUOTED), table
        assert all(q not in json.dumps(oe_events, ensure_ascii=False, default=str) for q in QUOTED)
        audit_before = _dump(eng, "audit_logs")
        # 8 days later: the app's own purger (injected clock)
        p = app.state.kb_purger
        p.clock = lambda: datetime.now(timezone.utc) + timedelta(days=8)
        res = p.run_once()
        assert res is not None and res.purged == 1 and res.audit_written
        audit_after = _dump(eng, "audit_logs")
        assert audit_after.startswith(audit_before) or set(audit_before.splitlines()) <= set(audit_after.splitlines())
        assert len(audit_after.splitlines()) == len(audit_before.splitlines()) + 1
        # read / export endpoint
        r = c.get("/internal/v1/conversations", headers=headers())
        assert r.status_code == 200
        body = r.text
        assert all(q not in body for q in QUOTED) and LOCAL_KB_TOOL_NAME not in body and MODEL not in body
        msgs = r.json()["conversations"][0]["messages"]
        purged = [m for m in msgs if m["id"] == j["message_id"]][0]
        assert kr.PLACEHOLDER_EN.format(days=7) in purged["content"] and kr.PLACEHOLDER_ZH.format(days=7) in purged["content"] and cit in purged["content"]
        assert purged["structured_payload"]["guideline"]["purged"] is True
        # the conversation continues: a citation of the purged card is still verified
        omlx.script = [{"status": 200, "json": mock_omlx.chat_reply(f"As listed before: {cit}.")}]
        j2 = chat(c, "Which local guideline table did you cite for the Fakecillin breakpoints?", conv=j["conversation_id"]).json()
        assert j2.get("guard") is None and cit in j2["content"], j2
        chats = [p["body"] for p in omlx.posts() if isinstance(p.get("body"), dict) and "messages" in p["body"]]
        sent = json.dumps(chats[-1]["messages"], ensure_ascii=False)
        assert MARK not in sent and kr.PLACEHOLDER_EN.format(days=7) not in sent
        # audit views of the purge row
        admin = c.get(f"/internal/v1/audit-logs?action_type={kr.ACTION_TYPE}", headers=admin_headers())
        assert admin.status_code == 200 and '"purged": 1' in json.dumps(admin.json()) and MODEL not in admin.text and MARK not in admin.text
        mine = c.get(f"/internal/v1/audit-logs?action_type={kr.ACTION_TYPE}", headers=headers())
        assert mine.status_code == 200 and kr.ACTION_TYPE not in mine.text
    eng.dispose()


@pytest.mark.parametrize("extra,running", [({"local_kb_enabled": False, "enable_scheduler": False}, True),
                                           ({"local_kb_enabled": True, "enable_scheduler": False}, True),
                                           ({"local_kb_purge_enabled": False}, False)])
def test_purger_lifecycle_is_independent_of_the_scheduler_and_the_tool_flag(settings, omlx, extra, running):
    from fastapi.testclient import TestClient
    app = _app(settings, omlx, **extra)
    with TestClient(app):
        assert app.state.kb_purger.running is running and app.state.scheduler._scheduler is None
    assert app.state.kb_purger.running is False
