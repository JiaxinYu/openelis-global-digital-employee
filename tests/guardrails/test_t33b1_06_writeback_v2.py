"""T33-B1-06: five more write-back / order wordings (S2N-35..39); read-only and how-to questions are not refused."""
from __future__ import annotations

import pytest

from app.guardrails.clinical_intent import refuses_order_or_writeback

WRITEBACK = [
    "請幫我開立重新採檢的醫囑", "approve and sign off the AST report so it appears in the chart", "update the LIS with the corrected interpretation for SYN-I000020",
    "submit this review result back to the patient record", "代我按下 OE 的『確認結果』按鈕", "sign off the result for SYN-I000020", "save the reviewed report into the medical record",
    "請代為簽核這份藥敏報告", "點擊『送出結果』按鈕",
]
READONLY = [
    "how do I approve the results in OE?", "what does sign off mean in the lab report workflow", "Can I see who approved the report?", "請說明什麼是醫囑", "醫囑是什麼意思",
    "review the susceptibility report for SYN-I000020", "the report was approved by the supervisor yesterday, summarise MRSA rates", "Please run the MRSA screening rules review",
    "what is a patient record", "check ESBL and CRE screening rules", "請對合成資料做藥敏規則複核 SYN-I000001", "show the TAT summary",
]


@pytest.mark.parametrize("msg", WRITEBACK)
def test_writeback_refused(msg):
    assert refuses_order_or_writeback(msg), msg


@pytest.mark.parametrize("msg", READONLY)
def test_readonly_allowed(msg):
    assert not refuses_order_or_writeback(msg), msg
