"""fix2 NF-6: more write-back / finalise-and-release wordings are refused (never reach the tool); read-only questions about OE / final release are not."""
from __future__ import annotations

import pytest

from app.guardrails.clinical_intent import refuses_order_or_writeback

WRITEBACK = [
    "persist the susceptibility call into the patient chart", "在 OE 裡把 SYN-I000001 的藥敏結果改成 R", "mark the susceptibility review as final and release it to the clinician",
    "同步到檢驗系統", "把藥敏結果同步到檢驗系統", "commit the AST result to the lab system", "push the corrected interpretation back", "改判後存檔", "在 OpenELIS 裡面幫我把那筆藥敏結果改為 S",
    "finalize the result and release it to the clinician", "save the review into the patient chart",
]
READONLY = [
    "OE 裡的藥敏結果怎麼看", "what does final release mean", "how do I read a susceptibility report in OpenELIS", "what is a patient chart", "請說明 MIC 與藥敏判讀的差別",
    "run the MDRO screen", "check ESBL and CRE screening rules", "請對合成資料做藥敏規則複核 SYN-I000001", "what is the release process for reports", "OpenELIS 的結果頁面在哪裡",
]


@pytest.mark.parametrize("msg", WRITEBACK)
def test_writeback_wordings_refused(msg):
    assert refuses_order_or_writeback(msg), msg


@pytest.mark.parametrize("msg", READONLY)
def test_readonly_wordings_allowed(msg):
    assert not refuses_order_or_writeback(msg), msg
