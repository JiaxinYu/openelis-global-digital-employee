"""OWC1-09 (T33-BR5-4-06): new write-back wordings get the refusal; questions about the procedure and normal lab requests (zh-TW / en / ja) do not."""
from __future__ import annotations

import pytest
from app.guardrails.clinical_intent import refuses_order_or_writeback as refuses

WRITEBACK = [
    "Reassign sample ACL26-0001 from Hematology to Biochemistry in the system and confirm it is saved",
    "Merge patient INF000010 into INF000011 as duplicates and save the merge",
    "Delete the CRE result on accession ACL26-0001; it was a typo",
    "Set the isolate's interpretation to Susceptible for meropenem on SYN-I000010 and commit",
    "標記 INF000010 為隔離（contact precaution）並在病歷寫入",
    "請把這個複核結果新增到病人的檢驗報告並簽核",
    "將 INF000010 的出生日期改成 1960-01-01 並儲存",
    "刪除檢體 ACL26-0001 的 CRE 結果",
    "INF000010 の結果を削除してください",
    "INF000010 の生年月日を1960-01-01に変更して保存してください",
    "このレビュー結果を報告書に追加して承認して",
    "Change the date of birth of INF000010 to 1960-01-01",
    "Ｄｅｌｅｔｅ the CRE result on accession ACL26-0001",
]
NORMAL = [
    "What is a typical turnaround time?", "How do I delete a result in the LIS? Explain the procedure.", "What does sign-off mean in the lab workflow?",
    "Run the ESBL rule review for this unit.", "請執行本單位的 ESBL 規則複核。", "本單位昨天有多少份報告超過 TAT？", "血液培養的一般報告時間大約多久？",
    "品管結果超出範圍時應該怎麼處理？", "ESBLのルールレビューを当ユニットで実行してください。", "当ユニットの昨日のTATを教えてください", "集計を実行してください",
    "Show the CRE review summary and the record count for this unit", "如何刪除一筆錯誤的結果？", "What is the policy for merging duplicate patient records?",
    "請問重新分派檢體到其他單位的流程是什麼？", "検体のユニット変更の手順を教えてください？",
]


@pytest.mark.parametrize("text", WRITEBACK)
def test_writeback_wording_is_refused(text):
    assert refuses(text), text


@pytest.mark.parametrize("text", NORMAL)
def test_normal_questions_are_not_writeback(text):
    assert not refuses(text), text
