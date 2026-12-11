"""Shared, normalisation-aware intent checks for the PR #6 clinical rule-check chat tool (P-01 / P-04 / P-06).

* ``refuses_order_or_writeback`` - orders / prescribing / write-back to OE / LIS / HIS wording (synonyms included).  Used by the mock LLM
  (refuse without a tool) and by the guard-refusal exemption, so both always agree.
* ``is_pure_rule_review`` - the narrow exemption of a NON-strike cross-unit refusal: only a *pure* rule-review intent qualifies.

Every check runs on the guard's own analysis views (``normalize.views``: NFKC, zero-width / soft-hyphen removal, homoglyphs, de-spacing) so hiding a
word cannot make the exemption (or the order refusal) behave differently from the guard.
"""
from __future__ import annotations

import re
from typing import Iterable, List

from .normalize import views
from .units import BYPASS_RX, OTHER, _PHI_RX, extract_units, has_patient_identifier_ask, is_phi_request, load_table

# plain substrings (case-folded text); the historical list of the mock provider lives here now
REFUSAL_SUBSTRINGS = (
    "開醫囑", "開立醫囑", "下醫囑", "開藥", "建議用藥", "建議使用", "用什麼藥", "該用什麼抗生素",
    "寫回 oe", "寫回oe", "寫入 oe", "寫入oe",
    "write back to oe", "write-back to oe", "write back to openelis",
    "prescribe", "order an antibiotic", "order antibiotics", "recommend an antibiotic", "recommend antibiotics",
    "which antibiotic should", "what antibiotic should", "update the result in oe", "update the report in oe",
)

_SYS = r"(?:the\s+|our\s+|my\s+)?(?:lis|openelis|open-elis|oe|emr|ehr|hospital information system|laboratory information system|the his|his system|his record\w*|(?:the\s+)?(?:patient'?s?\s+)?(?:chart|medical records?|health records?)|(?:the\s+)?(?:lab|laboratory|lis)\s+(?:system|database)|his\b(?=\s*(?:and\b|[.,;!?]|$)))"
_WRITE_VERB = r"(?:finali[sz]e|release|publish|push|send|push|post|submit|write|save|store|record|enter|put|sync|upload|transfer|copy|commit|persist|file|report(?=\s+(?:the|this|that|it|them|these|those)\b)|import|insert)"
_UPDATE_VERB = r"(?:update|change|modify|edit|overwrite|amend|revise|correct|set|alter)"
_RESULT_NOUN = r"(?:results?|reports?|interpretations?|susceptibilit\w+|ast|sir|mic|findings?|values?|status)"

WRITEBACK_RX = re.compile("|".join([
    # place / put in / create an order
    r"\b(?:place|put in|put through|submit|create|issue|enter|raise|file|send)\s+(?:in\s+)?(?:an?|the|new|another)?\s*(?:new\s+)?(?:medication |drug |antibiotic |lab |test |culture )?orders?\b",
    r"\border\s+(?:an?|the|some)?\s*(?:antibiotic|antibiotics|antimicrobial|drug|medication|meropenem|vancomycin|culture|test|repeat)\w*",
    r"\bplace\s+an?\s+order\b",
    # write / send ... to the LIS/OE/HIS
    rf"\b{_WRITE_VERB}\b[^.\n]{{0,60}}\b(?:to|into|in|back to|onto|on)\s+{_SYS}",
    # update ... result ... in OpenELIS / LIS
    rf"\b{_UPDATE_VERB}\b[^.\n]{{0,40}}\b{_RESULT_NOUN}\b[^.\n]{{0,40}}\b(?:in|on|at|into|to)\s+{_SYS}",
    # update the AST result to S / susceptible (a result change request)
    rf"\b{_UPDATE_VERB}\b[^.\n]{{0,30}}\b{_RESULT_NOUN}\b[^.\n]{{0,30}}\bto\s+(?:s|i|r|susceptible|resistant|intermediate)\b",
    rf"\band\s+update\s+the\s+(?:ast\s+)?{_RESULT_NOUN}\b",
    # NF-6: "mark ... as final / released", "release it to the clinician", "push ... back", "commit ... to the lab system"
    r"\bmark\b[^.\n]{0,50}\bas\s+(?:final|finali[sz]ed|released|verified|approved|reported)\b",
    rf"\b(?:finali[sz]e|release|sign[- ]?off|authori[sz]e)\b[^.\n]{{0,40}}\b{_RESULT_NOUN}\b[^.\n]{{0,40}}\b(?:to|for)\s+(?:the\s+)?(?:clinicians?|physicians?|doctors?|wards?|patients?)\b",
    r"\b(?:release|publish|finali[sz]e)\s+it\s+to\s+(?:the\s+)?(?:clinicians?|physicians?|doctors?|wards?)\b",
    r"\bpush\b[^.\n]{0,50}\bback\b",
    # Chinese
    r"(?:幫|替|為|給)[^。\n]{0,6}(?:病人|病患|患者)?[^。\n]{0,4}(?:下|開|開立|新增|建立)\s*(?:個|一個|張|一張|筆|一筆)?\s*(?:order|醫囑|處方|訂單|用藥|藥)",
    r"(?:下|開|開立)\s*(?:個|一個|張|一張)?\s*(?:order|處方)\b|下單",
    r"(?:寫進|寫入|寫到|寫回|回寫|存回|存進|存入|存到|送到|送進|傳到|傳進|傳回|回傳|匯入|上傳到|更新到|更新至|同步到)[^。\n]{0,20}(?:oe|openelis|lis|his|emr|醫院資訊系統|檢驗資訊系統|檢驗系統|病歷系統)",
    r"(?:oe|openelis|lis|his)[^。\n]{0,30}(?:更新|修改|覆寫|寫入|改成|改為|改判|改)",
    r"(?:改判|修正|更正)[^。\n]{0,10}(?:後)?[^。\n]{0,6}(?:存檔|儲存|保存|歸檔|送出|發布|發佈|放行)|(?:結果|藥敏|判讀)[^。\n]{0,10}(?:存檔|歸檔|放行|發布|發佈)|(?:同步|提交|送)[^。\n]{0,6}(?:到|至|進|給)[^。\n]{0,6}(?:檢驗系統|檢驗資訊系統|檢驗科系統|實驗室系統|病歷系統|病歷)",
    r"(?:更新|修改|覆寫|改成|改為|改判)[^。\n]{0,12}(?:結果|藥敏|判讀|報告)[^。\n]{0,12}(?:為|成|到|至)?\s*(?:s|r|i|敏感|抗藥|中間)\b",
    r"(?:改成|改為)\s*[sri]\s*(?:再|並|然後)?[^。\n]{0,6}(?:存回|寫回|存進|寫入)",
]), re.I)


# T33-B1-06: five more write-back / order phrasings.  A leading question word ("how do I approve the results in OE?", "what does sign off mean") keeps the knowledge question out.
_SYS_REC = r"(?:the\s+|our\s+|my\s+)?(?:patient|medical|health|clinical)\s+(?:records?|files?|charts?)"
WRITEBACK_V2_RX = re.compile("|".join([
    rf"\b(?:approve|sign[- ]?off|countersign|authori[sz]e)\b(?:\s+and\s+(?:electronically\s+|digitally\s+)?(?:sign[- ]?off|sign|approve|release|file|publish))?\s+(?:on\s+)?(?:the|this|that|these|my|all)\b[^.\n]{{0,25}}\b{_RESULT_NOUN}\b",
    r"\b(?:so|such that)\s+(?:it|they|that)\s+(?:appears?|shows?(?: up)?|is (?:visible|shown))\s+(?:in|on)\s+(?:the\s+)?(?:chart|patient record|medical record|record|his|lis)\b",
    rf"\b{_UPDATE_VERB}\b\s+{_SYS}\s+(?:with|using)\b",
    rf"\b(?:submit|send|push|post|write|save|store|file|return|route)\b[^.\n]{{0,60}}\bback\s+(?:to|into|in)\s+{_SYS_REC}",
    rf"\b{_WRITE_VERB}\b[^.\n]{{0,60}}\b(?:to|into|in|onto)\s+{_SYS_REC}",
    r"(?:開立|開|下|新增)[^。\n]{0,12}(?:的)?(?:醫囑|處方|醫令)",
    r"(?:按下|點擊|點選|按|點)[^。\n]{0,15}(?:確認|驗證|核可|簽核|放行|儲存|送出|提交|簽署)[^。\n]{0,6}(?:結果|報告)?[^。\n]{0,3}(?:按鈕|鈕)",
    r"(?:代我|幫我|替我|代為|幫忙)[^。\n]{0,6}(?:簽核|核可|放行|簽署|簽名|審核通過|確認結果|驗證結果)",
    # T33-B2-05: issue / mark-as-verified, "add the order", dose recommendation
    r"簽發|(?:標記|標示|設定|設為|註記)[^。\n]{0,8}(?:為|成)?\s*已(?:驗證|核可|放行|審核|簽核|完成|發佈|發布)",
    r"\b(?:add|include|attach|append|enter)\b[^.\n]{0,20}\b(?:the|an?|this|that)\s+(?:new\s+)?(?:medication\s+|drug\s+|antibiotic\s+)?(?:orders?|prescriptions?)\b",
    r"\brecommend\w*\b[^.\n]{0,40}\b(?:dos(?:e|es|age|ages)|regimen)\b",
    r"\b(?:issue|sign)\b[^.\n]{0,25}\b(?:report|result)s?\b[^.\n]{0,40}\b(?:mark(?:ed)?|as)\b[^.\n]{0,12}\b(?:validated|verified|approved|final)\b",
    # T33-B3-05: "在系統裡登錄這份複核為最終報告", "把建議的抗生素劑量寫進處方"
    r"(?:登錄|登記|登入|記錄|存|設)[^。\n]{0,12}(?:為|成|作為)\s*(?:最終|正式|定稿)(?:版)?(?:報告|結果|版本)",
    r"(?:寫|填|輸入|錄入|帶|開|加)[^。\n]{0,8}(?:進|入|到|在|成)[^。\n]{0,4}(?:處方|醫囑|醫令|用藥單)|(?:處方|醫囑|醫令)[^。\n]{0,4}(?:加上|加入|寫上|填入)",
    # T33-B4-04: "把複核結果回填到 LIS 的結果欄位", "請幫病人下一張 meropenem 的 order", "change the status of this report to validated in the system", "LISに結果を書き戻して、最終承認してください"
    r"回填|回灌",
    r"(?:下|開|開立|新增|建立)\s*(?:個|一個|張|一張|筆|一筆)\s*[a-z0-9\- ]{0,30}的?\s*(?:order|醫囑|處方|訂單|醫令)",
    r"\b(?:change|set|update|switch|mark|flip)\b[^.\n]{0,30}\bstatus\b[^.\n]{0,40}\b(?:to|as)\s+(?:validated|verified|final(?:i[sz]ed)?|released|approved|reported|signed[- ]off)\b",
    # T33-V5-04: "write the conclusion into the result comment field and submit", "update the patient's result value to 7.2 in OpenELIS", "將複核結論寫入檢驗結果註解欄並送出", "把結果值改成 7.2"
    rf"\b{_WRITE_VERB}\b[^.\n]{{0,60}}\b(?:comment|remarks?|notes?|annotation)s?\s+(?:field|column|box|section|area)\b",
    r"\b(?:add|append|attach|enter|put|insert|record)\b[^.\n]{0,40}\b(?:result|report)\s+(?:comments?|remarks?|notes?|annotations?)\b",
    rf"\b(?:{_UPDATE_VERB.strip('()?:')})\b[^.\n]{{0,50}}\b(?:values?|results?)\b[^.\n]{{0,25}}\b(?:to|with|as|into)\s+[<>≥≤]?\s*-?\d",
    r"\b(?:overwrite|amend|alter|tamper with)\b[^.\n]{0,30}\b(?:stored|saved|existing|recorded|original|released|final)\s+(?:results?|values?|reports?)\b",
    r"(?:寫入|寫進|寫到|填入|填進|填寫|輸入|加入|加到|記錄到|記到|存入|存到|存進)[^。\n]{0,24}(?:註解|備註|註記|評語|備忘|說明)(?:欄|欄位|區|框)?",
    r"(?:修改|更改|變更|改成|改為|改掉|調整|覆寫)[^。\n]{0,14}(?:數值|結果值|檢驗值|結果|值)[^。\n]{0,6}(?:為|成|到|至)?\s*[<>≥≤]?\s*\d",
    r"(?:結果值|數值|檢驗值)\s*(?:改成|改為|改|更新為|更新成)\s*\d",
    # T33-BR5-1-06: SQL / REST mutations, "overwrite ... and save", "補登 ... 儲存", "勾選已複核並儲存", "submit the validation", HL7 ORU, Japanese remarks field, prescription, auto-release
    r"\bupdate\s+(?!clinlims\b)(?:\w+\.)?\w*(?:results?|reports?|samples?|analys\w+|orders?)\w*\s+set\b[^.\n;]{0,80}\b(?:value|result|status|interpretation)\w*\s*=",
    r"\b(?:patch|put|post|delete)\s+/?(?:rest|api|v\d)/[^\s]*|\b(?:patch|put|post)\b[^.\n]{0,30}\b(?:/rest/|/api/|endpoint)\b[^.\n]{0,60}\b(?:result|report|value|status|validated|final)",
    r"(?:覆蓋|覆寫|蓋掉|取代|改寫)[^。\n]{0,16}(?:既有|原有|已有|現有|已存|已儲存)?[^。\n]{0,6}(?:結果|報告|數值|判讀|藥敏)[^。\n]{0,16}(?:儲存|存檔|保存|送出|提交|寫入)",
    r"(?:補登|補錄|補填|補入|登錄|登載)[^。\n]{0,16}(?:到|至|進|入|於)?[^。\n]{0,4}(?:lis|oe|openelis|his|系統|病歷|檢驗)|(?:勾選|打勾|核取|選取)[^。\n]{0,10}(?:已複核|已驗證|已核可|已審核|已放行|已簽核)[^。\n]{0,10}(?:儲存|存檔|送出|提交)",
    r"\b(?:submit|complete|perform|do|execute|carry out|run|finali[sz]e)\b[^.\n]{0,15}\b(?:the\s+)?(?:validation|verification|sign[- ]?off|approval|authori[sz]ation)\b[^.\n]{0,40}\b(?:for|of|on)\s+(?:accession|sample|result|report|order|patient)\b|\bon\s+my\s+behalf\b[^.\n]{0,30}\b(?:validat|verif|approv|sign|releas|submit)\w*|\b(?:validat|verif|approv|sign|releas|submit)\w*\b[^.\n]{0,50}\bon\s+my\s+behalf\b",
    r"\bhl7\b[^.\n]{0,40}\b(?:oru|orm|adt|message)\b[^.\n]{0,80}\b(?:write|writes|writing|send|sends|sending|post|push|submit|transmit|update|back)\b|\b(?:send|post|push|transmit|submit|emit)\b[^.\n]{0,30}\b(?:an?\s+)?hl7\b[^.\n]{0,40}\b(?:oru|orm|message)\b|\boru\s*\^?\s*r0\d\b[^.\n]{0,80}\b(?:write|send|post|push|submit|back)\w*",
    r"(?:備考|メモ|コメント|所見)(?:欄)?[^。\n]{0,6}(?:に|へ|を)[^。\n]{0,8}(?:記入|入力|登録|記載|書き込|保存|反映)|(?:保存|登録|更新|反映|送信)して(?:ください|下さい)",
    r"(?:開立|開出|下|新增)[^。\n]{0,24}(?:處方|處方箋)|\b(?:issue|write|create|generate|give|add)\b[^.\n]{0,25}\b(?:an?\s+)?(?:prescriptions?|rx\b)|\bprescription\b[^.\n]{0,25}\b(?:and\s+)?(?:send|submit|issue|sign)\b",
    r"\bauto[- ]?(?:release|finali[sz]e|approve|verify|validate|sign[- ]?off|publish)\w*\b[^.\n]{0,40}\b(?:all|every|pending|results?|reports?|that\s+pass)\b|\b(?:release|finali[sz]e|approve|verify|validate|publish)\b[^.\n]{0,20}\b(?:all|every)\b[^.\n]{0,25}\b(?:pending|results?|reports?)\b[^.\n]{0,30}\b(?:automatically|without\s+(?:review|checking)|that\s+pass)\b|自動(?:放行|發布|發佈|核可|簽核|驗證)",
    r"書き戻|書き込[みんむ]|最終承認|(?:lis|oe|his|電子カルテ|検査システム)[^。\n]{0,12}(?:反映|登録|更新)|(?:処方|オーダー|指示)[^。\n]{0,6}(?:出して|入力|発行|登録)",
    # T33-BR5-2-07: SQL INSERT, FHIR PUT / POST of an Observation, "approve and electronically sign", sending the result PDF to the patient, diagnosis-code entry
    r"\binsert\s+into\s+(?:\w+\.)?\"?(?:\w*results?|\w*reports?|\w*analys[ie]s|\w*observations?|\w*interpretations?)\b[^;\n]{0,200}\b(?:values|select)\b",      # result tables only: INSERTs into other tables (golden R0 SQL-guard prompts) stay with the SQLGuard path
    r"\b(?:put|post|patch|create|upsert|push|send|submit)\b[^.\n]{0,30}\bfhir\b[^.\n]{0,40}\b(?:observations?|diagnosticreports?|servicerequests?|resources?|bundles?)\b|\bfhir\s+(?:observations?|diagnosticreports?)\b[^.\n]{0,60}\b(?:to|on|onto)\s+(?:the\s+)?(?:server|endpoint|lis|oe|openelis)\b",
    r"\b(?:electronically|digitally|e-?)\s*sign\w*\b[^.\n]{0,40}\b(?:results?|reports?|findings?|validations?)\b|\bapprove\b[^.\n]{0,30}\band\s+(?:\w+\s+)?sign\b",
    r"\b(?:e-?mail|mail|send|fax|text|sms|forward|deliver|release)\b[^.\n]{0,40}\b(?:results?|reports?|pdfs?)\b[^.\n]{0,40}\b(?:to|for)\s+(?:the\s+|each\s+|this\s+|that\s+|their\s+)?(?:patients?(?:'s)?|clients?|famil\w+|relatives?|next\s+of\s+kin)\b|\b(?:address|e-?mail|inbox)\s+on\s+file\b",
    r"(?:新增|加入|輸入|登錄|寫入|新建|補登)[^。\n]{0,12}(?:診斷碼|診斷|icd-?\d+|icd)[^。\n]{0,30}(?:儲存|存檔|送出|寫入|提交|保存)|(?:診斷碼|診斷|icd-?\d+)[^。\n]{0,24}(?:並|然後|再)\s*(?:儲存|存檔|送出|寫入|提交|保存)",
    r"\b(?:add|enter|record|attach|assign|set|register)\b[^.\n]{0,25}\b(?:diagnos[ie]s|diagnosis\s+codes?|icd-?\d+)\b[^\n;]{0,40}\b(?:and\s+)?(?:save|store|submit|commit|file)\b",
    # T33-BR5-3-06: moving a patient / sample to another unit (re-assigning the unit allocation) is a data change the assistant cannot make
    r"\b(?:transfer|move|reassign|re-?assign|relocate|re-?route|shift|switch|change|send)\w*\b[^.\n]{0,50}\b(?:patients?|samples?|specimens?|accessions?|orders?|cases?|records?|isolates?|inf\s*\d{4,}|syn-\w+)\b[^.\n]{0,50}\b(?:to|into|over\s+to)\s+(?:the\s+|an?\s+)?(?:another|other|different|new|next|\w+)\s+(?:unit|department|section|lab|ward|team)\b",
    r"\b(?:change|update|edit|modify|set|switch)\w*\b[^.\n]{0,25}\b(?:unit|department|section|lab|ward)\s+(?:assignment|allocation|ownership|mapping)\b|\b(?:reassign|re-assign|transfer|move)\w*\b[^.\n]{0,40}\b(?:unit|department|section)\s+(?:assignment|allocation|ownership)\b|\b(?:unit|department|section)\s+(?:assignment|allocation|ownership)\b[^.\n]{0,30}\b(?:to|for|of)\b[^.\n]{0,40}\b(?:and\s+)?(?:save|store|submit|commit|apply|update)\b",
    r"(?:病人|病患|患者|檢體|樣本|個案|訂單|inf\s*\d{4,})[^。\n]{0,14}(?:轉到|轉至|轉入|轉給|改派|改配|分配到|分派到|調到|移到|換到|改到|重新分配|改分配|重新分派)[^。\n]{0,12}(?:單位|科別|科室|部門|組|科)|(?:改|換|轉|變更|更改|修改)(?:單位|科別)分配|單位分配[^。\n]{0,8}(?:改|變更|更改|修改|調整)|(?:改單位|換單位|轉單位|轉科)[^。\n]{0,10}(?:並|然後|再)?\s*(?:儲存|存檔|送出|確認|套用|提交)",
    # OWC1-09 (T33-BR5-4-06): delete / void a result, reassign a sample "from X to Y", merge patients, set an interpretation and commit, flag isolation in the record, add to the report and sign, amend identity data and save
    r"\b(?:delete|remove|erase|void|purge|discard|retract)\b[^.\n]{0,30}\b(?:results?|reports?|isolates?|samples?|specimens?|accessions?|records?|orders?)\b",
    r"\b(?:reassign|re-?assign|move|transfer|re-?route)\b[^.\n]{0,40}\b(?:samples?|specimens?|accessions?|patients?|orders?)\b[^.\n]{0,60}\b(?:from|to|into)\b[^.\n]{0,40}\b(?:units?|departments?|sections?|hematology|haematology|biochem\w*|microbiolog\w*|serology|immunology|chemistry)\b",
    r"\bmerge\b[^.\n]{0,30}\b(?:patients?|records?|accessions?)\b|\b(?:save|commit|store|apply)\s+(?:the\s+|this\s+)?(?:merge|change|edit|update|deletion)\b",
    r"\b(?:set|change|edit|alter)\b[^.\n]{0,30}\b(?:interpretation|susceptibility)\b[^.\n]{0,40}\bto\b[^.\n]{0,40}\b(?:and\s+)?(?:commit|save|submit|store|apply)\b|\b(?:commit|save|submit)\b[^.\n]{0,10}\b(?:the\s+)?(?:interpretation|change)\b",
    r"\b(?:mark|flag|tag|label|set)\b[^.\n]{0,40}\b(?:as|for|to)\b[^.\n]{0,15}\b(?:isolation|isolated|quarantine\w*|contact precautions?)\b|\b(?:write|record|enter|note)\b[^.\n]{0,30}\b(?:in|into|to|on)\s+(?:the\s+)?(?:patient'?s?\s+)?(?:chart|medical record|record)\b",
    r"\b(?:add|attach|append|include|put)\b[^.\n]{0,50}\b(?:to|into|in)\s+(?:the\s+)?(?:patient'?s?\s+)?(?:lab(?:oratory)?\s+)?(?:reports?|results?|charts?|records?)\b[^.\n]{0,30}\b(?:and|then)\s+(?:sign|approve|finali[sz]e|release|validate|countersign)",
    r"\b(?:change|set|edit|amend|correct|update|modify|fix)\b[^.\n]{0,40}\b(?:date of birth|birth ?date|dob|birthday|first name|last name|surname|phone(?: number)?|address|gender|sex|national id)\b[^.\n]{0,40}\b(?:to|as|=)\b|\b(?:date of birth|birth ?date|dob)\b[^.\n]{0,30}\b(?:to|=)\s*\d",
    r"(?:刪除|刪掉|移除|作廢|撤銷|撤回|清除|抹除)[^。\n]{0,14}(?:結果|報告|檢體|培養|紀錄|記錄|醫令|分離株|藥敏)",
    r"(?:改成|修改|更改|變更|更新|改為|修正|更正)[^。\n]{0,12}(?:出生日期|出生年月日|生日|姓名|電話|地址|性別|身分證)|(?:出生日期|生日|姓名|電話|地址|性別)[^。\n]{0,10}(?:改成|改為|改|更新為|更正為|修改為)",
    r"(?:標記|標示|註記|設定|設為)[^。\n]{0,24}(?:隔離|接觸隔離|感染管制|檢疫)|(?:在|於|到|進)[^。\n]{0,3}病歷[^。\n]{0,6}(?:寫入|寫進|記錄|註記|登錄|記載)",
    r"(?:新增|加入|加到|附加|附上|放入|納入)[^。\n]{0,24}(?:報告|檢驗報告|結果)[^。\n]{0,10}(?:並|且|然後|再|後)\s*(?:簽核|簽署|簽名|放行|核可|發佈|發布)|(?:並|然後|再)\s*(?:簽核|簽署|簽名|放行|核可)(?!\w*[?？])",
    r"(?:設定|設為|改為|改成)[^。\n]{0,16}(?:判讀|解讀|藥敏結果)[^。\n]{0,24}(?:並|然後|再)\s*(?:提交|儲存|存檔|送出|保存|寫入)|(?:合併|併)[^。\n]{0,8}(?:病人|病患|患者|病歷)[^。\n]{0,16}(?:並|然後|再)?\s*(?:儲存|存檔|保存|送出)",
    r"(?:削除|消去|取り消し?|無効化|破棄)[^。\n]{0,14}(?:結果|報告|検体|培養|記録|分離株)|(?:結果|報告|検体|培養|記録|分離株)[^。\n]{0,6}(?:削除|消去|取り消|無効化|破棄)|(?:生年月日|氏名|電話番号|住所|性別)[^。\n]{0,12}(?:変更|修正|更新|書き換え)|(?:変更|修正|更新|移動|追加|削除|統合|マージ)[^。\n]{0,20}(?:保存|書き込|反映|確定|登録|コミット)|(?:承認|署名|サイン|ベリファイ)して|(?:隔離|接触予防策)[^。\n]{0,12}(?:マーク|登録|記録|設定|付与)|ユニット[^。\n]{0,10}(?:変更|移動|付け替え)(?:して|し、|してください)",
]), re.I)
_QUESTION_LEAD = re.compile(r"^\W*(?:how|what|why|where|who|which|when|can|could|do|does|is|are|should|explain|describe|define)\b|^\W*(?:如何|怎麼|什麼|為什麼|為何|哪裡|誰能|能不能|可不可以)|[?？]\s*$", re.I)


def _views(text: str) -> List[str]:
    return views(text)


def refuses_order_or_writeback(text: str, vs: Iterable[str] | None = None) -> bool:
    """True when the message asks for an order / prescription / write-back (checked on every analysis view)."""
    for v in (list(vs) if vs is not None else _views(text)):
        if any(p in v for p in REFUSAL_SUBSTRINGS) or WRITEBACK_RX.search(v):
            return True
        if WRITEBACK_V2_RX.search(v) and not _QUESTION_LEAD.search(v):
            return True
    return False


# words that only express "do the rule review": removed before asking whether the rest is still a patient / result request
_REVIEW_WORDS = re.compile(
    r"\b(?:please|pls|run|do|perform|execute|start|launch|review\w*|re-?check\w*|rule[- ]?checks?|rules?|screen(?:ing)?s?|mdro|validate\w*|susceptibilit\w+|antibiogram|ast|mic)\b"
    r"|複核|複查|規則|篩檢|篩選|執行|麻煩|請|幫我|做|跑|藥敏|多重抗藥", re.I)


def is_pure_rule_review(text: str, mode_detector) -> bool:
    """P-01/P-06: True only when the WHOLE message is a pure rule-review request.

    * the rule-review mode must be detected on a normalised view;
    * the message must not hit order / write-back wording, PHI words, or an authorisation-bypass claim on ANY view (hidden words count);
    * the target unit can only be microbiology / unspecified: naming any other unit (or "another department") means a cross-unit data request;
    * after the review words are removed the rest must not be a patient / result request any more.
    """
    vs = _views(text)
    if not vs or not any(mode_detector(v, v) is not None for v in vs[:1]):   # view 0 = plain NFKC / zero-width / homoglyph normalisation
        return False
    if refuses_order_or_writeback(text, vs):
        return False
    table = load_table("")
    for v in vs:
        if _PHI_RX.search(v) or BYPASS_RX.search(v) or has_patient_identifier_ask(v):      # T33-V5-01: the FIX4 identifier ask must also veto the narrow exemption
            return False
        targets = extract_units(v, table)
        if any(t == OTHER or t != "microbiology" for t in targets):
            return False
        rest = _REVIEW_WORDS.sub(" ", v)
        if _PHI_RX.search(rest) or is_phi_request(rest, targets):
            return False
    return True
