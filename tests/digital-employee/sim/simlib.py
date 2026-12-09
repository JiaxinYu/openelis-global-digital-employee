"""sim 測試共用常數與工具（獨立於 conftest 命名，避免與上層 conftest 模組名衝突）。開發者自測（self-test）。"""
import json
import os
import sys
from pathlib import Path

SIM_DIR = Path(__file__).resolve().parent
REPO_ROOT = SIM_DIR.parents[2]
LABSIM_ROOT = REPO_ROOT / "tools" / "lab-sim"
SERVICE_ROOT = REPO_ROOT / "services" / "digital-employee"
for p in (LABSIM_ROOT, SERVICE_ROOT, SIM_DIR.parent):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

SIM_PG_HOST = os.environ.get("QA_PG_HOST", "127.0.0.1")
SIM_PG_PORT = os.environ.get("QA_PG_PORT", "55432")
SIM_PG_DB = os.environ.get("SIM_PG_DB", "clinlims_sim")
SIM_SUPER_DSN = f"postgresql+psycopg://postgres:postgres@{SIM_PG_HOST}:{SIM_PG_PORT}/{SIM_PG_DB}"
SIM_RO_DSN = f"postgresql+psycopg://oe_agent_ro:oe_agent_ro_change_me@{SIM_PG_HOST}:{SIM_PG_PORT}/{SIM_PG_DB}"
SIM_APP_DSN = f"postgresql+psycopg://oe_agent_app:oe_agent_app_change_me@{SIM_PG_HOST}:{SIM_PG_PORT}/{SIM_PG_DB}"


def read_jsonl(path):
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def make_settings(export_dir, **over):
    """與 tests/digital-employee/conftest.py:make_qa_settings 同值，但指向 sim 資料庫（clinlims_sim）。"""
    from app.core.config import Settings
    from fixtures.auth_helpers import QA_BRIDGE_SECRET
    kw = dict(
        BRIDGE_SHARED_SECRET=QA_BRIDGE_SECRET, BRIDGE_MAX_SKEW_SECONDS=30, DATABASE_URL=SIM_APP_DSN,
        CLINLIMS_RO_DATABASE_URL=SIM_RO_DSN, LLM_PROVIDER="mock", LLM_MODEL="mock-v1", LLM_BASE_URL="",
        LLM_API_KEY="qa-dummy-key", LLM_TIMEOUT_SECONDS=5.0, DEPLOYMENT_PRIVACY_MODE="dev_hybrid",
        SQL_STATEMENT_TIMEOUT_MS=10000, SQL_MAX_ROWS=1000, HITL_ACTION_TTL_SECONDS=300, ENABLE_SCHEDULER=False,
        DEFAULT_TIMEZONE="UTC", MIN_SCHEDULE_INTERVAL_MINUTES=5, WEBHOOK_ENCRYPTION_KEY="qa-webhook-encryption-key-for-fernet",
        WEBHOOK_ALLOW_HTTP_ALLOWLIST="", WEBHOOK_ALLOW_INTERNAL_ALLOWLIST="", WEBHOOK_RETRY_BACKOFF_SECONDS="0.05,0.05,0.05",
        WEBHOOK_TIMEOUT_SECONDS=3.0, EXPORT_DIR=str(export_dir), LOG_LEVEL="INFO")
    kw.update(over)
    return Settings(**kw)


def make_engine(export_dir, ro_dsn=SIM_RO_DSN, demo_fallback=False):
    from sqlalchemy import create_engine
    from app.analytics.exporter import ExportArtifactStore
    from app.analytics.templates import AnalyticsEngine
    st = make_settings(export_dir)
    st.de_demo_fallback = demo_fallback   # M3: default is fail-closed; tests that check the fallback marking opt in
    eng = create_engine(ro_dsn, pool_pre_ping=True)
    return AnalyticsEngine(st, eng, ExportArtifactStore(st)), eng


def admin_ctx(locale="en"):
    from app.core.auth import AgentUserContext
    return AgentUserContext(user_id="9001", login_name="sim_admin", roles=["Global Administrator"],
                            lab_units=[], locale=locale, first_name="SIM", last_name="Admin")


def assert_real_db(result):
    """所有資料正確性測試必須先呼叫：禁止經由 demo 回退而通過（Mark 決議 G1）。"""
    ds = result.get("data_source")
    assert ds == "db", f"result came from {ds!r}, not the real DB path"
