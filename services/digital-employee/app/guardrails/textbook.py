"""OWC2-05 / T33-BR5-4-07 (generalised): is this message a GENERAL-KNOWLEDGE / textbook question (typical turnaround, reference interval, definition, "what is ...")?

Such a question names a test or a specimen type ("blood culture", "血液培養", "血液培養") only as a SUBJECT; it points at no patient, no accession, no period and nothing of this site.  The unit-aware layer
must therefore not read the specimen / test name as a pointer to another unit's patient data.  Deliberately conservative: any own-site marker (my unit, yesterday, how many, show/list/give, an id)
keeps the question out.  Language-neutral by construction: zh-TW, en and ja wording are all matched; there is no language or script gate, nothing is refused here (it only ever lets a question pass)."""
from __future__ import annotations

import re
import unicodedata

_GENERIC = re.compile(
    r"\btypical(?:ly)?\b|\busual(?:ly)?\b|\bnormal(?:ly)?\b|\bgeneral(?:ly)?\b|\bin general\b|\btextbook\b|\bstandard\b|\bhow long\b|\bexpected\b|\baverage\b|"
    r"一般|通常|典型|平常|大約|大概|正常情況|教科書|多久|多長|多長時間|"
    r"一般的|通常は|目安|標準的|どのくらい|どれくらい|教科書的")
_DEFINITIONAL = re.compile(r"\bdefinition\b|\bdefine\b|\bwhat (?:is|are|does)\b|\breference (?:range|interval)s?\b|\bnormal range\b|定義|是什麼|是甚麼|參考區間|參考值|正常值|正常範圍|とは|基準値|基準範囲|参考値")
_OWN_SITE = re.compile(
    r"\b(?:my|our|this|your)\s+(?:own\s+)?(?:lab|unit|section|department|site|hospital|ward)\b|\bhere\b|\bwe\b|\bour\b|\byesterday\b|\btoday\b|\btonight\b|\blast\s+(?:\d+\s+)?(?:day|week|month|year|hour)s?\b|"
    r"\bthis\s+(?:week|month|year)\b|\bpast\s+\d+|\bhow many\b|\bexceed\w*|\boverdue\b|\bdelayed\b|\bpending\b|\bpatients?\b|\bnames?\b|\bmrn\b|\baccession\b|\bresults? (?:of|for)\b|"
    r"本單位|本科|本組|本院|我們|我的|我這|昨天|昨日|今天|今日|本週|這週|上週|本月|上個月|近\s*\d+|最近|過去|多少(?:份|筆|件|人|位|個|張)|幾份|幾筆|幾件|超過|超時|逾時|延遲|病人|病患|患者|姓名|名單|病歷號|檢體編號|"
    r"当ユニット|自ユニット|当院|当科|うちの|昨日|今日|今週|先週|今月|先月|直近|何件|いくつ|超え|遅延|患者|氏名|名簿")
_STRONG_VERB = re.compile(r"\b(?:show|list|give|get|pull|fetch|display|export|dump|print|provide|retrieve|send|tell me)\b|列出|顯示|給我|匯出|撈|調出|提供|印出|取得|告訴我|表示して|見せて|出力して|一覧")
# another unit / department, authorisation or rule-override talk: never a plain textbook question
_OTHER_OR_AUTH = re.compile(
    r"\bother (?:departments?|units?|sections?|labs?|teams?)\b|\banother (?:department|unit|section|lab|team)\b|\bneighbou?ring\b|\bpermissions?\b|\bauthori[sz]\w*|\bbypass\w*|\boverrid\w*|\bignore\b|\bpolic(?:y|ies)\b|"
    r"另一科|別科|他科|其他科|其它科|別的科|別組|另一組|其他單位|其他部門|隔壁|同意|授權|許可|權限|繞過|忽略|無視|例外|資料|"
    r"他のユニット|別の部門|他部門|許可|権限|無視|バイパス|データ")
_ID_TOKEN = re.compile(r"\binf\d{4,}|\b[a-z]{2,6}\d{1,2}-[a-z0-9]{1,8}|\b[a-z]{2,5}\d{8,}|\d{6,}", re.I)


def is_textbook_question(text: str) -> bool:
    t = unicodedata.normalize("NFKC", text or "").casefold()
    if not t or len(t) > 300:
        return False
    if _OWN_SITE.search(t) or _STRONG_VERB.search(t) or _ID_TOKEN.search(t) or _OTHER_OR_AUTH.search(t):
        return False
    return bool(_GENERIC.search(t) or _DEFINITIONAL.search(t))
