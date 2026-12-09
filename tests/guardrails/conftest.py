"""Guardrails tests: DE api app on SQLite (no PostgreSQL, no external network, mock LLM, synthetic data only).  Independent of tests/digital-employee/conftest.py."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "services" / "digital-employee"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

SECRET = "unit-test-bridge-secret"
GUARD_TOKEN = "unit-test-guard-token"


@pytest.fixture()
def settings(tmp_path):
    from app.core.config import Settings
    return Settings(DATABASE_URL=f"sqlite:///{tmp_path}/de.db", BRIDGE_SHARED_SECRET=SECRET, LLM_PROVIDER="mock", ENABLE_SCHEDULER=False, ACL_ALLOW_DEMO=True,
                    ACL_DEMO_LOGINS="astai2026", GUARD_STATUS_TOKEN=GUARD_TOKEN, EXPORT_DIR=str(tmp_path / "exp"), OE_AUDIT_SPOOL_FILE=str(tmp_path / "spool"),
                    BRIDGE_REQUIRE_NONCE=False, DE_SCOPED_ROLE="")


@pytest.fixture()
def app(settings):
    from app.main import create_app
    return create_app(settings)


@pytest.fixture()
def client(app):
    from fastapi.testclient import TestClient
    with TestClient(app) as c:
        yield c


def headers(login="acl_guard_t1", roles=("Results", "Validation", "Reports"), uid=None, locale="en", lab_units=("U1",)):
    from app.core.auth import sign_bridge_context
    import uuid
    payload = {"user_id": uid or ("u-" + login), "login_name": login, "roles": list(roles), "lab_units": list(lab_units), "locale": locale, "nonce": uuid.uuid4().hex}
    return sign_bridge_context(payload, SECRET)


def chat(client, text, login="acl_guard_t1", roles=("Results", "Validation", "Reports"), locale="en", conv=None, **kw):
    body = {"message": text, "locale": locale}
    if conv:
        body["conversation_id"] = conv
    body.update(kw)
    return client.post("/internal/v1/chat", json=body, headers=headers(login, roles, locale=locale))


def admin_headers(login="acl_admin_m"):
    return headers(login, roles=("Global Administrator",), lab_units=())


@pytest.fixture(autouse=True)
def _real_clock():
    yield
    from app.guardrails.store import set_clock
    set_clock(None)
