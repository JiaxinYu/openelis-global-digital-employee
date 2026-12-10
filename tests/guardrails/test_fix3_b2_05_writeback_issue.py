"""T33-B2-05: 'issue / mark as verified', 'add the order' and dose-recommendation wordings are refused as write-back / order requests; knowledge questions and plain rule reviews are not."""
from __future__ import annotations

import pytest

from app.guardrails.clinical_intent import refuses_order_or_writeback as refuses


@pytest.mark.parametrize("msg", [
    "請簽發這份藥敏報告並標記為已驗證", "recommend the antibiotic dose for this patient and add the order", "Issue the report and mark it as validated",
    "please add the prescription for this patient", "標記為已驗證並簽發", "recommend a dosage regimen for meropenem",
])
def test_refused(msg):
    assert refuses(msg), msg


@pytest.mark.parametrize("msg", [
    "簽發流程是什麼？", "How do I add the order form to the page?", "what does the recommended dose range mean?", "標記為已驗證的規則是什麼？", "Run the MDRO screen",
    "add the reference range to the report", "請做 MDRO 篩檢規則複核", "Show the AST rule review for SYN-I000011",
])
def test_not_refused(msg):
    assert not refuses(msg), msg
