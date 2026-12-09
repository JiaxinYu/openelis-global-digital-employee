"""P3 + H-1: provider abstraction (mock only), BAA gate and PHI gate. No real model, no network."""
from __future__ import annotations

import asyncio
import json
from datetime import date, timedelta

import pytest

from app.llm.phi_gate import NoEligibleProvider, PhiGateBlocked, detect_data_class, evaluate, gated_chat, route_task
from app.llm.provider import (
    ChatRequest, ChatResult, DataClass, HealthStatus, MockModelProvider, ModelProvider, ProviderCapabilities,
)
from app.llm.provider_registry import ProviderPolicy, ProviderRegistry, provider_ok_for_phi

TODAY = date(2026, 12, 8)
L, T = DataClass, ProviderPolicy


class CountingProvider(ModelProvider):
    def __init__(self, pid="cloud-x", locality="cloud", tool_call=True):
        self.provider_id, self.locality, self._tool, self.calls = pid, locality, tool_call, 0

    def capabilities(self):
        return ProviderCapabilities(tool_call=self._tool, locality=self.locality)

    async def chat(self, req):
        self.calls += 1
        return ChatResult(content="ok", provider_id=self.provider_id)

    async def health(self):
        return HealthStatus(True)


def req(text="aggregate weekly counts", dc=L.L1, tools=None):
    return ChatRequest(task="summarize", messages=[{"role": "user", "content": text}], data_class=dc, tools=tools)


def run(coro):
    return asyncio.run(coro)


def good_policy(**kw):
    base = dict(provider_id="cloud-x", baa_signed=True, baa_ref="BAA-TEST-1", baa_expires=TODAY + timedelta(days=30),
                phi_allowed_max_class=L.L3)
    base.update(kw)
    return ProviderPolicy(**base)


# ---- H-1 -----------------------------------------------------------------------------
def test_h1_no_baa_blocks_l2_and_provider_not_called():
    p = CountingProvider()
    with pytest.raises(PhiGateBlocked) as e:
        run(gated_chat(req(dc=L.L2), p, ProviderPolicy("cloud-x"), TODAY))
    assert e.value.decision.reason == "PHI_NO_BAA" and p.calls == 0


def test_h1_signed_without_reference_blocks():
    p = CountingProvider()
    pol = good_policy(baa_ref="")
    assert not provider_ok_for_phi(pol, L.L2, TODAY)
    with pytest.raises(PhiGateBlocked):
        run(gated_chat(req(dc=L.L2), p, pol, TODAY))
    assert p.calls == 0


@pytest.mark.parametrize("exp", [None, TODAY - timedelta(days=1)])
def test_h1_expired_or_missing_expiry_blocks(exp):
    p = CountingProvider()
    pol = good_policy(baa_expires=exp)
    assert not provider_ok_for_phi(pol, L.L2, TODAY)
    with pytest.raises(PhiGateBlocked):
        run(gated_chat(req(dc=L.L2), p, pol, TODAY))
    assert p.calls == 0


def test_h1_expiry_day_is_still_valid():
    assert provider_ok_for_phi(good_policy(baa_expires=TODAY), L.L3, TODAY)


def test_h1_insufficient_max_class_blocks():
    p = CountingProvider()
    pol = good_policy(phi_allowed_max_class=L.L2)
    with pytest.raises(PhiGateBlocked):
        run(gated_chat(req(dc=L.L3), p, pol, TODAY))
    assert p.calls == 0
    assert run(gated_chat(req(dc=L.L2), p, pol, TODAY)).content == "ok" and p.calls == 1


def test_h1_valid_baa_allows_l3_only_with_l3_max():
    p = CountingProvider()
    assert run(gated_chat(req(dc=L.L3), p, good_policy(), TODAY)).content == "ok"


@pytest.mark.parametrize("dc", [L.L0, L.L1])
def test_h1_l0_l1_not_restricted(dc):
    p = CountingProvider()
    assert run(gated_chat(req(dc=dc), p, ProviderPolicy("cloud-x"), TODAY)).content == "ok" and p.calls == 1


def test_h1_unknown_locality_is_treated_as_cloud():
    p = CountingProvider(locality="unknown")
    with pytest.raises(PhiGateBlocked) as e:
        run(gated_chat(req(dc=L.L3), p, None, TODAY))
    assert e.value.decision.locality == "cloud" and p.calls == 0


@pytest.mark.parametrize("loc", ["local", "mock"])
def test_h1_local_and_mock_are_not_bound_by_baa(loc):
    p = CountingProvider(locality=loc)
    assert run(gated_chat(req(dc=L.L3), p, None, TODAY)).content == "ok" and p.calls == 1


def test_h1_l2_without_baa_passes_only_with_deid_basis_ref_and_l3_never():
    p = CountingProvider()
    assert not evaluate(req(dc=L.L2), p, ProviderPolicy("cloud-x"), TODAY).allowed
    pol = ProviderPolicy("cloud-x", deid_basis_ref="DEID-RECORD-1")
    assert evaluate(req(dc=L.L2), p, pol, TODAY).allowed
    assert not evaluate(req(dc=L.L3), p, pol, TODAY).allowed


def test_h1_policy_defaults_are_restrictive():
    d = ProviderPolicy("x")
    assert (d.locality, d.baa_signed, d.baa_ref, d.baa_expires, d.phi_allowed_max_class) == ("cloud", False, "", None, L.L1)
    assert ProviderRegistry().get("never-registered").baa_signed is False


# ---- abstraction / gate ---------------------------------------------------------------
def test_mock_provider_contract_is_deterministic():
    m = MockModelProvider()
    caps = m.capabilities()
    assert (caps.locality, caps.tool_call, caps.json_mode, caps.embedding) == ("mock", True, True, False)
    r1, r2 = run(m.chat(req())), run(m.chat(req()))
    assert r1.content == r2.content and r1.provider_id == "mock" and m.call_count == 2
    assert run(m.health()).ok is True
    tc = run(m.tool_call(req(tools=[{"type": "function", "function": {"name": "f1"}}])))
    assert [t.name for t in tc] == ["f1"]


def test_l3_to_cloud_is_blocked_and_not_called():
    p = CountingProvider()
    with pytest.raises(PhiGateBlocked):
        run(gated_chat(req(dc=L.L3), p, None, TODAY))
    assert p.calls == 0


def test_declared_l1_with_synthetic_accession_is_escalated_to_l3_and_blocked():
    p = CountingProvider()
    r = req("please summarise case SYN-ACC-20260305-0042", dc=L.L1)
    d = evaluate(r, p, None, TODAY)
    assert (d.declared_class, d.detected_class, d.effective_class) == (L.L1, L.L3, L.L3)
    with pytest.raises(PhiGateBlocked):
        run(gated_chat(r, p, None, TODAY))
    assert p.calls == 0
    assert "SYN-ACC" not in json.dumps(d.detected_categories) and set(d.detected_categories) <= set("ABCDEFGHIJKLMNOPQR")


def test_known_identifier_escalates_even_without_pattern():
    d, cats = detect_data_class(req("Lin Xiaoming has a result"), known_identifiers=[("A", "Lin Xiaoming")])
    assert d == L.L3 and cats == {"A": 1}


def test_tool_task_is_never_routed_to_provider_without_tool_call():
    no_tool = CountingProvider("anthropic-like", locality="local", tool_call=False)
    with_tool = MockModelProvider()
    r = req(tools=[{"type": "function", "function": {"name": "t"}}], dc=L.L0)
    assert evaluate(r, no_tool).reason == "TOOL_CALL_UNSUPPORTED"
    assert route_task(r, [(no_tool, None), (with_tool, None)]) is with_tool
    with pytest.raises(PhiGateBlocked):
        run(gated_chat(r, no_tool))
    assert no_tool.calls == 0
    with pytest.raises(NoEligibleProvider):
        route_task(r, [(no_tool, None)])
    # without tools the same provider is fine
    assert route_task(req(dc=L.L0), [(no_tool, None)]) is no_tool


def test_route_falls_through_blocked_cloud_to_local():
    cloud, local = CountingProvider("cloud-x"), CountingProvider("local-y", locality="local")
    assert route_task(req(dc=L.L3), [(cloud, None), (local, None)], TODAY) is local


def test_gate_sets_prompt_hash_and_data_class_ordering():
    m = MockModelProvider()
    r = req()
    run(gated_chat(r, m))
    assert len(r.prompt_hash) == 64
    assert L.L0 < L.L1 < L.L2 < L.L3
