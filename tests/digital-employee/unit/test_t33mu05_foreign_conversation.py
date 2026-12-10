"""T33-MU-05: POST /chat with another user's or an unknown conversation_id is a uniform 404 (no silent new conversation, no existence oracle); own id still continues."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from fixtures.auth_helpers import QA_BRIDGE_SECRET, build_signed_headers

UNKNOWN = "11111111-2222-3333-4444-555555555555"


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("mu05")
    s = Settings(BRIDGE_SHARED_SECRET=QA_BRIDGE_SECRET, BRIDGE_MAX_SKEW_SECONDS=30, DATABASE_URL=f"sqlite:///{tmp}/a.db",
                 CLINLIMS_RO_DATABASE_URL=f"sqlite:///{tmp}/b.db", LLM_PROVIDER="mock", LLM_MODEL="mock-v1", ENABLE_SCHEDULER=False)
    with TestClient(create_app(settings=s), raise_server_exceptions=False) as c:
        yield c


def _post(c, user, cid):
    return c.post("/internal/v1/chat", json={"message": "hello", "conversation_id": cid}, headers=build_signed_headers(user))


def test_foreign_and_unknown_ids_are_indistinguishable_404(client):
    cid = _post(client, "qa_admin", None).json()["conversation_id"]
    foreign, unknown = _post(client, "qa_labtech", cid), _post(client, "qa_labtech", UNKNOWN)
    assert foreign.status_code == unknown.status_code == 404
    strip = lambda r: {k: v for k, v in r.json()["error"].items() if k != "request_id"}
    assert strip(foreign) == strip(unknown)
    assert cid not in foreign.text


def test_foreign_post_does_not_touch_owner_conversation(client):
    cid = _post(client, "qa_admin", None).json()["conversation_id"]
    _post(client, "qa_labtech", cid)
    r = client.get("/internal/v1/conversations", params={"conversation_id": cid}, headers=build_signed_headers("qa_admin"))
    msgs = [m for c in r.json()["conversations"] for m in c["messages"]]
    assert len(msgs) == 2                                    # only the owner's original user+assistant turn


def test_own_id_still_continues(client):
    cid = _post(client, "qa_admin", None).json()["conversation_id"]
    r = _post(client, "qa_admin", cid)
    assert r.status_code == 200 and r.json()["conversation_id"] == cid
