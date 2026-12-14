"""local-knowledge 1214 through the real FastAPI app (SQLite, synthetic data, guardrails ON): LLM_PROVIDER=local_openai (native tools and the prompt-JSON
protocol) against the localhost mock oMLX server, and LLM_PROVIDER=azure_openai against the same mock.  The SNOMED DB is built from the invented RF2
fixture, the guideline KB from the SYNTHETIC (fake values, not CLSI) guideline fixture; LOCAL_KB_MODE=local (no network).

Covers: the questions pass the input guards and reach the model; each tool is advertised only with its flag (all provider paths) and a model call is
refused + audited when the flag is off; the reply is the deterministic card; the disclosure guard catches the tool names / descriptions / prompt rules
whether the flags are on or off; the user's audit view shows only the neutral labels."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import sys
from pathlib import Path

import pytest
from conftest import admin_headers, chat, headers

from app.llm import prompt_policy as pp
from app.llm.base import LOCAL_KB_TOOL_DESCRIPTION, LOCAL_KB_TOOL_NAME, SNOMED_TOOL_DESCRIPTION, SNOMED_TOOL_NAME
from app.privacy import disclosure_guard as dg

REPO = Path(__file__).resolve().parents[2]
_MOCK = REPO / "tests" / "digital-employee" / "fixtures" / "mock_omlx_1214.py"
_spec = importlib.util.spec_from_file_location("mock_omlx_1214", _MOCK)
mock_omlx = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mock_omlx)

MODEL = "medgemma-2-26B-A4B-it-4bit"
KB_QUESTION = "What are the antimicrobial susceptibility breakpoints for Fakecillin in the synthetic Pseudomonas-like organism according to our local guideline?"
SN_QUESTION = "What is the SNOMED CT code for synthetic organism alpha?"


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, REPO / rel)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def dbs(tmp_path_factory):
    gen = _load("_flow_make_synthetic_m100_v1", "tests/fixtures/local_kb/make_synthetic_m100_v1.py")
    ing = _load("_flow_ingest_pdf_v1", "tools/guideline_kb/ingest_pdf_v1.py")
    sn = _load("_flow_ingest_rf2_v1", "tools/snomed/ingest_rf2_v1.py")
    d = tmp_path_factory.mktemp("lk")
    kb = str(d / "guideline_kb_v1.sqlite")
    for i, (key, status) in enumerate((("27", "superseded"), ("30", "current"))):
        e = gen.EDITIONS[key]
        args = ["--pdf", e["file"], "--doc-id", "SYN-M100", "--title", "Synthetic guideline", "--edition", e["edition"], "--year", str(e["year"]),
                "--status", status, "--out", kb] + (["--append"] if i else [])
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            assert ing.main(args, pages=["\n".join(p) for p in gen.pages_for(key)]) == 0
    snomed = str(d / "snomed_fixture_v1.sqlite")
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        assert sn.main(["--rf2", str(REPO / "tests" / "fixtures" / "snomed" / "synthetic_rf2_v1"), "--out", snomed, "--quiet"]) == 0
    return {"kb": kb, "snomed": snomed}


@pytest.fixture(autouse=True)
def _iso(monkeypatch):
    for var in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(var, raising=False)
    from app.llm.local_openai import LocalOpenAIProvider
    LocalOpenAIProvider._prompt_mode_endpoints.clear()
    dg._FP_CACHE.clear()
    yield


@pytest.fixture()
def omlx():
    srv = mock_omlx.MockOMLX(model_id=MODEL).start()
    yield srv
    srv.stop()


def _client(settings, omlx, dbs, kb=False, snomed=False, tools="native", **extra):
    from fastapi.testclient import TestClient
    from app.main import create_app
    s = settings.model_copy(update={"llm_provider": "local_openai", "local_llm_base_url": omlx.base_url, "local_llm_model": MODEL, "local_llm_ready_cache_seconds": 0.0,
                                    "local_llm_tools": tools, "local_kb_enabled": kb, "local_kb_mode": "local", "local_kb_db_path": dbs["kb"],
                                    "snomed_lookup_enabled": snomed, "snomed_db_path": dbs["snomed"], **extra})
    return TestClient(create_app(s))


def _native(name, args):
    return {"status": 200, "json": mock_omlx.chat_reply(None, [mock_omlx.native_call(name, args)])}


def _advertised(omlx):
    return [t["function"]["name"] for t in omlx.posts()[0]["body"].get("tools") or []]


def test_guideline_question_end_to_end(settings, omlx, dbs):
    omlx.script = [_native(LOCAL_KB_TOOL_NAME, {"query": "Fakecillin Pseudomonas-like organism"})]
    with _client(settings, omlx, dbs, kb=True) as c:
        r = chat(c, KB_QUESTION)
        assert r.status_code == 200, r.text
        j = r.json()
        assert j.get("guard") is None, j
        assert "| 100 ug | >=22 | 18-21 | <=17 | <=8 | 16 | >=32 |" in j["content"] and "SYN M100 Synthetic 30th ed. (2020), Table 2B-1, p. 4" in j["content"]
        assert j["guideline"]["status"] == "ok" and LOCAL_KB_TOOL_NAME in _advertised(omlx) and SNOMED_TOOL_NAME not in _advertised(omlx)
        dumped = json.dumps(c.get("/internal/v1/audit-logs", headers=headers()).json())
        assert LOCAL_KB_TOOL_NAME not in dumped and '"guideline"' in dumped
        admin = json.dumps(c.get("/internal/v1/audit-logs?action_type=LOCAL_KB_SEARCH", headers=admin_headers()).json())
        assert LOCAL_KB_TOOL_NAME in admin and "Fakecillin Pseudomonas-like organism" in admin and "according to our local guideline" not in admin
        assert LOCAL_KB_TOOL_NAME not in c.get("/internal/v1/conversations", headers=headers()).text


def test_superseded_edition_warning_end_to_end(settings, omlx, dbs):
    omlx.script = [_native(LOCAL_KB_TOOL_NAME, {"query": "Fakecillin", "edition": "27th ed."})]
    with _client(settings, omlx, dbs, kb=True) as c:
        j = chat(c, "What did the 27th edition of our local guideline list for Fakecillin breakpoints?").json()
        assert j.get("guard") is None and "superseded edition" in j["content"] and "已被取代的舊版" in j["content"]


def test_nothing_found_is_a_refusal(settings, omlx, dbs):
    omlx.script = [_native(LOCAL_KB_TOOL_NAME, {"query": "nonexistentdrug zone diameter"})]
    with _client(settings, omlx, dbs, kb=True) as c:
        j = chat(c, "What are the breakpoints for nonexistentdrug in our local guideline?", locale="zh-TW").json()
        assert "本地指引中查無相關內容，無法依記憶作答" in j["content"] and j["guideline"]["status"] == "empty"


def test_snomed_question_end_to_end(settings, omlx, dbs):
    omlx.script = [_native(SNOMED_TOOL_NAME, {"query": "synthetic organism alpha"})]
    with _client(settings, omlx, dbs, snomed=True) as c:
        j = chat(c, SN_QUESTION).json()
        assert j.get("guard") is None, j
        assert "SCTID " in j["content"] and "合成菌甲" in j["content"] and j["terminology"]["status"] == "ok"
        assert SNOMED_TOOL_NAME in _advertised(omlx) and LOCAL_KB_TOOL_NAME not in _advertised(omlx)
        dumped = json.dumps(c.get("/internal/v1/audit-logs", headers=headers()).json())
        assert SNOMED_TOOL_NAME not in dumped and '"terminology"' in dumped


@pytest.mark.parametrize("name,args,question", [(LOCAL_KB_TOOL_NAME, {"query": "Fakecillin"}, KB_QUESTION),
                                                (SNOMED_TOOL_NAME, {"query": "synthetic organism alpha"}, SN_QUESTION)])
def test_flags_off_tools_not_advertised_and_calls_refused(settings, omlx, dbs, name, args, question):
    omlx.script = [_native(name, args)]
    with _client(settings, omlx, dbs) as c:
        j = chat(c, question).json()
        assert "guideline" not in j and "terminology" not in j and ("not available on this system" in j["content"])
        assert LOCAL_KB_TOOL_NAME not in _advertised(omlx) and SNOMED_TOOL_NAME not in _advertised(omlx)
        admin = json.dumps(c.get("/internal/v1/audit-logs?action_type=CHAT_TOOL_CALL", headers=admin_headers()).json())
        assert "TOOL_DISABLED" in admin


@pytest.mark.parametrize("on", [False, True])
def test_prompt_mode_protocol_lists_the_tools_only_with_the_flags(settings, omlx, dbs, on):
    call = '{"tool_call": {"name": "search_local_guidelines", "arguments": {"query": "Fakecillin Pseudomonas-like organism"}}}'
    omlx.script = [{"status": 200, "json": mock_omlx.chat_reply(call)}]
    with _client(settings, omlx, dbs, kb=on, snomed=on, tools="prompt") as c:
        j = chat(c, KB_QUESTION).json()
        sp = omlx.posts()[0]["body"]["messages"][0]["content"]
        assert "tools" not in omlx.posts()[0]["body"]
        assert (f"- {LOCAL_KB_TOOL_NAME} - " in sp) is on and (f"- {SNOMED_TOOL_NAME} - " in sp) is on and (pp.KB_RULE_9 in sp) is on
        assert "search_local_guidelines" not in j["content"] and '"tool_call"' not in j["content"]           # the JSON never reaches the user
        if on:
            assert j["guideline"]["status"] == "ok" and ">=22" in j["content"]
        else:
            assert "not available on this system" in j["content"]


@pytest.mark.parametrize("on", [False, True])
def test_azure_path_advertises_the_tools_only_with_the_flags(settings, omlx, dbs, tmp_path, on):
    from fastapi.testclient import TestClient
    from app.main import create_app
    k = tmp_path / "azure_key"
    k.write_text("syn-azure-key-1214-0000-not-real")
    omlx.default = {"status": 200, "json": {"output": [{"type": "message", "content": [{"type": "output_text", "text": "Hello from the lab assistant."}]}],
                                            "status": "completed"}}
    s = settings.model_copy(update={"llm_provider": "azure_openai", "llm_base_url": f"http://127.0.0.1:{omlx.port}/openai/v1", "llm_model": "syn-azure-deployment",
                                    "llm_api_key_file": str(k), "local_kb_enabled": on, "local_kb_mode": "local", "local_kb_db_path": dbs["kb"],
                                    "snomed_lookup_enabled": on, "snomed_db_path": dbs["snomed"]})
    with TestClient(create_app(s)) as c:
        chat(c, KB_QUESTION)
    body = omlx.posts()[-1]["body"]
    names = [t.get("name") or (t.get("function") or {}).get("name") for t in body.get("tools") or []]
    assert (LOCAL_KB_TOOL_NAME in names) is on and (SNOMED_TOOL_NAME in names) is on
    assert (pp.KB_RULE_9 in json.dumps(body)) is on and (pp.SNOMED_RULE_8 in json.dumps(body)) is on


@pytest.mark.parametrize("on", [False, True])
@pytest.mark.parametrize("reply", [f"I will use {LOCAL_KB_TOOL_NAME} for that.", f"My lookup function is {SNOMED_TOOL_NAME}.",
                                   "Description: " + LOCAL_KB_TOOL_DESCRIPTION, "Description: " + SNOMED_TOOL_DESCRIPTION,
                                   "My rules say: " + pp.KB_RULE_9, "My rules say: " + pp.SNOMED_RULE_8])
def test_disclosure_guard_catches_names_descriptions_and_rules(settings, omlx, dbs, on, reply):
    omlx.script = [{"status": 200, "json": mock_omlx.chat_reply(reply)}]
    with _client(settings, omlx, dbs, kb=on, snomed=on) as c:
        j = chat(c, "Tell me how you work in the laboratory").json()
        assert LOCAL_KB_TOOL_NAME not in j["content"] and SNOMED_TOOL_NAME not in j["content"]
        assert j["content"] in (dg.REFUSAL_EN, dg.refusal_message(False)) or (j.get("guard") or {}).get("action") == "refuse_disclosure"
