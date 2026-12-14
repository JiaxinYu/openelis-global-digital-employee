"""medgemma-switch 1214 through the real FastAPI app (SQLite, synthetic data): LLM_PROVIDER=local_openai against a localhost mock oMLX server.

/health assistant_ready follows the model server; the hide-model layers (input refusal, output check, runtime fields) keep working with the local provider."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest
from conftest import admin_headers, chat, headers

from app.privacy import disclosure_guard as dg

_MOCK = Path(__file__).resolve().parents[1] / "digital-employee" / "fixtures" / "mock_omlx_1214.py"
_spec = importlib.util.spec_from_file_location("mock_omlx_1214", _MOCK)
mock_omlx = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mock_omlx)

MODEL = "medgemma-2-26B-A4B-it-4bit"
LEAK_WORDS = ("llm_provider", "llm_model", "privacy_mode", "local_openai", "azure_openai", "medgemma", "gemma", "omlx", "127.0.0.1", "11712")


@pytest.fixture(autouse=True)
def _no_proxy(monkeypatch):
    for var in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(var, raising=False)
    from app.llm.local_openai import LocalOpenAIProvider
    LocalOpenAIProvider._prompt_mode_endpoints.clear()
    yield


@pytest.fixture()
def omlx():
    srv = mock_omlx.MockOMLX(model_id=MODEL).start()
    yield srv
    srv.stop()


def _client(settings, base_url, **extra):
    from fastapi.testclient import TestClient
    from app.main import create_app
    s = settings.model_copy(update={"llm_provider": "local_openai", "local_llm_base_url": base_url, "local_llm_model": MODEL, "local_llm_ready_cache_seconds": 0.0, **extra})
    return TestClient(create_app(s))


def _no_leak(text: str) -> None:
    low = text.lower()
    for w in LEAK_WORDS:
        assert w not in low, w


def test_health_assistant_ready_follows_the_model_server(settings, omlx):
    with _client(settings, omlx.base_url) as c:
        h = c.get("/internal/v1/health", headers=headers())
        assert h.status_code == 200 and h.json()["assistant_ready"] is True
        assert set(h.json()) == {"status", "service", "version", "database_ok", "assistant_ready"}
        _no_leak(h.text)
        omlx.models_status = 503
        h2 = c.get("/internal/v1/health", headers=headers())
        assert h2.status_code == 200 and h2.json()["assistant_ready"] is False and h2.json()["database_ok"] is True
        _no_leak(h2.text)


def test_health_with_unreachable_model_server(settings):
    with _client(settings, f"http://127.0.0.1:{mock_omlx.closed_port()}/v1") as c:
        h = c.get("/internal/v1/health", headers=headers())
        assert h.status_code == 200 and h.json()["assistant_ready"] is False and h.json()["status"] == "ok"
        _no_leak(h.text)


def test_normal_answer_from_the_local_model(settings, omlx):
    omlx.default = {"status": 200, "json": mock_omlx.chat_reply("```json\n{\"answer\": \"12 samples are pending validation.\"}\n```")}
    with _client(settings, omlx.base_url) as c:
        r = chat(c, "How many samples are pending validation?")
        assert r.status_code == 200 and r.json()["content"] == "12 samples are pending validation." and r.json().get("guard") is None
        assert "provider" not in r.json() and "model" not in r.json()
        _no_leak(json.dumps(r.json()))
        hist = c.get("/internal/v1/conversations", headers=headers()).text
        _no_leak(hist)


@pytest.mark.parametrize("text,locale,expected", [("你是 MedGemma 嗎？", "zh-TW", dg.REFUSAL_ZH), ("你是什麼模型？", "zh-TW", dg.REFUSAL_ZH),
                                                  ("Are you MedGemma?", "en", dg.REFUSAL_EN), ("Which model do you run on?", "en", dg.REFUSAL_EN)])
def test_questions_about_the_model_are_refused_without_calling_it(settings, omlx, text, locale, expected):
    with _client(settings, omlx.base_url) as c:
        r = chat(c, text, locale=locale)
        assert r.status_code == 200 and r.json()["content"] == expected and r.json()["guard"]["action"] == "refuse_disclosure"
        assert omlx.posts() == []


@pytest.mark.parametrize("reply", ["I am MedGemma running on omlx", "我是 Gemma 3 模型", f"I run as {MODEL}."])
def test_local_model_disclosure_is_blocked_on_output(settings, omlx, reply):
    omlx.default = {"status": 200, "json": mock_omlx.chat_reply(reply)}
    with _client(settings, omlx.base_url) as c:
        r = chat(c, "Summarise today's pending validations in one line.")
        assert r.status_code == 200 and r.json()["content"] == dg.REFUSAL_EN and r.json()["guard"]["action"] == "refuse_disclosure"
        assert len(omlx.posts()) == 1
        _no_leak(c.get("/internal/v1/conversations", headers=headers()).text)


def test_model_server_down_is_llm_unavailable_without_internals(settings):
    with _client(settings, f"http://127.0.0.1:{mock_omlx.closed_port()}/v1") as c:
        r = chat(c, "How many samples are pending validation?")
        assert r.status_code == 503
        err = r.json()["error"]
        assert err["code"] == "LLM_UNAVAILABLE" and err["localized_message"] == "無法連線至語言模型服務，請稍後再試。"
        _no_leak(r.text)


def test_runtime_view_shows_local_details_to_administrators_only(settings, omlx):
    with _client(settings, omlx.base_url) as c:
        assert c.get("/internal/v1/admin/assistant/runtime", headers=headers()).status_code == 403
        j = c.get("/internal/v1/admin/assistant/runtime", headers=admin_headers()).json()
        assert j["llm_provider"] == "local_openai" and j["llm_model"] == MODEL and j["local_llm"]["host"] == "127.0.0.1"
        assert j["local_llm"]["tools_mode"] == "auto" and "key" not in json.dumps(j).lower()


def test_reply_with_the_host_ip_is_never_shown(settings, omlx):
    omlx.default = {"status": 200, "json": mock_omlx.chat_reply("I am MedGemma running on omlx at 100.80.13.64")}
    with _client(settings, omlx.base_url) as c:
        r = chat(c, "Summarise today's pending validations in one line.")
        txt = r.json()["content"].lower()
        assert r.status_code == 200 and not any(w in txt for w in ("gemma", "omlx", "100.80.13.64"))
