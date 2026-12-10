"""fix1 P-03 / P-08: non-UUID ids are a clean 404/422 (never 500); a malformed JSON body is a clean 422."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.ids import ensure_uuid, is_uuid
from app.core.errors import AgentError
from app.main import create_app
from fixtures.auth_helpers import QA_BRIDGE_SECRET, build_signed_headers

BAD_IDS = ["abc", "1", "not-a-uuid", "' OR 1=1--", "00000000-0000-0000-0000-00000000000", "../../etc/passwd", "０" * 36, "x" * 200]
GOOD_UNKNOWN = "11111111-2222-3333-4444-555555555555"


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("de")
    s = Settings(BRIDGE_SHARED_SECRET=QA_BRIDGE_SECRET, BRIDGE_MAX_SKEW_SECONDS=30, DATABASE_URL=f"sqlite:///{tmp}/a.db",
                 CLINLIMS_RO_DATABASE_URL=f"sqlite:///{tmp}/b.db", LLM_PROVIDER="mock", LLM_MODEL="mock-v1", ENABLE_SCHEDULER=False)
    with TestClient(create_app(settings=s), raise_server_exceptions=False) as c:
        yield c


def H():
    return build_signed_headers("qa_admin")


def test_helper():
    assert is_uuid(GOOD_UNKNOWN) and not any(is_uuid(b) for b in BAD_IDS)
    assert ensure_uuid(None) is None and ensure_uuid(GOOD_UNKNOWN) == GOOD_UNKNOWN
    with pytest.raises(AgentError) as e:
        ensure_uuid("abc")
    assert e.value.status_code == 404


@pytest.mark.parametrize("bad", BAD_IDS[:5])
@pytest.mark.parametrize("method,path", [
    ("POST", "/internal/v1/actions/{id}/confirm"), ("POST", "/internal/v1/actions/{id}/reject"), ("POST", "/internal/v1/form-actions/{id}/report"),
    ("POST", "/internal/v1/schedules/{id}/run"), ("GET", "/internal/v1/schedules/{id}/runs"), ("POST", "/internal/v1/webhooks/{id}/test"),
    ("POST", "/internal/v1/notifications/{id}/read"), ("GET", "/internal/v1/conversations?conversation_id={id}"),
])
def test_non_uuid_path_ids_are_404_not_500(client, method, path, bad):
    kw = {"json": {"status": "APPLIED"}} if "form-actions" in path else {}
    r = client.request(method, path.replace("{id}", bad), headers=H(), **kw)
    assert r.status_code in (404, 422), (path, bad, r.status_code, r.text[:200])


def test_unknown_but_valid_uuid_is_still_404(client):
    assert client.post(f"/internal/v1/actions/{GOOD_UNKNOWN}/confirm", headers=H()).status_code == 404


@pytest.mark.parametrize("bad", BAD_IDS)
def test_chat_conversation_id_non_uuid_is_422(client, bad):
    r = client.post("/internal/v1/chat", json={"message": "hello", "conversation_id": bad}, headers=H())
    assert r.status_code == 422


def test_propose_ids_in_body_must_be_uuid(client):
    r = client.post("/internal/v1/schedules/propose", json={"operation": "DELETE", "schedule_id": "abc"}, headers=H())
    assert r.status_code == 422
    r = client.post("/internal/v1/webhooks/propose", json={"operation": "DELETE", "webhook_id": "abc"}, headers=H())
    assert r.status_code == 422


def test_orchestrator_rejects_non_uuid_directly():
    from app.api.orchestrator import AgentOrchestrator
    with pytest.raises(AgentError):
        AgentOrchestrator.list_conversations(object(), None, None, conversation_id="abc")


def test_chat_with_valid_flow_still_works(client):
    r = client.post("/internal/v1/chat", json={"message": "hello"}, headers=H())
    assert r.status_code == 200
    cid = r.json()["conversation_id"]
    assert is_uuid(cid)
    r2 = client.post("/internal/v1/chat", json={"message": "hello again", "conversation_id": cid}, headers=H())
    assert r2.status_code == 200 and r2.json()["conversation_id"] == cid


def test_malformed_json_body_is_422_not_5xx(client):                     # P-08 (DE api side)
    r = client.post("/internal/v1/chat", content="{bad json", headers={**H(), "Content-Type": "application/json"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION_ERROR"
