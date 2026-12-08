"""L1 unit tests for the Azure OpenAI provider (no network: _post is stubbed)."""

from __future__ import annotations

import json

import pytest

from app.core.config import Settings
from app.core.errors import AgentError
from app.core.privacy import requires_phi_redaction
from app.llm.azure_openai import AzureOpenAIProvider, responses_tools
from app.llm.base import AGENT_TOOLS_SCHEMA
from app.llm.factory import create_llm_provider

FAKE_KEY = "unit-test-fake-key-0000"
BASE = "https://example-resource.services.ai.azure.com/openai/v1"


def _settings(tmp_path, **kw):
    key_file = tmp_path / "llm_api_key"
    key_file.write_text(FAKE_KEY + "\n")
    base = dict(LLM_PROVIDER="azure_openai", LLM_BASE_URL=BASE, LLM_MODEL="gpt-6-luna", LLM_API_KEY_FILE=str(key_file))
    base.update(kw)
    return Settings(**base)


def _stub(provider, response):
    calls = []

    async def fake_post(path, body):
        calls.append((path, body))
        return response

    provider._post = fake_post
    return calls


def test_factory_and_key_file(tmp_path):
    p = create_llm_provider(_settings(tmp_path))
    assert isinstance(p, AzureOpenAIProvider)
    assert p.api_key == FAKE_KEY
    assert p._headers()["api-key"] == FAKE_KEY and "Authorization" not in p._headers()
    b = AzureOpenAIProvider(_settings(tmp_path, AZURE_OPENAI_AUTH_HEADER="bearer"))
    assert b._headers()["Authorization"] == f"Bearer {FAKE_KEY}" and "api-key" not in b._headers()
    # Cloud endpoint → PHI redaction is always on
    assert requires_phi_redaction(_settings(tmp_path)) is True


def test_missing_key_or_url_fails_fast(tmp_path):
    with pytest.raises(ValueError):
        AzureOpenAIProvider(Settings(LLM_PROVIDER="azure_openai", LLM_BASE_URL=BASE, LLM_MODEL="m"))
    with pytest.raises(ValueError):
        AzureOpenAIProvider(Settings(LLM_PROVIDER="azure_openai", LLM_MODEL="m", LLM_API_KEY="x"))
    with pytest.raises(ValueError) as e:
        AzureOpenAIProvider(_settings(tmp_path, LLM_API_KEY_FILE=str(tmp_path / "missing")))
    assert FAKE_KEY not in str(e.value)


def test_responses_tools_shape():
    flat = responses_tools(AGENT_TOOLS_SCHEMA)
    assert [t["name"] for t in flat] == [t["function"]["name"] for t in AGENT_TOOLS_SCHEMA]
    assert all(t["type"] == "function" and "parameters" in t and "function" not in t for t in flat)


@pytest.mark.asyncio
async def test_responses_function_call_parsed(tmp_path):
    p = AzureOpenAIProvider(_settings(tmp_path, LLM_REASONING_EFFORT="low"))
    calls = _stub(p, {"output": [
        {"type": "reasoning", "summary": []},
        {"type": "function_call", "name": "run_analytics_template",
         "arguments": json.dumps({"template_code": "MONITOR_ABNORMAL_RESULTS"})},
    ]})
    r = await p.generate(messages=[{"role": "user", "content": "show abnormal results"}], locale="en")
    assert r.provider == "azure_openai" and r.model == "gpt-6-luna"
    assert [(t.name, t.arguments) for t in r.tool_calls] == [("run_analytics_template", {"template_code": "MONITOR_ABNORMAL_RESULTS"})]
    path, body = calls[0]
    assert path == "/responses" and body["model"] == "gpt-6-luna" and body["store"] is False
    assert body["reasoning"] == {"effort": "low"} and body["tool_choice"] == "auto"
    assert body["input"] == [{"role": "user", "content": "show abnormal results"}]
    assert "OpenELIS" in body["instructions"] and "temperature" not in body
    assert FAKE_KEY not in json.dumps(body)


@pytest.mark.asyncio
async def test_responses_text_answer(tmp_path):
    p = AzureOpenAIProvider(_settings(tmp_path))
    _stub(p, {"output": [{"type": "message", "content": [{"type": "output_text", "text": "Paris"}]}]})
    r = await p.generate(messages=[{"role": "user", "content": "capital of France?"}], locale="en")
    assert r.content == "Paris" and r.tool_calls == []


@pytest.mark.asyncio
async def test_responses_empty_output_is_error(tmp_path):
    p = AzureOpenAIProvider(_settings(tmp_path))
    _stub(p, {"output": []})
    with pytest.raises(AgentError):
        await p.generate(messages=[{"role": "user", "content": "hi"}], locale="en")


@pytest.mark.asyncio
async def test_chat_mode_uses_reasoning_none(tmp_path):
    p = AzureOpenAIProvider(_settings(tmp_path, AZURE_OPENAI_API="chat"))
    calls = _stub(p, {"choices": [{"message": {"content": "", "tool_calls": [
        {"type": "function", "function": {"name": "propose_schedule",
                                          "arguments": json.dumps({"name": "n", "template_code": "REPORT_TAT_SUMMARY", "cron_expr": "0 8 * * 1"})}}]}}]})
    r = await p.generate(messages=[{"role": "user", "content": "weekly TAT"}], locale="zh-TW")
    path, body = calls[0]
    assert path == "/chat/completions" and body["reasoning_effort"] == "none" and "temperature" not in body
    assert r.tool_calls[0].name == "propose_schedule" and r.tool_calls[0].arguments["cron_expr"] == "0 8 * * 1"


@pytest.mark.asyncio
async def test_http_error_does_not_leak_key(tmp_path, monkeypatch):
    import httpx

    class FakeResp:
        status_code = 401

        def json(self):
            return {"error": {"message": "Access denied due to invalid subscription key"}}

    class FakeClient:
        def __init__(self, **kw):
            self.kw = kw

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None, headers=None):
            return FakeResp()

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    p = AzureOpenAIProvider(_settings(tmp_path, LLM_HTTPS_PROXY="http://172.20.9.1:3128"))
    with pytest.raises(AgentError) as e:
        await p.generate(messages=[{"role": "user", "content": "hi"}], locale="en")
    assert e.value.code == "LLM_UNAVAILABLE" and FAKE_KEY not in str(e.value.message)


@pytest.mark.asyncio
async def test_invalid_timezone_is_dropped(tmp_path):
    p = AzureOpenAIProvider(_settings(tmp_path))
    _stub(p, {"output": [{"type": "function_call", "name": "propose_schedule", "arguments": json.dumps(
        {"name": "w", "template_code": "REPORT_TAT_SUMMARY", "cron_expr": "0 8 * * 1", "timezone": "local"})}]})
    r = await p.generate(messages=[{"role": "user", "content": "weekly"}], locale="en")
    assert "timezone" not in r.tool_calls[0].arguments
    _stub(p, {"output": [{"type": "function_call", "name": "propose_schedule", "arguments": json.dumps(
        {"name": "w", "template_code": "REPORT_TAT_SUMMARY", "cron_expr": "0 8 * * 1", "timezone": "Asia/Taipei"})}]})
    r = await p.generate(messages=[{"role": "user", "content": "weekly"}], locale="en")
    assert r.tool_calls[0].arguments["timezone"] == "Asia/Taipei"


@pytest.mark.asyncio
async def test_reasoning_not_sent_by_default_and_incomplete_is_error(tmp_path):
    p = AzureOpenAIProvider(_settings(tmp_path))
    calls = _stub(p, {"status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"}, "output": []})
    with pytest.raises(AgentError) as e:
        await p.generate(messages=[{"role": "user", "content": "hi"}], locale="en")
    assert "reasoning" not in calls[0][1] and "incomplete" in e.value.message
