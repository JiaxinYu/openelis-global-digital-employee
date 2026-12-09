"""fix1 (upstream bug): guardrails/store.py must mirror guard events to oe_audit with a purpose the audit.events CHECK accepts."""
from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STORE = ROOT / "services" / "digital-employee" / "app" / "guardrails" / "store.py"
PATCH_APP = ROOT / "deploy" / "login-audit-package" / "patch_app.py"
OE_PURPOSES = ("REGISTRATION", "RESULT_ENTRY", "VALIDATION", "REPORTING", "QA", "UNSPECIFIED", "BREAK_GLASS")


def test_store_uses_an_allowed_oe_audit_purpose():
    src = STORE.read_text(encoding="utf-8")
    assert 'purpose="SECURITY"' not in src
    assert 'purpose="QA"' in src and "QA" in OE_PURPOSES


def test_login_audit_hotfix_tool_sees_it_as_upstream_fixed():
    spec = importlib.util.spec_from_file_location("patch_app_fix1", PATCH_APP)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.store_state(STORE.read_text(encoding="utf-8")) == "upstream-fixed"
