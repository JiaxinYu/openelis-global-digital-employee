"""OWC1-14 Cache-Control no-store on DE responses; T33-BR5-4-09 client HTTP errors never reported as INTERNAL_ERROR."""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.errors import register_exception_handlers


@pytest.mark.parametrize("status,code", [(400, "VALIDATION_ERROR"), (405, "VALIDATION_ERROR"), (413, "VALIDATION_ERROR"), (403, "RBAC_FORBIDDEN"), (404, "NOT_FOUND"), (401, "UNAUTHORIZED"), (500, "INTERNAL_ERROR")])
def test_http_exception_codes(status, code):
    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/x")
    def x():
        raise StarletteHTTPException(status_code=status, detail="d")
    r = TestClient(app, raise_server_exceptions=False).get("/x")
    assert r.status_code == status and r.json()["error"]["code"] == code


def test_de_responses_are_no_store(tmp_path):
    from app.core.config import Settings
    from app.main import create_app
    s = Settings(DATABASE_URL=f"sqlite:///{tmp_path}/de.db", BRIDGE_SHARED_SECRET="unit-test-bridge-secret", LLM_PROVIDER="mock", ENABLE_SCHEDULER=False, EXPORT_DIR=str(tmp_path / "e"),
                 OE_AUDIT_SPOOL_FILE=str(tmp_path / "sp"), BRIDGE_REQUIRE_NONCE=False, DE_SCOPED_ROLE="")
    with TestClient(create_app(s)) as c:
        r = c.get("/internal/v1/conversations")                 # 401 here: the header must still be set on error responses
        assert r.headers.get("cache-control") == "no-store" and r.headers.get("pragma") == "no-cache"
