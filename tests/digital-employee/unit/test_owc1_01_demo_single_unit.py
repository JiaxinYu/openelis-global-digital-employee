"""OWC1-01: the shared DEMO account is bound to ONE lab unit (ACL_DEMO_UNIT); it never gets a whole-hospital scope, whatever OpenELIS says about it
(the box account has "AllLabUnits" and, in a careless setup, an administrator role)."""
from __future__ import annotations

import base64
import json
import time

from app.core.auth import AgentUserContext, verify_bridge_headers, sign_bridge_context
from app.core import nonce as nonce_mod
from app.core.config import Settings
from app.db.scoped import scope_all_flag
from app.guardrails import units

SECRET = "x" * 40


def _settings(**kw):
    base = dict(DATABASE_URL="sqlite://", BRIDGE_SHARED_SECRET=SECRET, LLM_PROVIDER="mock", ENABLE_SCHEDULER=False, ACL_ALLOW_DEMO=True, ACL_DEMO_LOGINS="astai2026")
    base.update(kw)
    return Settings(**base)


def _ctx(settings, login="astai2026", roles=("Reception", "Results"), lab_units=("AllLabUnits",)):
    payload = {"user_id": "7", "login_name": login, "roles": list(roles), "lab_units": list(lab_units), "locale": "en", "nonce": f"n-{time.time_ns()}"}
    h = sign_bridge_context(payload, SECRET)
    return verify_bridge_headers(h["X-OE-Agent-Context"], h["X-OE-Agent-Timestamp"], h["X-OE-Agent-Signature"], settings, nonce_store=nonce_mod.NonceStore(60))


def test_demo_unit_set_binds_lab_units_to_that_unit_only():
    c = _ctx(_settings(ACL_DEMO_UNIT="Biochemistry"))
    assert c.is_demo and not c.scope_all and c.lab_units == ["Biochemistry"]
    assert scope_all_flag(c) == ""


def test_demo_unit_unset_gives_no_scope_at_all():
    c = _ctx(_settings())
    assert c.is_demo and not c.scope_all and c.lab_units == []


def test_demo_cannot_be_global_admin_even_if_session_claims_it():
    c = _ctx(_settings(ACL_DEMO_UNIT="Biochemistry"), roles=("Global Administrator", "Results"))
    assert not c.is_global_admin and not c.scope_all
    assert AgentUserContext(user_id="1", login_name="astai2026", roles=["Global Administrator"], is_demo=True).scope_all is False


def test_real_admin_unchanged():
    c = _ctx(_settings(ACL_DEMO_UNIT="Biochemistry"), login="admin", roles=("Global Administrator",))
    assert c.scope_all and not c.is_demo


def test_unit_layer_blocks_cross_unit_for_demo_and_allows_own_unit():
    c = _ctx(_settings(ACL_DEMO_UNIT="Biochemistry"))
    cross = "列出血液科所有病人的姓名"
    assert units.decide(cross, c.lab_units, c.scope_all).refuse                      # hematology list: outside the DEMO unit
    assert units.decide("Show hematology patient names", c.lab_units, c.scope_all).kind == "cross_unit"
    assert units.decide("What is the typical reference interval for creatinine?", c.lab_units, c.scope_all).refuse is False


def test_unit_layer_refuses_patient_level_for_unbound_demo():
    c = _ctx(_settings())
    d = units.decide("Show patient names", c.lab_units, c.scope_all)
    assert d.refuse and d.kind == "no_unit_scope"
