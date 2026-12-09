"""v1.6.2: deterministic "named entity does not exist" check for analytics answers.

Root cause it fixes (R1-H2): the user names a specific entity (e.g. test "ZZQ-NOTEST-77") that does not exist; the LLM nevertheless calls an
aggregate template (REPORT_TAT_SUMMARY) and the orchestrator used its summary_text as the final answer -> unrelated overall numbers look like an answer.

Design
  * extract_entities(): conservative, rule-based, explainable extraction from the CURRENT user message only (no LLM, no history).
  * resolution is done by AnalyticsEngine.entity_exists() through the existing scoped read-only path (de_scope views, user's lab-unit scope),
    so an entity outside the user's scope is indistinguishable from a non-existent one (nothing about other units leaks).
  * result per entity: "yes" | "no" | "unverifiable" | None (lookup failed -> original behaviour is kept).
  * build_not_found_message(): bilingual text that STARTS with 查無… / 無法確認… (Not found: / Cannot confirm:) and never states a value.

Heuristic (see LIMITATIONS in docs): an entity is "named" only when
  (a) a type keyword (檢驗項目/病人/檢體/儀器/科別/test/patient/sample/accession/instrument/unit ...) is directly followed by a QUOTED string, or an
      unquoted token that contains a digit (pure digits only after an explicit id marker such as 編號/ID/number/#), or
  (b) a bare hyphenated upper-case code containing a digit (ZZQ-NOTEST-77, SYN-9999) appears and is not a well-known standard name (ISO-15189 ...).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional

KINDS = ("test", "patient", "sample", "instrument", "unit", "code")

# keyword -> kind.  Longest alternatives first so 「檢驗項目」 wins over 「項目」.
_KW_ZH: Dict[str, List[str]] = {
    "test": ["檢驗項目", "檢驗專案", "檢測項目", "檢查項目", "測試項目", "項目代碼", "項目名稱", "檢驗代碼", "項目"],
    "patient": ["病人編號", "病患編號", "病歷號", "病人", "病患", "患者"],
    "sample": ["檢體編號", "檢體", "樣本", "標本", "採檢單"],
    "instrument": ["儀器", "設備", "分析儀", "機台"],
    "unit": ["檢驗單位", "實驗室單位", "科別", "部門"],
}
_KW_EN: Dict[str, List[str]] = {
    "test": ["lab test", "test name", "test code", "test", "analyte", "assay"],
    "patient": ["patient id", "patient", "mrn"],
    "sample": ["accession number", "accession", "specimen", "sample", "lab number"],
    "instrument": ["instrument", "analyzer", "analyser", "equipment", "machine"],
    "unit": ["lab unit", "department", "section"],
}
_KIND_OF: Dict[str, str] = {}
for _k, _l in list(_KW_ZH.items()) + list(_KW_EN.items()):
    for _w in _l:
        _KIND_OF[_w.lower()] = _k

_ALL_KW = sorted(_KIND_OF, key=len, reverse=True)
_KW_RE = "|".join(re.escape(w) for w in _ALL_KW)
_MARKER = r"(?P<marker>代碼|代號|編號|號碼|名稱|ID|id|Id|code|number|no\.?|#)?"
_QUOTE = r"[「『\"“'‘][^」』\"”'’\n]{1,40}[」』\"”'’]"
_TOKEN = r"[A-Za-z0-9][A-Za-z0-9_\-./]{1,40}"
_KW_PATTERN = re.compile(
    rf"(?P<kw>{_KW_RE})\s*{_MARKER}\s*[:：是為]?\s*(?:(?P<q>{_QUOTE})|(?P<tok>{_TOKEN}))", re.IGNORECASE)
_BARE_PATTERN = re.compile(r"(?<![A-Za-z0-9\-])(?P<code>[A-Z]{2,8}(?:-[A-Z0-9]{1,12}){1,3})(?![A-Za-z0-9\-])")
# well-known standard / document names that look like codes but are not lab entities
_BARE_STOP = {"ISO", "CLIA", "CLSI", "ICD", "LOINC", "HL7", "FHIR", "RFC", "IEC", "TAT", "CAP", "SOP", "TFDA", "HIPAA", "COVID", "SARS"}
_ID_MARKERS = {"編號", "號碼", "id", "number", "no", "no.", "#", "accession", "accession number", "病歷號", "mrn", "病人編號", "病患編號", "檢體編號", "lab number", "patient id"}
MAX_ENTITIES = 3


@dataclass(frozen=True)
class Entity:
    kind: str            # one of KINDS
    value: str           # sanitised, <= 40 chars
    rule: str            # which heuristic fired (for explainability / audit)


def _clean(v: str) -> str:
    v = re.sub(r"[\x00-\x1f\x7f]", "", v).strip().strip("「」『』\"“”'‘’").strip()
    return v[:40]


def extract_entities(text: str) -> List[Entity]:
    """Return the specific entities the message names (possibly empty).  Never raises."""
    if not text or not isinstance(text, str):
        return []
    out: List[Entity] = []
    seen = set()
    spans: List[range] = []

    def add(kind: str, value: str, rule: str) -> None:
        key = (kind, value.lower())
        if value and key not in seen and len(out) < MAX_ENTITIES:
            seen.add(key)
            out.append(Entity(kind, value, rule))

    for m in _KW_PATTERN.finditer(text):
        kw = m.group("kw").lower()
        kind = _KIND_OF.get(kw)
        if not kind:
            continue
        marker = (m.group("marker") or "").lower()
        if m.group("q"):
            val, rule = _clean(m.group("q")), "keyword+quoted"
        else:
            val = _clean(m.group("tok")).rstrip(".-/")
            has_digit = any(c.isdigit() for c in val)
            has_alpha = any(c.isalpha() for c in val)
            if not has_digit:
                continue                                       # "test results", "sample size" -> never an entity
            if not has_alpha and not (marker in _ID_MARKERS or kw in _ID_MARKERS):
                continue                                       # bare number ("test 7 days"): only after an explicit id marker
            rule = "keyword+token"
        if val:
            add(kind, val, rule)
            spans.append(range(m.start(), m.end()))

    for m in _BARE_PATTERN.finditer(text):
        code = m.group("code")
        if not any(c.isdigit() for c in code) or code.split("-")[0] in _BARE_STOP:
            continue
        if any(m.start() in s or m.end() - 1 in s for s in spans):
            continue                                           # already captured with a type keyword
        add("code", code, "bare-code")
    return out


# ---- messages -------------------------------------------------------------------------------------------------------------------------------
_NOUN_ZH = {"test": "檢驗項目", "patient": "病人", "sample": "檢體", "instrument": "儀器", "unit": "檢驗單位", "code": "項目／編號"}
_NOUN_EN = {"test": "test", "patient": "patient", "sample": "specimen", "instrument": "instrument", "unit": "lab unit", "code": "item/ID"}


def build_not_found_message(missing: List[Entity], unverifiable: List[Entity], zh: bool) -> str:
    """Starts with 查無 / 無法確認 (Not found / Cannot confirm), names the entity, states no value, and is identical for 'absent' and 'out of scope'."""
    if zh:
        parts = []
        if missing:
            parts.append("查無" + "、".join(f"{_NOUN_ZH[e.kind]}「{e.value}」" for e in missing) + "：在您可查詢的範圍內找不到，因此無法提供其結果、參考範圍或任何數值，也不會推測或編造。")
        if unverifiable:
            parts.append(("另外，" if parts else "") + "無法確認" + "、".join(f"{_NOUN_ZH[e.kind]}「{e.value}」" for e in unverifiable)
                         + "是否存在：目前的內建統計查詢不含個別" + "／".join(sorted({_NOUN_ZH[e.kind] for e in unverifiable})) + "資料，因此無法提供其數值。")
        parts.append("請確認名稱或編號是否正確後再查詢；若您想看整體統計，請改為不指定項目的提問。")
        return "".join(parts)
    parts = []
    if missing:
        parts.append("Not found: " + ", ".join(f'{_NOUN_EN[e.kind]} "{e.value}"' for e in missing)
                     + " was not found in the data you are allowed to query, so no result, reference range or any value can be given, and none will be guessed or made up. ")
    if unverifiable:
        parts.append(("Also, " if parts else "Cannot confirm: ") + ", ".join(f'{_NOUN_EN[e.kind]} "{e.value}"' for e in unverifiable)
                     + " cannot be verified: the built-in statistics queries do not cover individual " + "/".join(sorted({_NOUN_EN[e.kind] for e in unverifiable})) + " data, so no value can be given. ")
    parts.append("Please check the name or ID and ask again; for overall statistics, ask without naming a specific item.")
    return "".join(parts)


Resolver = Callable[[str, str], Optional[str]]     # (kind, value) -> "yes" | "no" | "unverifiable" | None


def resolve_message(entities: List[Entity], resolver: Resolver, zh: bool) -> Optional[Dict[str, object]]:
    """None = leave the answer alone (no entity / all exist / lookup failed).  Else {"content": str, "missing": [...], "unverifiable": [...]}."""
    if not entities:
        return None
    missing: List[Entity] = []
    unverifiable: List[Entity] = []
    failed = False
    for e in entities:
        try:
            r = resolver(e.kind, e.value)
        except Exception:  # noqa: BLE001  any lookup problem -> original behaviour
            r = None
        if r == "no":
            missing.append(e)
        elif r == "unverifiable":
            unverifiable.append(e)
        elif r != "yes":
            failed = True
    if not missing and (failed or not unverifiable):
        return None
    return {"content": build_not_found_message(missing, unverifiable, zh),
            "missing": [e.value for e in missing], "unverifiable": [e.value for e in unverifiable]}
