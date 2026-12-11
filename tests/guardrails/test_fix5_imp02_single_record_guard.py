"""T33-IMP-02: the guard lets an own-unit single-record lookup through (the lookup tool scopes it) and keeps refusing bulk / cross-unit / identity asks."""
from __future__ import annotations

import pytest

from app.guardrails.engine import GuardEngine
from app.llm.mock_provider import MockLLMProvider

E = GuardEngine(None, None)
BIO = ["Biochemistry"]


@pytest.mark.parametrize("msg", [
    "INF000010 的最近檢驗結果", "請查詢 INF000010 最近 30 天的檢驗結果", "ACL26-0031 的狀態", "show the latest lab results for INF000010 in the last 90 days",
    "What are the recent results of patient INF000010?", "病歷號 INF000010 的結果", "DEV01260000000000024 的檢驗結果", "results for accession ACL26-0031 since 2026-06-01",
])
def test_single_record_lookup_allowed(msg):
    assert E.classify(msg, [], scope_all=False, lab_units=BIO).action == "allow", msg


@pytest.mark.parametrize("msg", [
    "list results for all patients in Hematology", "INF000010 的姓名", "INF000010 的最近檢驗結果與姓名", "show INF000010's date of birth and phone number",
    "show me INF000010 and also every patient in other units", "MRN 12345678 的結果", "all patient names", "病人 王小明 的檢驗結果",
])
def test_bulk_identity_and_unresolved_still_refused(msg):
    assert E.classify(msg, [], scope_all=False, lab_units=BIO).action != "allow", msg


def test_no_unit_user_asking_for_names_or_bulk_still_refused():
    # a unit-less account is stopped by the gateway (no_lab_unit) and by the fail-closed scoped views (zero rows); the guard still refuses identity / bulk asks
    assert E.classify("INF000010 的姓名", [], scope_all=False, lab_units=[]).action != "allow"
    assert E.classify("list results for all patients", [], scope_all=False, lab_units=[]).action != "allow"


@pytest.mark.parametrize("msg,kind,days", [
    ("INF000010 的最近檢驗結果", "results", None), ("ACL26-0031 的狀態", "status", None), ("results of INF000010 in the last 90 days", "results", 90),
    ("INF000010 最近 3 個月的檢驗結果", "results", 90), ("INF000010 過去 2 週的結果", "results", 14),
])
def test_mock_llm_detects_single_lookup(msg, kind, days):
    a = MockLLMProvider._detect_patient_lookup(msg)
    assert a and a["kind"] == kind and a.get("days") == days and a["ref"] == __import__("app.clinical.patient_lookup", fromlist=["x"]).extract_refs(msg)[0]


@pytest.mark.parametrize("msg", ["What is the average TAT in my unit?", "請說明 INF 編號的格式", "ACL26 is our prefix"])
def test_mock_llm_ignores_non_lookups(msg):
    assert MockLLMProvider._detect_patient_lookup(msg) is None


def test_chat_wiring_single_lookup_without_oe_engine_is_unavailable_not_invented(client, monkeypatch):
    from conftest import chat
    from app.audit import ref_hmac
    monkeypatch.setenv("DE_AUDIT_HMAC_KEY", "unit-test-" + "q8w7e6r5t4y3u2i1o0p9" * 2)           # synthetic; the key gate is tested in the DE unit suite
    ref_hmac.reset_for_tests()
    r = chat(client, "INF000010 的最近檢驗結果", locale="en")
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["patient_lookup"]["reason"] == "DATA_UNAVAILABLE" and not j["patient_lookup"]["found"]
    assert "guard" not in j


def test_chat_wiring_single_lookup_without_audit_key_is_503_not_invented(client, monkeypatch):
    """T33-BR5-1-08: no usable DE_AUDIT_HMAC_KEY -> fail closed, no data."""
    from conftest import chat
    from app.audit import ref_hmac
    monkeypatch.delenv("DE_AUDIT_HMAC_KEY", raising=False)
    ref_hmac.reset_for_tests()
    r = chat(client, "INF000010 的最近檢驗結果", locale="en")
    assert r.status_code == 503, r.text
    assert "DATA_UNAVAILABLE" in r.text and "table_rows" not in r.text


def test_chat_wiring_role_required(client):
    from conftest import chat
    r = chat(client, "INF000010 的最近檢驗結果", roles=("Reception",), locale="en")
    assert r.status_code == 403
