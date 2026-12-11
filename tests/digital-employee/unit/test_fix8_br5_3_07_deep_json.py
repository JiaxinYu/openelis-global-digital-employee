"""T33-BR5-3-07: a deeply nested JSON body is a clean 422 (never a RecursionError -> 500); normal nested page_context / fields still work."""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from app.api.schemas import ChatRequest, ProposeScheduleRequest, contains_nul, json_depth_exceeds, strip_nul
from app.core.config import Settings
from app.main import create_app
from fixtures.auth_helpers import QA_BRIDGE_SECRET, build_signed_headers


def nest(n):
    return "[" * n + "]" * n


def nested_obj(n):
    d = "x"
    for _ in range(n):
        d = {"a": d}
    return d


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("de")
    s = Settings(BRIDGE_SHARED_SECRET=QA_BRIDGE_SECRET, BRIDGE_MAX_SKEW_SECONDS=30, DATABASE_URL=f"sqlite:///{tmp}/a.db",
                 CLINLIMS_RO_DATABASE_URL=f"sqlite:///{tmp}/b.db", LLM_PROVIDER="mock", LLM_MODEL="mock-v1", ENABLE_SCHEDULER=False)
    with TestClient(create_app(settings=s), raise_server_exceptions=False) as c:
        yield c


def test_depth_helpers_iterative():
    assert not json_depth_exceeds(nested_obj(10))
    assert json_depth_exceeds(json.loads(nest(2000)))
    assert json_depth_exceeds(nested_obj(900))
    with pytest.raises(ValueError):
        strip_nul(json.loads(nest(2000)))
    with pytest.raises(ValueError):
        contains_nul(nested_obj(900))
    assert contains_nul({"a": ["x\x00"]}) and not contains_nul({"a": ["x"]})
    assert strip_nul({"a": ["x\x00y"]}) == {"a": ["xy"]}


def test_schemas_reject_deep():
    with pytest.raises(ValueError):
        ChatRequest.model_validate({"message": "hello", "a": json.loads(nest(2000))})
    with pytest.raises(ValueError):
        ProposeScheduleRequest.model_validate({"a": json.loads(nest(500))})


@pytest.mark.parametrize("depth", [100, 500, 2000, 20000])
def test_chat_deep_body_is_422(client, depth):
    body = '{"message":"hello","a":' + nest(depth) + "}"
    r = client.post("/internal/v1/chat", content=body, headers={**build_signed_headers("qa_admin"), "Content-Type": "application/json"})
    assert r.status_code in (400, 422), (depth, r.status_code, r.text[:160])


@pytest.mark.parametrize("depth", [500, 2000])
def test_schedule_propose_deep_body_is_422(client, depth):
    body = '{"a":' + nest(depth) + "}"
    r = client.post("/internal/v1/schedules/propose", content=body, headers={**build_signed_headers("qa_admin"), "Content-Type": "application/json"})
    assert r.status_code in (400, 422), (depth, r.status_code, r.text[:160])


def test_normal_nested_chat_still_ok(client):
    body = {"message": "What is the normal range of potassium?", "locale": "en",
            "page_context": {"route": "/x", "pageTitle": "t", "fields": [{"fieldId": "a", "meta": {"x": {"y": [1, 2, {"z": 3}]}}}]}}
    r = client.post("/internal/v1/chat", json=body, headers=build_signed_headers("qa_admin"))
    assert r.status_code == 200, r.text[:200]
