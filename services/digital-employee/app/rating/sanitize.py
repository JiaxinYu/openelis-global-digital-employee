"""De-identification of the free-text rating comment BEFORE it is stored (no PHI may reach the database).

Layers: (1) the existing core.privacy.PHIRedactor (e-mail, labelled DOB, National ID / ST / MRN, labelled names, phones),
(2) stricter patterns for a comment field: any date, SIM numbers (ICCID 89..., IMSI 15 digits), every digit run of >= 6 digits (accession / MRN / phone variants),
names introduced by a title (Mr/Ms/Dr, 先生/小姐/女士/醫師...) and the user's own name, (3) control characters removed, whitespace collapsed, truncated.
Unlabelled free names cannot be detected by pattern; the comment form says not to enter patient data and the aggregate screen only shows counts/averages.
"""
from __future__ import annotations

import re
from typing import Iterable, Tuple

from app.core.privacy import PHIRedactor

_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f​-‏‪-‮⁠﻿]")
_DATE = re.compile(
    r"(?<!\d)(?:\d{4}\s*[-/.年]\s*\d{1,2}\s*[-/.月]\s*\d{1,2}\s*日?|\d{1,2}\s*[-/.]\s*\d{1,2}\s*[-/.]\s*\d{2,4}|\d{1,2}\s*月\s*\d{1,2}\s*日|"
    r"(?:19|20)\d{2}\s*年\s*\d{1,2}\s*月|\d{3}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日|(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01]))(?!\d)")
_MONTH_NAME = re.compile(r"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+\d{1,2}(?:st|nd|rd|th)?(?:,?\s+\d{2,4})?\b|"
                         r"\b\d{1,2}(?:st|nd|rd|th)?\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?(?:,?\s+\d{2,4})?\b", re.I)
_SIM = re.compile(r"(?<!\d)(?:89\d[\d\s-]{15,21}\d|\d{15})(?!\d)")
_SIM_LABEL = re.compile(r"(?i)\b(?:sim|iccid|imsi|imei|msisdn)\b\s*(?:no\.?|number|#|編號|卡號)?\s*[:：=#-]?\s*[A-Za-z0-9-]{4,}|SIM\s*卡?\s*(?:編號|號碼|卡號)\s*[:：=]?\s*[A-Za-z0-9-]+")
_PHONE_TW = re.compile(r"(?<!\d)(?:\+?886[\s-]?|0)(?:9\d{2}[\s-]?\d{3}[\s-]?\d{3}|[2-8][\s-]?\d{3,4}[\s-]?\d{4})(?!\d)")
_LONG_DIGITS = re.compile(r"(?<![A-Za-z0-9])\d(?:[\s-]?\d){5,}(?![A-Za-z0-9])")
_ID_TW = re.compile(r"(?<![A-Za-z0-9])[A-Za-z][12]\d{8}(?![A-Za-z0-9])")
_ID_LABEL = re.compile(r"(?i)\b(?:mrn|nid|national\s*id|accession|lab\s*no|病歷號|病歷號碼|身分證字號|身份證字號|身分證|檢體編號|檢體號)\s*(?:no\.?|number|#)?\s*[:：=#]?\s*[A-Za-z0-9-]{3,}")
_TITLE_EN = re.compile(r"\b(?:Mr|Mrs|Ms|Miss|Dr|Prof)\.?\s+[A-Z][a-zA-Z'-]+(?:\s+[A-Z][a-zA-Z'-]+){0,2}")
_TITLE_ZH = re.compile(r"[一-鿿]{1,3}(?:先生|小姐|女士|醫師|醫生|護理師|技師|主任|老師)")
_NAME_ZH_LABEL = re.compile(r"(?:病患|病人|患者|姓名|名字)\s*(?:是|為|叫|叫做|[:：=])?\s*[一-鿿]{2,4}")
_NAME_EN_LABEL = re.compile(r"(?i)\b(?:patient|name|called|named)\b(?:\s+name)?\s*(?:is|was|[:：=])?\s*[A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2}")


def sanitize_comment(text: str, max_len: int = 500, known_names: Iterable[str] = ()) -> Tuple[str, bool]:
    """-> (clean text <= max_len, changed).  Idempotent; never raises on odd input."""
    raw = text if isinstance(text, str) else ""
    t = _CTRL.sub(" ", raw)
    t = re.sub(r"\s+", " ", t).strip()
    red, _ = PHIRedactor().redact_text(t, known_patient_names=[n for n in known_names if n and len(n.strip()) >= 2])
    for rx, tag in ((_SIM_LABEL, "SIM"), (_ID_LABEL, "ID"), (_NAME_ZH_LABEL, "NAME"), (_NAME_EN_LABEL, "NAME"), (_TITLE_EN, "NAME"), (_TITLE_ZH, "NAME"),
                    (_ID_TW, "ID"), (_PHONE_TW, "PHONE"), (_SIM, "SIM"), (_DATE, "DATE"), (_MONTH_NAME, "DATE"), (_LONG_DIGITS, "NUM")):
        red = rx.sub(f"[REDACTED_{tag}]", red)
    red = re.sub(r"(?:\[REDACTED_[A-Z_0-9]+\]\s*){2,}", lambda m: m.group(0).split()[0] + " ", red)   # collapse runs of tags
    red = red.strip()[:max_len]
    red = re.sub(r"\[REDACTED_[A-Z_0-9]*$", "", red).rstrip()                     # do not leave a half cut tag
    return red, red != t[:max_len]
