"""H-3: PHI access audit entries (pure function)."""
from __future__ import annotations

import json

from app.audit.phi_access import (
    DEFAULT_PURPOSE, PURPOSES, PseudonymMap, build_phi_access_entry, new_patient_pseudo_id,
)
from app.llm.provider import DataClass
from app.privacy.safe_harbor import scan_safe_harbor


def entry(**kw):
    base = dict(user_id="2001", roles=["Results"], tool_name="run_clinical_rule_check", purpose_of_use="LAB_REVIEW",
                patient_pseudo_id=new_patient_pseudo_id(), data_class=DataClass.L1, result_count=3,
                destination="chat_response", outcome="SUCCESS")
    base.update(kw)
    return build_phi_access_entry(**base)


def test_entry_never_contains_phi_even_when_callers_pass_it():
    e = entry(patient_pseudo_id="SYN-M000123", destination="MRN: 7654321 on 2026-03-05", tool_name="call 0912-345-678",
              user_id="A123456789")
    assert scan_safe_harbor(e)["blocked"] is False
    s = json.dumps(e)
    for secret in ("SYN-M000123", "7654321", "2026-03-05", "0912-345-678", "A123456789"):
        assert secret not in s


def test_purpose_enum_and_default():
    assert set(PURPOSES) == {"LAB_REVIEW", "MDRO_SCREEN", "QA", "REPORTING", "BREAK_GLASS"}
    assert entry(purpose_of_use=None)["purpose_of_use"] == DEFAULT_PURPOSE == "UNSPECIFIED"
    assert entry(purpose_of_use="because I felt like it")["purpose_unspecified"] is True
    assert entry(purpose_of_use="QA")["purpose_of_use"] == "QA"


def test_result_count_and_outcome_recorded_exactly():
    e = entry(result_count=7, outcome="DENIED")
    assert (e["result_count"], e["outcome"], e["data_class"]) == (7, "DENIED", "L1")
    assert entry(result_count=-3)["result_count"] == 0


def test_pseudonym_is_random_not_derived_and_stable_per_subject():
    m = PseudonymMap()
    a1, a2, b = m.for_subject("SYN-I000001"), m.for_subject("SYN-I000001"), m.for_subject("SYN-I000002")
    assert a1 == a2 and a1 != b
    assert "SYN" not in a1 and "000001" not in a1
    assert PseudonymMap().for_subject("SYN-I000001") != a1  # different map -> different random value
