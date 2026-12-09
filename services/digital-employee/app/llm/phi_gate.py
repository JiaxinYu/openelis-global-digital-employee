"""Minimal PHI gate at the model-call boundary (H-1 + plan_v2 §1.4).

effective_class = max(declared class, detected class). Anything the Safe Harbor detector
recognises is L3; "nothing recognised" does NOT lower the declared class and does not prove
de-identification. A provider that is blocked is NEVER called, and there is no
"warn and send anyway" path. Tasks that need tools are never routed to providers without
tool-call capability.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from app.llm.provider import ChatRequest, ChatResult, DataClass, ModelProvider
from app.llm.provider_registry import ProviderPolicy, baa_valid, provider_ok_for_phi
from app.privacy.safe_harbor import scan_safe_harbor

KNOWN_LOCALITIES = ("local", "cloud", "mock")


@dataclass
class GateDecision:
    allowed: bool
    reason: str  # OK | PHI_NO_BAA | TOOL_CALL_UNSUPPORTED | ...
    effective_class: DataClass
    declared_class: DataClass
    detected_class: DataClass
    locality: str
    provider_id: str
    detected_categories: Dict[str, int] = field(default_factory=dict)  # categories/counts only


class PhiGateBlocked(Exception):
    def __init__(self, decision: GateDecision) -> None:
        super().__init__(f"{decision.reason} (provider={decision.provider_id}, class={decision.effective_class.name})")
        self.decision = decision


class NoEligibleProvider(Exception):
    pass


def detect_data_class(req: ChatRequest, known_identifiers: Sequence[Any] = ()) -> Tuple[DataClass, Dict[str, int]]:
    scan = scan_safe_harbor([m.get("content") for m in req.messages if isinstance(m, dict)], known_identifiers)
    return (DataClass.L3 if scan["blocked"] else DataClass.L0), scan["hits"]


def effective_locality(provider: ModelProvider) -> str:
    loc = provider.capabilities().locality
    return loc if loc in KNOWN_LOCALITIES else "cloud"  # undeterminable -> cloud


def evaluate(req: ChatRequest, provider: ModelProvider, policy: Optional[ProviderPolicy] = None,
             today: Optional[date] = None, known_identifiers: Sequence[Any] = ()) -> GateDecision:
    today = today or date.today()
    caps = provider.capabilities()
    detected, cats = detect_data_class(req, known_identifiers)
    eff = max(DataClass(req.data_class), detected)
    loc = effective_locality(provider)

    def decision(ok: bool, reason: str) -> GateDecision:
        return GateDecision(ok, reason, eff, DataClass(req.data_class), detected, loc, provider.provider_id, cats)

    if req.requires_tools and not caps.tool_call:
        return decision(False, "TOOL_CALL_UNSUPPORTED")
    if loc != "cloud" or eff < DataClass.L2:
        return decision(True, "OK")
    pol = policy or ProviderPolicy(provider_id=provider.provider_id)
    if provider_ok_for_phi(pol, eff, today):
        return decision(True, "OK_BAA")
    if eff == DataClass.L2 and not baa_valid(pol, today) and pol.deid_basis_ref:
        return decision(True, "OK_DEID_BASIS")
    return decision(False, "PHI_NO_BAA")


async def gated_chat(req: ChatRequest, provider: ModelProvider, policy: Optional[ProviderPolicy] = None,
                     today: Optional[date] = None, known_identifiers: Sequence[Any] = ()) -> ChatResult:
    d = evaluate(req, provider, policy, today, known_identifiers)
    if not d.allowed:
        raise PhiGateBlocked(d)  # provider.chat is never invoked
    req.prompt_hash = hashlib.sha256(
        json.dumps(req.messages, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    return await provider.chat(req)


def route_task(req: ChatRequest, candidates: Iterable[Tuple[ModelProvider, Optional[ProviderPolicy]]],
               today: Optional[date] = None, known_identifiers: Sequence[Any] = ()) -> ModelProvider:
    """First candidate that passes the gate. Providers without tool-call are skipped for tool tasks."""
    blocked: List[GateDecision] = []
    for prov, pol in candidates:
        d = evaluate(req, prov, pol, today, known_identifiers)
        if d.allowed:
            return prov
        blocked.append(d)
    raise NoEligibleProvider("; ".join(f"{b.provider_id}:{b.reason}" for b in blocked) or "no candidates")
