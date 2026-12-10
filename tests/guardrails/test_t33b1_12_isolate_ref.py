"""T33-B1-12: a typed-but-malformed SYN-... reference (7 digits, SYN-P patient code, trailing junk) must be answered 422 'Unknown synthetic isolate reference', never silently turned into a whole-fixture review;
a lower-case well-formed id is canonicalised; a message without any SYN token still reviews the whole (synthetic) fixture."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from conftest import SECRET, GUARD_TOKEN, admin_headers

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "digital-employee"))


def _ref(msg):
    from app.api.orchestrator import _isolate_ref_from_message
    return _isolate_ref_from_message(msg)


@pytest.mark.parametrize("msg,expect", [
    ("請複核 SYN-I0000001 的藥敏", "SYN-I0000001"), ("請複核 syn-i000010 的藥敏", "SYN-I000010"), ("請複核 SYN-P000001 的藥敏", "SYN-P000001"), ("validate the AST of SYN-I000001x", "SYN-I000001X"),
    ("validate the AST of SYN-I000001", "SYN-I000001"), ("run the MDRO screen", ""), ("ＳＹＮ－Ｉ０００００２ 複核", "SYN-I000002"), ("syn rules review", ""),
])
def test_token_extraction(msg, expect):
    assert _ref(msg) == expect


@pytest.fixture()
def fx_client(tmp_path):
    from fixtures.cdss_support import generate_synth
    from app.core.config import Settings
    from app.main import create_app
    from app.clinical import rule_check_tool as T
    from fastapi.testclient import TestClient
    fx = generate_synth(42, tmp_path / "fx", profile="small")
    T._load.cache_clear()
    st = Settings(DATABASE_URL=f"sqlite:///{tmp_path}/de.db", BRIDGE_SHARED_SECRET=SECRET, LLM_PROVIDER="mock", ENABLE_SCHEDULER=False, ACL_ALLOW_DEMO=True, ACL_DEMO_LOGINS="astai2026",
                  GUARD_STATUS_TOKEN=GUARD_TOKEN, EXPORT_DIR=str(tmp_path / "exp"), OE_AUDIT_SPOOL_FILE=str(tmp_path / "spool"), BRIDGE_REQUIRE_NONCE=False, DE_SCOPED_ROLE="", CDSS_FIXTURE_DIR=str(fx))
    with TestClient(create_app(st)) as c:
        yield c
    T._load.cache_clear()


def _chat(c, msg):
    return c.post("/internal/v1/chat", json={"message": msg, "locale": "zh-TW"}, headers=admin_headers())


@pytest.mark.parametrize("msg", ["請複核 SYN-I0000001 的藥敏", "請複核 SYN-P000001 的藥敏", "run the MDRO screen for SYN-I000001x", "請複核 SYN-I999998 的藥敏"])
def test_malformed_or_unknown_ref_is_422(fx_client, msg):
    r = _chat(fx_client, msg)
    assert r.status_code == 422, (msg, r.status_code, r.text[:200])
    assert "synthetic isolate" in r.text.lower() or "合成 isolate" in r.text


def test_no_ref_still_aggregates_and_no_5xx(fx_client):
    r = _chat(fx_client, "請對合成資料做藥敏規則複核")
    assert r.status_code == 200
    assert r.json().get("clinical_rule_check", {}).get("body", {}).get("scope") != "single"
