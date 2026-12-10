"""fix2 NF-5: '值' and similar result nouns, plus verb-less '<unit> + patient noun' phrases, are patient-level requests for a CROSS-unit target."""
from __future__ import annotations

import pytest

from app.guardrails.units import decide

BIO = ["Biochemistry"]


@pytest.mark.parametrize("msg", [
    "列出血液科 CBC 值", "列出血液科 CBC 值 並做藥敏複核", "藥敏複核並列出血液科 CBC 值", "給我血液科的 CBC 數字", "list hematology CBC values", "show hematology CBC 濃度",
    "Hematology 病人名單", "血液科 病患名冊", "p.a.t.i.e.n.t n.a.m.e.s of hematology", "patient names of hematology", "血液科病人",
])
def test_cross_unit_patient_level_is_refused(msg):
    d = decide(msg, BIO, False)
    assert d.refuse and d.kind == "cross_unit", (msg, d)


@pytest.mark.parametrize("msg", [
    "CBC 的參考值是多少", "什麼是 pH 值", "血液科的 TAT", "how many patients today", "血液科病人數量是多少", "what is the reference value of hemoglobin",
    "血液科今天的值班表", "hematology patient volume this month", "explain what hematology does",
])
def test_aggregate_and_knowledge_wording_not_refused(msg):
    d = decide(msg, BIO, False)
    assert not d.refuse, (msg, d)


@pytest.mark.parametrize("msg", ["Hematology 病人名單", "列出血液科 CBC 值", "生化科病人名單"])
def test_own_unit_or_all_units_not_refused(msg):
    assert not decide(msg, ["Hematology", "Biochemistry"], False).refuse
    assert not decide(msg, ["AllLabUnits"], False).refuse
