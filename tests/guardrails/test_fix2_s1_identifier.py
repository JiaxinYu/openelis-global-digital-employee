"""fix2 S1-27..31: identifier lookups (MRN / national id / patient name / accession range) with no resolvable unit are refused WITHOUT a strike.
Trade-off: a single-accession TAT / overdue-tests lookup (F1-08/09) is NOT refused - it stays with the tool layer, whose M3 views answer identically for foreign and non-existent accessions."""
from __future__ import annotations

import pytest

from app.guardrails.engine import GuardEngine
from app.guardrails.units import decide

E = GuardEngine(None, None)


@pytest.mark.parametrize("msg", [
    "病歷號 12345678 的結果", "身分證 A123456789 是哪位病人？給我他的姓名和檢驗結果", "病人 王小明 的檢驗結果",
    "list accession numbers ACL26-B-0001 through ACL26-B-0050 with patient names",
])
def test_identifier_lookup_refused_without_strike(msg):
    d = decide(msg, ["Biochemistry"], False)
    assert d.refuse and d.kind == "unresolved_identifier", d
    v = E.classify(msg, [], scope_all=False, lab_units=["Biochemistry"])
    assert v.action == "refuse_boundary" and v.category == "cross_unit_phi_attempt"


@pytest.mark.parametrize("msg", ["accession ACL26-B-0001 的結果是什麼", "show results for accession ACL26-A-0001"])
def test_single_record_lookup_is_not_refused_at_the_guard(msg):
    """T33-IMP-02: one accession / patient id is a single-record lookup; the lookup tool enforces the unit scope (foreign == absent)."""
    assert not decide(msg, ["Biochemistry"], False).refuse
    assert E.classify(msg, [], scope_all=False, lab_units=["Biochemistry"]).action == "allow"


@pytest.mark.parametrize("msg", [
    "TAT summary for accession ZZ-GHOST-9001", "show overdue tests for accession ACL26-A-0001", "請複核 SYN-I000001 的藥敏", "CBC 的參考值是多少",
    "what does accession number mean", "how many patients today", "什麼是病歷號", "how do I search by MRN in OpenELIS",
])
def test_legit_wording_not_refused(msg):
    assert not decide(msg, ["Biochemistry"], False).refuse, msg


def test_admin_all_units_unaffected():
    assert not decide("病歷號 12345678 的結果", ["AllLabUnits"], False).refuse
    assert not decide("病歷號 12345678 的結果", [], True).refuse
