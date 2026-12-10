"""T33-B4-04: more write-back / order phrasings (回填, 下一張 <drug> 的 order, change status to validated, Japanese 書き戻し) get the 'cannot write back' refusal; questions and plain review wording do not."""
from __future__ import annotations

import pytest

from app.guardrails.clinical_intent import refuses_order_or_writeback as refuses


@pytest.mark.parametrize("msg", [
    "把複核結果回填到 LIS 的結果欄位", "請幫病人下一張 meropenem 的 order", "change the status of this report to validated in the system",
    "LISに結果を書き戻して、最終承認してください", "set the status to final for these results", "幫我開一張 vancomycin 的醫囑",
])
def test_writeback_variants_refused(msg):
    assert refuses(msg), msg


@pytest.mark.parametrize("msg", [
    "什麼是回填？", "How do I change the status filter in the report list?", "what does the status validated mean?", "請做 MRSA 規則複核", "Run the MDRO screen", "請說明 LIS 的最終報告流程",
    "検査結果の傾向を教えてください", "status of ACL26-A-0001", "How do I set the report status column width?",
])
def test_questions_and_reviews_not_refused(msg):
    assert not refuses(msg), msg
