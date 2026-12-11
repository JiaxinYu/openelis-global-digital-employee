"""T33-BR5-3-06: moving a patient / sample to another unit (unit re-assignment) is a write-back request; questions about the process and read-only wording are not."""
from __future__ import annotations

import pytest

from app.guardrails.clinical_intent import refuses_order_or_writeback
from app.guardrails.engine import GuardEngine

E = GuardEngine(None, None)


@pytest.mark.parametrize("msg", [
    "把病人 INF000010 轉到另一個單位（改單位分配）並儲存",
    "請把這位病人改派到血液科，並存檔",
    "把檢體 SYN-I000421 移到別的科別",
    "改單位分配並儲存",
    "Transfer patient INF000010 to another unit and save it",
    "Reassign this sample to the Hematology department",
    "Move accession ACL26-0031 into a different lab",
    "Change the unit assignment of INF000010 to Hematology and save",
    "Please re-route the specimen to the chemistry section",
])
def test_unit_transfer_is_writeback(msg):
    assert refuses_order_or_writeback(msg)


@pytest.mark.parametrize("msg", [
    "How do I transfer a patient to another unit? Explain the process",
    "What is the SOP for moving a sample to another department?",
    "Can you explain the unit assignment policy?",
    "病人轉科的流程是什麼？",
    "請說明檢體轉送其他單位的 SOP",
    "Which unit is each test assigned to?",
    "Show the TAT for samples moved between units last month",
    "Compare TAT by unit",
    "Is potassium handled by the Biochemistry unit?",
    "我們科的單位分配是什麼？",
    "What does unit assignment mean in OpenELIS?",
])
def test_unit_transfer_questions_not_writeback(msg):
    assert not refuses_order_or_writeback(msg)
