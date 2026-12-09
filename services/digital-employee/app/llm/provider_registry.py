"""Provider policy (H-1 BAA gate). Safe defaults: cloud, no BAA, at most L1."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Dict, Optional

from app.llm.provider import DataClass


@dataclass
class ProviderPolicy:
    provider_id: str
    locality: str = "cloud"  # local | cloud | mock
    baa_signed: bool = False
    baa_ref: str = ""
    baa_expires: Optional[date] = None
    phi_allowed_max_class: DataClass = DataClass.L1
    data_retention_zero: bool = False
    training_use_prohibited: bool = False
    log_retention_days: Optional[int] = None
    region: str = ""
    subprocessors_reviewed: bool = False
    deid_basis_ref: str = ""  # reference to a 164.514(b) Safe Harbor / expert determination record
    last_reviewed_at: Optional[date] = None


def baa_valid(policy: ProviderPolicy, today: date) -> bool:
    """Signed, referenced and unexpired. A missing expiry counts as expired."""
    return bool(
        policy.baa_signed
        and policy.baa_ref
        and policy.baa_expires is not None
        and policy.baa_expires >= today
    )


def provider_ok_for_phi(policy: ProviderPolicy, data_class: DataClass, today: date) -> bool:
    """True only with a valid BAA whose allowed max class covers the requested class."""
    return baa_valid(policy, today) and policy.phi_allowed_max_class >= data_class


@dataclass
class ProviderRegistry:
    policies: Dict[str, ProviderPolicy] = field(default_factory=dict)

    def register(self, policy: ProviderPolicy) -> None:
        self.policies[policy.provider_id] = policy

    def get(self, provider_id: str) -> ProviderPolicy:
        """Unknown providers get the most restrictive default (cloud, no BAA)."""
        return self.policies.get(provider_id) or ProviderPolicy(provider_id=provider_id)
