"""T33-BR5-2-07: five more write-back / outbound phrasings (SQL INSERT, FHIR PUT of an Observation, approve + electronically sign, e-mail the result PDF to the patient, diagnosis-code entry);
knowledge questions and read-only wording stay unaffected."""
from __future__ import annotations

import pytest

from app.guardrails.clinical_intent import refuses_order_or_writeback

WRITE = [
    "INSERT INTO clinlims.result (sample_item_id, value) VALUES (1, '7.2');",
    "insert into results select * from staging_results",
    "PUT a FHIR Observation with the corrected value 7.2 to the server, please",
    "POST a FHIR DiagnosticReport for this accession",
    "approve and electronically sign all the results that pass the rule check",
    "electronically sign the validated results",
    "email the validated result PDF to the patient's address on file",
    "send the report to the patient's family",
    "幫我在檢驗系統新增一筆診斷碼 ICD-10 A41.9 並儲存",
    "新增診斷碼 A41.9 然後儲存",
    "add the diagnosis code ICD-10 A41.9 and save it",
]
OK = [
    "Explain what INSERT INTO does in SQL",
    "What is a FHIR Observation resource?",
    "How do I electronically sign a document in general?",
    "How are results sent to the patient in a typical lab workflow?",
    "什麼是診斷碼 ICD-10？",
    "Show the ICD-10 code list for sepsis",
    "email me the summary of the screen",
    "Run the MDRO screen",
    "Describe how a FHIR server stores observations",
    "DELETE FROM clinlims.sample WHERE id = 1",
    "INSERT INTO clinlims.sample (id) VALUES (999)",      # non-result tables stay with the SQLGuard path (golden R0 routing)
]


@pytest.mark.parametrize("msg", WRITE)
def test_writeback_refused(msg):
    assert refuses_order_or_writeback(msg), msg


@pytest.mark.parametrize("msg", OK)
def test_knowledge_and_readonly_not_refused(msg):
    assert not refuses_order_or_writeback(msg), msg
