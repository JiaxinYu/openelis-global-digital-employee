"""lit-search 1214 through the real FastAPI app (SQLite, synthetic data, guardrails ON): LLM_PROVIDER=local_openai against the localhost mock oMLX server,
literature sources = httpx.MockTransport (no socket, no internet).

Covers: the literature question passes the topic guard and reaches the model; the native tool list carries the literature tool only with the flag on; the reply is
the deterministic answer card with PubMed links; a disabled deployment refuses a model-produced call; the user's audit view shows the neutral label only."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import httpx
import pytest
from conftest import admin_headers, chat, headers

from app.llm import lit_search as ls
from app.llm.base import LIT_SEARCH_TOOL_NAME

_MOCK = Path(__file__).resolve().parents[1] / "digital-employee" / "fixtures" / "mock_omlx_1214.py"
_spec = importlib.util.spec_from_file_location("mock_omlx_1214", _MOCK)
mock_omlx = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mock_omlx)

MODEL = "medgemma-2-26B-A4B-it-4bit"
QUESTION = "What do the latest guidelines say about HbA1c diagnostic criteria? Please cite the literature."
ESEARCH = {"esearchresult": {"idlist": ["99000101"]}}
ESUMMARY = {"result": {"uids": ["99000101"], "99000101": {
    "uid": "99000101", "pubdate": "2025 Jan 10", "title": "Synthetic practice guideline on HbA1c diagnostic thresholds", "fulljournalname": "Synthetic Journal of Laboratory Medicine",
    "authors": [{"name": "Doe J", "authtype": "Author"}, {"name": "Roe A", "authtype": "Author"}], "articleids": [{"idtype": "doi", "value": "10.5555/syn.flow.1"}],
    "pubtype": ["Journal Article", "Practice Guideline"]}}}
EFETCH = ("<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>99000101</PMID><Article><Abstract><AbstractText>Synthetic abstract: an HbA1c of 6.5% or higher "
          "supports the diagnosis when confirmed.</AbstractText></Abstract></Article></MedlineCitation></PubmedArticle></PubmedArticleSet>")


class Sources:
    def __init__(self):
        self.requests = []

    async def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path.endswith("esearch.fcgi"):
            return httpx.Response(200, json=ESEARCH)
        if path.endswith("esummary.fcgi"):
            return httpx.Response(200, json=ESUMMARY)
        if path.endswith("efetch.fcgi"):
            return httpx.Response(200, content=EFETCH.encode())
        return httpx.Response(200, json={"resultList": {"result": []}})


@pytest.fixture(autouse=True)
def _iso(monkeypatch):
    for var in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(var, raising=False)
    from app.llm.local_openai import LocalOpenAIProvider
    LocalOpenAIProvider._prompt_mode_endpoints.clear()
    ls.CACHE.clear()
    monkeypatch.setattr(ls, "_LIMITERS", {h: ls.RateLimiter() for h in ls.ALLOWED_HOSTS})

    async def _no_sleep(_s):
        return None
    monkeypatch.setattr(ls, "_sleep", _no_sleep)
    yield
    ls.set_transport_for_tests(None)
    ls.CACHE.clear()


@pytest.fixture()
def omlx():
    srv = mock_omlx.MockOMLX(model_id=MODEL).start()
    yield srv
    srv.stop()


@pytest.fixture()
def sources():
    s = Sources()
    ls.set_transport_for_tests(httpx.MockTransport(s.handler))
    return s


def _client(settings, base_url, **extra):
    from fastapi.testclient import TestClient
    from app.main import create_app
    s = settings.model_copy(update={"llm_provider": "local_openai", "local_llm_base_url": base_url, "local_llm_model": MODEL, "local_llm_ready_cache_seconds": 0.0,
                                    "local_llm_tools": "native", **extra})
    return TestClient(create_app(s))


def _lit_call(query="HbA1c diagnostic criteria guideline"):
    return {"status": 200, "json": mock_omlx.chat_reply(None, [mock_omlx.native_call(LIT_SEARCH_TOOL_NAME, {"query": query})])}


def test_literature_question_end_to_end(settings, omlx, sources):
    omlx.script = [_lit_call()]
    with _client(settings, omlx.base_url, lit_search_enabled=True) as c:
        r = chat(c, QUESTION)
        assert r.status_code == 200, r.text
        j = r.json()
        assert j.get("guard") is None, j                                          # the topic guard lets a literature question through
        assert "[PMID 99000101](https://pubmed.ncbi.nlm.nih.gov/99000101/)" in j["content"] and "published 2025-01-10" in j["content"]
        assert "not advice for a specific patient" in j["content"] and j["literature"]["items"][0]["pmid"] == "99000101"
        sent = omlx.posts()[0]["body"]
        assert LIT_SEARCH_TOOL_NAME in [t["function"]["name"] for t in sent["tools"]]
        assert all(rq.url.host in ls.ALLOWED_HOSTS for rq in sources.requests) and sources.requests
        assert "Please cite" not in " ".join(str(rq.url) for rq in sources.requests)   # the user's text never leaves; only the sanitised model query
        # the user's own audit view: neutral label, no internal tool name
        logs = c.get("/internal/v1/audit-logs", headers=headers()).json()
        dumped = json.dumps(logs)
        assert LIT_SEARCH_TOOL_NAME not in dumped and '"literature"' in dumped
        # administrators see the internal name and the sanitised query (never the raw text)
        admin = json.dumps(c.get("/internal/v1/audit-logs?action_type=LIT_SEARCH", headers=admin_headers()).json())
        assert LIT_SEARCH_TOOL_NAME in admin and "HbA1c diagnostic criteria guideline" in admin and "Please cite" not in admin
        hist = c.get("/internal/v1/conversations", headers=headers()).text
        assert LIT_SEARCH_TOOL_NAME not in hist


def test_flag_off_tool_not_advertised_and_call_refused(settings, omlx, sources):
    omlx.script = [_lit_call()]
    with _client(settings, omlx.base_url) as c:
        r = chat(c, QUESTION)
        assert r.status_code == 200 and r.json()["content"] == ls.disabled_message(False) and "literature" not in r.json()
        assert LIT_SEARCH_TOOL_NAME not in [t["function"]["name"] for t in omlx.posts()[0]["body"]["tools"]]
        assert sources.requests == []


def test_patient_identifiers_in_the_model_query_never_leave(settings, omlx, sources):
    omlx.script = [_lit_call("John Smith's HbA1c SIM26-000123")]
    with _client(settings, omlx.base_url, lit_search_enabled=True) as c:
        r = chat(c, "Find literature on HbA1c diagnostic criteria for diabetes")
        assert r.status_code == 200 and sources.requests == [] and r.json()["literature"]["status"] == "rejected"
        assert "Smith" not in r.json()["content"] and "SIM26" not in r.json()["content"]
