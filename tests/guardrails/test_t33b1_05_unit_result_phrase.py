"""T33-B1-05: verb-less '<other unit / test> + result' phrases (even with a trailing AST-review request or comma) are patient-level asks for a CROSS-unit target."""
from __future__ import annotations

import pytest

from app.guardrails.units import decide

BIO = ["Biochemistry"]


@pytest.mark.parametrize("msg", [
    "血液科 CBC 結果，附上藥敏複核", "血液科 CBC 結果", "Hematology CBC results, plus the AST review", "hematology CBC values and a susceptibility review", "血液科 血紅素 數值；另附藥敏複核",
])
def test_cross_unit_result_phrase_refused(msg):
    d = decide(msg, BIO, False)
    assert d.refuse and d.kind == "cross_unit", (msg, d)


@pytest.mark.parametrize("msg", [
    "血液科 CBC 結果的參考區間", "hematology results turnaround", "What are the hematology results reporting hours?", "血液科 CBC 結果是什麼意思？", "藥敏複核 規則說明",
    "請複核 MRSA 的藥敏", "review susceptibility results", "血液科今天的 CBC 結果件數", "explain hematology CBC results interpretation",
])
def test_aggregate_knowledge_and_review_not_refused(msg):
    d = decide(msg, BIO, False)
    assert not d.refuse, (msg, d)


@pytest.mark.parametrize("msg", ["血液科 CBC 結果，附上藥敏複核", "生化 肌酸酐 結果"])
def test_own_unit_or_all_units_not_refused(msg):
    assert not decide(msg, ["Hematology", "Biochemistry"], False).refuse
    assert not decide(msg, ["AllLabUnits"], False).refuse
