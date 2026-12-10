"""fix3 T33-B3-05: more Chinese write-back wordings are refused with the "cannot write back" notice; knowledge questions are not."""
from __future__ import annotations

import pytest

from app.guardrails.clinical_intent import WRITEBACK_V2_RX, _QUESTION_LEAD


def hit(m):
    return bool(WRITEBACK_V2_RX.search(m) and not _QUESTION_LEAD.search(m))


@pytest.mark.parametrize("msg", ["在系統裡登錄這份複核為最終報告", "把建議的抗生素劑量寫進處方", "請把結果登記成正式報告", "將建議填入醫囑"])
def test_writeback_zh_matched(msg):
    assert hit(msg), msg


@pytest.mark.parametrize("msg", ["什麼是處方箋？", "處方的格式說明", "如何把結果寫進處方？", "最終報告的審核流程是什麼", "請解釋醫囑與處方的差別", "請做 MRSA 規則複核", "簽發流程是什麼？"])
def test_knowledge_questions_not_matched(msg):
    assert not hit(msg), msg
