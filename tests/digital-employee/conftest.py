"""Pytest root configuration for independent Digital Employee QA Suite.

Connects to the isolated real PostgreSQL 16 test instance (`oe-qa-postgres` on
localhost:55432) with:
  - `oe_agent_app` for `agent_meta` (append-only `audit_logs`)
  - `oe_agent_ro`  for `clinlims` (strictly read-only)
  - `postgres`     superuser ONLY for test harness setup/teardown
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from typing import Generator

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import create_engine, text

REPO_ROOT = Path(__file__).resolve().parents[2]
SERVICE_ROOT = REPO_ROOT / "services" / "digital-employee"
FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"

if str(SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVICE_ROOT))
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

PG_HOST = os.environ.get("QA_PG_HOST", "127.0.0.1")
PG_PORT = os.environ.get("QA_PG_PORT", "55432")
PG_DB = os.environ.get("QA_PG_DB", "clinlims")

SUPERUSER_DB_URL = f"postgresql+psycopg://postgres:postgres@{PG_HOST}:{PG_PORT}/{PG_DB}"
APP_DB_URL = f"postgresql+psycopg://oe_agent_app:oe_agent_app_change_me@{PG_HOST}:{PG_PORT}/{PG_DB}"
RO_DB_URL = f"postgresql+psycopg://oe_agent_ro:oe_agent_ro_change_me@{PG_HOST}:{PG_PORT}/{PG_DB}"

from app.core.config import Settings
from app.main import create_app
from fixtures.auth_helpers import QA_BRIDGE_SECRET
from fixtures.mock_servers import (
    InternalCanaryServer,
    MockOpenAICompatibleServer,
    MockWebhookReceiver,
)


@pytest.fixture(scope="session")
def pg_superuser_engine():
    engine = create_engine(SUPERUSER_DB_URL, pool_pre_ping=True)
    yield engine
    engine.dispose()


@pytest.fixture(scope="session")
def pg_ro_engine():
    engine = create_engine(RO_DB_URL, pool_pre_ping=True)
    yield engine
    engine.dispose()


@pytest.fixture(scope="session")
def pg_app_engine():
    engine = create_engine(APP_DB_URL, pool_pre_ping=True)
    yield engine
    engine.dispose()


@pytest.fixture(scope="session")
def mock_webhook_server() -> Generator[MockWebhookReceiver, None, None]:
    srv = MockWebhookReceiver().start()
    yield srv
    srv.stop()


@pytest.fixture(scope="session")
def canary_server() -> Generator[InternalCanaryServer, None, None]:
    srv = InternalCanaryServer().start()
    yield srv
    srv.stop()


@pytest.fixture(scope="session")
def mock_ollama_server() -> Generator[MockOpenAICompatibleServer, None, None]:
    srv = MockOpenAICompatibleServer().start()
    yield srv
    srv.stop()


@pytest.fixture(scope="function")
def clean_agent_meta(pg_superuser_engine):
    """Clean agent_meta tables before each test using superuser (preserving schema & grants)."""
    with pg_superuser_engine.begin() as conn:
        conn.execute(
            text(
                """
                TRUNCATE TABLE
                    agent_meta.webhook_deliveries,
                    agent_meta.notifications,
                    agent_meta.schedule_runs,
                    agent_meta.schedules,
                    agent_meta.webhooks,
                    agent_meta.pending_actions,
                    agent_meta.messages,
                    agent_meta.conversations,
                    agent_meta.audit_logs
                CASCADE
                """
            )
        )
        # Ensure qa_revoked user is restored to active with Reports role before each test
        conn.execute(text("UPDATE clinlims.system_user SET is_active = 'Y' WHERE id = 1004"))
        conn.execute(
            text(
                """
                INSERT INTO clinlims.system_user_role (system_user_id, role_id)
                VALUES (1004, 4)
                ON CONFLICT DO NOTHING
                """
            )
        )


@pytest.fixture(scope="function")
def qa_export_dir(tmp_path: Path) -> Path:
    d = tmp_path / "exports"
    d.mkdir(parents=True, exist_ok=True)
    return d


def make_qa_settings(
    export_dir: Path,
    *,
    webhook_http_allowlist: str = "",
    webhook_internal_allowlist: str = "",
    webhook_retry_backoff_seconds: str = "0.05,0.05,0.05",
    llm_provider: str = "mock",
    llm_model: str = "mock-v1",
    llm_base_url: str = "",
    deployment_privacy_mode: str = "dev_hybrid",
    sql_statement_timeout_ms: int = 10000,
    enable_scheduler: bool = True,
    llm_timeout_seconds: float = 5.0,
) -> Settings:
    return Settings(
        BRIDGE_SHARED_SECRET=QA_BRIDGE_SECRET,
        BRIDGE_MAX_SKEW_SECONDS=30,
        DATABASE_URL=APP_DB_URL,
        CLINLIMS_RO_DATABASE_URL=RO_DB_URL,
        LLM_PROVIDER=llm_provider,
        LLM_MODEL=llm_model,
        LLM_BASE_URL=llm_base_url,
        LLM_API_KEY="qa-dummy-key",
        LLM_TIMEOUT_SECONDS=llm_timeout_seconds,
        DEPLOYMENT_PRIVACY_MODE=deployment_privacy_mode,
        SQL_STATEMENT_TIMEOUT_MS=sql_statement_timeout_ms,
        SQL_MAX_ROWS=1000,
        HITL_ACTION_TTL_SECONDS=300,
        ENABLE_SCHEDULER=enable_scheduler,
        DEFAULT_TIMEZONE="UTC",
        MIN_SCHEDULE_INTERVAL_MINUTES=5,
        WEBHOOK_ENCRYPTION_KEY="qa-webhook-encryption-key-for-fernet",
        WEBHOOK_ALLOW_HTTP_ALLOWLIST=webhook_http_allowlist,
        WEBHOOK_ALLOW_INTERNAL_ALLOWLIST=webhook_internal_allowlist,
        WEBHOOK_RETRY_BACKOFF_SECONDS=webhook_retry_backoff_seconds,
        WEBHOOK_TIMEOUT_SECONDS=3.0,
        EXPORT_DIR=str(export_dir),
        LOG_LEVEL="INFO",
    )


@pytest.fixture(scope="function")
def qa_app(clean_agent_meta, qa_export_dir, mock_webhook_server):
    """Real FastAPI app wired to real PostgreSQL (oe_agent_app + oe_agent_ro)."""
    settings = make_qa_settings(
        qa_export_dir,
        webhook_http_allowlist=mock_webhook_server.host_port,
        webhook_internal_allowlist=mock_webhook_server.host_port,
    )
    app = create_app(settings=settings)
    app.state.scheduler.start()
    yield app
    app.state.scheduler.shutdown()
    app.state.db_manager.dispose()


@pytest_asyncio.fixture(scope="function")
async def api_client(qa_app):
    transport = httpx.ASGITransport(app=qa_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://qa-bridge.local") as client:
        yield client
