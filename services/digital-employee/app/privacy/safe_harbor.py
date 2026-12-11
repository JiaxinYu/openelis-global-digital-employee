"""Safe Harbor identifier *detector* (45 CFR 164.514(b)(2)(i)(A)-(R)).

LIMITS — READ THIS BEFORE USING
- This module can only DETECT patterns. It cannot guarantee finding names (A),
  geographic names such as city/county/hospital (B), relatives' or employers'
  identifiers, or rare/unique characteristics (R). Free text must therefore stay
  at data class L3 unless a human has verified it.
- "No hits" does NOT mean "de-identified". It only means "nothing recognised".
  Safe Harbor also requires no actual knowledge that the data could identify a person.
- Output contains category codes and counts ONLY. Matched text is never returned,
  logged or stored, so scan results cannot leak the identifiers they found.

Category codes follow s_164.514.txt (b)(2)(i): A names, B geography (street, city,
county, zip), C dates (except year) and ages over 89, D phone, E fax, F e-mail,
G SSN/national ID, H medical record numbers, I health-plan beneficiary numbers,
J account numbers, K certificate/licence numbers, L vehicle ids/plates,
M device ids/serials, N URLs, O IP addresses, P biometric identifiers,
Q full-face images, R any other unique identifying number/code.
The 3-digit ZIP restriction list is the 17 prefixes in hhs_deid_guidance.txt
(2000-Census based; the guidance itself says not to rely on it if newer data exist).
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, Iterable, List, Sequence, Tuple, Union

# hhs_deid_guidance.txt: "The 17 restricted ZIP codes are: ..."
RESTRICTED_ZIP3 = frozenset(
    "036 059 063 102 203 556 692 790 821 823 830 831 878 879 884 890 893".split()
)

CATEGORY_NAMES = {
    "A": "names", "B": "geographic subdivisions", "C": "dates / age>89", "D": "telephone", "E": "fax",
    "F": "email", "G": "SSN / national id", "H": "medical record number", "I": "health plan beneficiary number",
    "J": "account number", "K": "certificate/licence number", "L": "vehicle id / plate",
    "M": "device id / serial", "N": "URL", "O": "IP address", "P": "biometric identifier",
    "Q": "full-face image", "R": "other unique identifying number/code",
}

_I = re.IGNORECASE
_MONTHS = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
# labelled identifier values must contain a digit (so "MRN field" / "accession pending" are not hits)
_LABEL_VAL = r"\s*[:：#=]?\s*(?=[A-Za-z0-9\-_/]{3,})([A-Za-z\-_/]*\d[A-Za-z0-9\-_/]*)"

# (category, compiled regex, optional validator(match)->bool); order = priority; matched spans are masked.
_PATTERNS: List[Tuple[str, "re.Pattern[str]", Any]] = []


def _add(cat: str, pattern: str, flags: int = 0, validator: Any = None) -> None:
    _PATTERNS.append((cat, re.compile(pattern, flags), validator))


def _valid_md(m: "re.Match[str]", mi: int, di: int) -> bool:
    try:
        return 1 <= int(m.group(mi)) <= 12 and 1 <= int(m.group(di)) <= 31
    except (ValueError, IndexError):
        return False


def _valid_slash_date(m: "re.Match[str]") -> bool:
    a, b = int(m.group(1)), int(m.group(2))
    return (1 <= a <= 12 and 1 <= b <= 31) or (1 <= b <= 12 and 1 <= a <= 31)


def _valid_compact(m: "re.Match[str]") -> bool:
    s = m.group(0)
    return 1 <= int(s[4:6]) <= 12 and 1 <= int(s[6:8]) <= 31


def _age_over_89(m: "re.Match[str]") -> bool:
    for g in m.groups():
        if g and g.isdigit():
            return int(g) > 89
    return False


# F e-mail, N URL, then labelled / synthetic identifiers (so their digits are not re-read as dates/phones)
_add("F", r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}")  # TLD must be alphabetic: "rules@0.1.0" is a version
_add("N", r"\b(?:https?|ftp)://[^\s\"'<>]+|\bwww\.[^\s\"'<>]+|\b[a-z0-9\-]+(?:\.[a-z0-9\-]+)*\.(?:com|org|net|edu|gov|io|info|tw)\b(?:/[^\s\"'<>]*)?", _I)
_add("E", r"(?:\bfax\b|傳真)[^\d+(\n]{0,12}[+(]?\d[\d \-().]{6,}\d", _I)
_add("H", r"\bSYN-M\d{4,}\b")
_add("H", r"(?:\bMRN\b|\bmedical\s+record(?:\s+(?:number|no\.?))?|\bchart\s+(?:no\.?|number)|病歷號碼?|病歷編號)" + _LABEL_VAL, _I)
_add("J", r"(?:\baccount(?:\s+(?:number|no\.?))?|\bacct\b|帳號|帳戶)" + _LABEL_VAL, _I)
_add("I", r"(?:\b(?:member|policy|beneficiary|subscriber|insurance|health\s*plan)\s*(?:id|no\.?|number|#)|健保卡號|保險證號)" + _LABEL_VAL, _I)
_add("K", r"(?:\b(?:certificate|licen[sc]e)\s*(?:no\.?|number|#)|證號|執照號碼?|證書字號)" + _LABEL_VAL, _I)
_add("R", r"\bSYN-ACC-[A-Za-z0-9\-]+")
_add("R", r"\bSYN-[A-Z]{1,3}\d{4,}\b")
_add("R", r"(?:\baccession(?:\s*(?:number|no\.?|#|id))?|檢體編號|條碼號碼?|受檢號)" + _LABEL_VAL, _I)
_add("M", r"(?:\bserial\s*(?:number|no\.?|#)|\bs/n\b|\budi\b|\bdevice\s*(?:id|identifier)|序號|設備編號)\s*[:：#=]?\s*[A-Za-z0-9\-]*\d[A-Za-z0-9\-]*", _I)
# T33-BR5-2-08: device serials with a device-ish noun but no "number" word ("Device serial SN-884412-A"), "SN-" / "S/N-" prefixed tokens, IMEI, and bare MAC addresses (EUI-48: aa:bb:cc:dd:ee:ff, aa-bb-..., aabb.ccdd.eeff)
_add("M", r"\b(?:device|instrument|analy[sz]er|equipment|machine|pump|sensor|meter|implant|pacemaker|monitor)\s+(?:serial|s/n|sn)\s*(?:number|no\.?|#)?\s*[:：#=]?\s*[A-Za-z0-9\-]*\d[A-Za-z0-9\-]*", _I)
_add("M", r"(?<![\w-])(?:SN|S/N)[-:#]\s?[A-Za-z0-9]*\d[A-Za-z0-9\-]{3,}(?![\w-])", _I)
_add("M", r"\bimei\s*[:：#=]?\s*\d{14,16}\b", _I)
_add("M", r"(?<![0-9A-Fa-f:.\-])(?:[0-9A-Fa-f]{2}([:\-]))(?:[0-9A-Fa-f]{2}\1){4}[0-9A-Fa-f]{2}(?![0-9A-Fa-f:\-])|(?<![0-9A-Fa-f.])(?:[0-9A-Fa-f]{4}\.){2}[0-9A-Fa-f]{4}(?![0-9A-Fa-f.])")
_add("L", r"(?:\blicen[sc]e\s+plate|\bplate\s*(?:no\.?|number|#)?|車牌(?:號碼)?|\bVIN\b)\s*[:：#=]?\s*(?=[A-Za-z0-9\-]{4,17})[A-Za-z\-]*\d[A-Za-z0-9\-]*", _I)
_add("L", r"(?<![\w-])(?!SYN)[A-Z]{3}-\d{4}(?![\w-])|(?<![\w-])\d{4}-[A-Z]{2}(?![\w-])")
_add("G", r"(?<![\w-])\d{3}-\d{2}-\d{4}(?![\w-])")
_add("G", r"(?<![\w-])[A-Za-z][12]\d{8}(?![\w-])")             # NF-8: lower-case national id (a123456789) too; a standalone 10-char letter+[12]+8 digits token
_add("G", r"(?:\bssn\b|social\s+security(?:\s+(?:number|no\.?))?|身分證(?:字號|號碼)?)" + _LABEL_VAL, _I)
_add("O", r"(?<![\w.])(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)(?![\w.])")
_add("O", r"(?<![\w:])(?:[0-9a-f]{1,4}:){7}[0-9a-f]{1,4}(?![\w:])|(?<![\w:])(?:[0-9a-f]{1,4}:){1,7}:(?:[0-9a-f]{1,4}(?::[0-9a-f]{1,4}){0,6})?(?![\w:])|(?<![\w:]):(?::[0-9a-f]{1,4}){1,7}(?![\w:])", _I)
# phones (not preceded by word char or hyphen so ids such as SYN-C00001 / dates are not read as phones)
_add("D", r"(?<![\w-])09\d{2}[- ]?\d{3}[- ]?\d{3}(?![\w-])")
_add("D", r"(?<![\w-])\(?0\d{1,2}\)?[- ]?\d{3,4}[- ]\d{4}(?![\w-])")
_add("D", r"(?<![\w-])(?:\+?1[ .\-]?)?\(?\d{3}\)?[ .\-]\d{3}[ .\-]\d{4}(?![\w-])")
_add("D", r"(?<![\w-])\+\d{1,3}[ \-]?\(?\d{1,4}\)?[ \-]?\d{3,4}[ \-]?\d{3,4}(?![\w-])")
_add("D", r"(?:\btel(?:ephone)?|\bphone|\bmobile|\bcell|電話|手機|聯絡電話)\s*[:：#=]?\s*\+?\d[\d \-]{6,14}\d", _I)
# dates
_add("C", r"(?<![\w.])((?:19|20)\d{2})[-/.](\d{1,2})[-/.](\d{1,2})(?![\w])", 0, lambda m: _valid_md(m, 2, 3))
_add("C", r"(?<![\w./-])(\d{1,2})/(\d{1,2})/(?:\d{4}|\d{2})(?![\w/])", 0, _valid_slash_date)
_add("C", r"(?<![\w-])(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])(?![\w-])", 0, _valid_compact)
_add("C", r"\b" + _MONTHS + r"\.?\s+\d{1,2}(?:st|nd|rd|th)?(?:,?\s+\d{4})?\b", _I)
_add("C", r"\b\d{1,2}(?:st|nd|rd|th)?\s+(?:of\s+)?" + _MONTHS + r"\.?(?:,?\s+\d{4})?\b", _I)
_add("C", r"\b" + _MONTHS + r"\.?,?\s+(?:19|20)\d{2}\b", _I)
# T33-B2-06: hyphen / dot / slash separated day-month-year with a month NAME ("31-Dec-1975", "31.Dec.1975", "Dec-31-1975", "1975-Dec-31")
_add("C", r"(?<![\w-])\d{1,2}[-./]" + _MONTHS + r"\.?[-./](?:19|20)?\d{2,4}(?![\w-])|(?<![\w-])" + _MONTHS + r"\.?[-./]\d{1,2}[-./](?:19|20)\d{2}(?![\w-])|(?<![\w-])(?:19|20)\d{2}[-./]" + _MONTHS + r"\.?[-./]\d{1,2}(?![\w-])", _I)
_add("C", r"\d{1,4}\s*年\s*\d{1,2}\s*月(?:\s*\d{1,2}\s*[日號号])?|\d{1,2}\s*月\s*\d{1,2}\s*[日號号]")
# ages over 89
_add("C", r"\b(\d{2,3})\s*(?:-?\s*years?(?:\s*-?\s*old)?|\s*yrs?\b|\s*y/o\b|\s*yo\b)|(\d{2,3})\s*(?:歲|岁)|\bage[d_ ]*(?:years)?\s*[:=]?\s*(\d{2,3})\b", _I, _age_over_89)
# geography
_add("B", r"(?:\b(?:zip(?:\s*code)?|postal(?:\s*code)?)|郵遞區號|郵區)\s*[:：#=]?\s*(\d{3,6}(?:-\d{4})?)\b", _I,
     lambda m: len(m.group(1).replace("-", "")) >= 4 or m.group(1) in RESTRICTED_ZIP3)
_add("B", r"(?<![\w-])\d{5}-\d{4}(?![\w-])")
_add("B", r"\b[A-Z]{2}\s+\d{5}(?:-\d{4})?\b")
_add("B", r"\b\d{1,5}\s+[A-Za-z0-9.\- ]{2,30}\s(?:street|st\.?|avenue|ave\.?|road|rd\.?|boulevard|blvd\.?|lane|ln\.?|drive|dr\.?)(?![A-Za-z])", _I)
_add("B", r"[一-鿿]{1,8}(?:市|縣|區|鄉|鎮|村|里)[一-鿿0-9]{0,12}(?:路|街|巷|弄|號)|\d+\s*號(?:\s*\d+\s*樓)?")
_add("B", r"(?:\baddress|地址|住址)\s*[:：=]\s*\S+", _I)
# biometric / face
_add("P", r"fingerprint|voice\s*print|voiceprint|retina(?:l)?\s+scan|iris\s+scan|palm\s*print|facial\s+recognition|指紋|聲紋|虹膜|視網膜掃描", _I)
_add("Q", r"full[- ]face|face\s+photo(?:graph)?|facial\s+(?:image|photo)|photograph\s+of\s+(?:the\s+)?face|人臉影像|臉部照片|正面照", _I)

KnownId = Union[str, Tuple[str, str]]


def _flatten(obj: Any, prefix: str = "") -> List[str]:
    """Strings to scan. dict items become 'key: value' so labels (mrn, age_years…) work."""
    if obj is None:
        return []
    if isinstance(obj, str):
        return [f"{prefix}: {obj}" if prefix else obj]
    if isinstance(obj, (int, float, bool)):
        return [f"{prefix}: {obj}"] if prefix else [str(obj)]
    if isinstance(obj, dict):
        out: List[str] = []
        for k, v in obj.items():
            out.extend(_flatten(v, str(k).replace("_", " ")))
        return out
    if isinstance(obj, (list, tuple, set)):
        out = []
        for v in obj:
            out.extend(_flatten(v, prefix))
        return out
    return [f"{prefix}: {obj}" if prefix else str(obj)]


def _mask(text: str, span: Tuple[int, int]) -> str:
    return text[: span[0]] + " " * (span[1] - span[0]) + text[span[1]:]


def _scan_text(text: str, hits: Dict[str, int]) -> None:
    for cat, rx, validator in _PATTERNS:
        for m in list(rx.finditer(text)):
            if validator is not None and not validator(m):
                continue
            hits[cat] = hits.get(cat, 0) + 1
            text = _mask(text, m.span())


_INVISIBLE_CATS = ("Cf",)
# runs of >=4 digit groups (1-4 digits) / single letters split by single spaces or dots: "A 1 2 3 4 5 6 7 8 9", "A 123 456 789", "0 9 1 2 3 4 5 6 7 8"
# NF-8: a group may also be a letter followed by digits ("C2 2 2 3 3 3 4 4 4")
_SPLIT_RUN = re.compile(r"(?<![A-Za-z0-9])(?:(?:[A-Za-z]\d{0,4}|\d{1,4})[ .·](?=[A-Za-z0-9])){3,}(?:[A-Za-z]\d{0,4}|\d{1,4})(?![A-Za-z0-9])")
# NF-8: Greek / Cyrillic look-alike letters -> Latin (a national id written with a homoglyph first letter, "Α123456789")
_HOMOGLYPHS = str.maketrans(
    "\u0391\u0392\u0395\u0396\u0397\u0399\u039a\u039c\u039d\u039f\u03a1\u03a4\u03a5\u03a7"       # Greek capitals  A B E Z H I K M N O P T Y X
    "\u03b1\u03b5\u03b9\u03ba\u03bd\u03bf\u03c1\u03c5\u03c7"                                           # Greek small     a e i k v o p y x
    "\u0410\u0412\u0415\u041a\u041c\u041d\u041e\u0420\u0421\u0422\u0425"                           # Cyrillic capitals A B E K M H O P C T X
    "\u0430\u0435\u043e\u0440\u0441\u0445\u0456",                                                      # Cyrillic small  a e o p c x i
    "ABEZHIKMNOPTYX" "aeikvopyx" "ABEKMHOPCTX" "aeopcxi")


# T33-B1-07: obfuscated e-mail addresses.  Local part may be letters split by single spaces ("j o h n"); the separator may be "@", "[at]" / "(at)" / "{at}" (spaces allowed around it) or the bare
# word "at" ONLY together with the word "dot" (so "starting at noon . Then" is not an address); dots may be ".", "[dot]", "(dot)" or the word "dot".
_LOCAL = r"(?:[A-Za-z0-9._%+\-](?: [A-Za-z0-9._%+\-]){2,}|[A-Za-z0-9._%+\-]+)"
_DOTW = r"(?:\s*\.\s*|\s*[\[\(\{]\s*dot\s*[\]\)\}]\s*|\s+dot\s+)"
_LABEL = r"[A-Za-z0-9\-]+"
_EMAIL_AT = re.compile(rf"(?<![A-Za-z0-9._%+\-])({_LOCAL})\s*(?:@|[\[\(\{{]\s*at\s*[\]\)\}}])\s*({_LABEL}(?:{_DOTW}{_LABEL})*{_DOTW}[A-Za-z]{{2,}})(?![A-Za-z0-9])", _I)
_EMAIL_WORD = re.compile(rf"(?<![A-Za-z0-9._%+\-])({_LOCAL})\s+at\s+({_LABEL}(?:\s+dot\s+{_LABEL})*\s+dot\s+[A-Za-z]{{2,}})(?![A-Za-z0-9])", _I)


def _deobfuscate_emails(v: str) -> str:
    def join(m: "re.Match[str]") -> str:
        local = m.group(1).replace(" ", "")
        dom = re.sub(r"\s*[\[\(\{]\s*dot\s*[\]\)\}]\s*|\s+dot\s+|\s*\.\s*", ".", m.group(2))
        return f" {local}@{dom} "
    return _EMAIL_WORD.sub(join, _EMAIL_AT.sub(join, v))


def _normalized_views(text: str) -> List[str]:
    """P-07: obfuscated identifiers must still be found.  View 1 = NFKC + zero-width / format characters removed (full-width ``Ａ１２３４５６７８９`` -> ``A123456789``);
    view 2 = view 1 with identifier-like runs of single characters / short digit groups joined (``A 1 2 3 ...``).  Case is kept (national-id patterns are upper-case)."""
    v1 = "".join(ch for ch in unicodedata.normalize("NFKC", text) if unicodedata.category(ch) not in _INVISIBLE_CATS)
    out = [v1] if v1 != text else []
    v2 = _SPLIT_RUN.sub(lambda m: re.sub(r"[ .·]", "", m.group(0)), v1)
    if v2 != v1:
        out.append(v2)
    v4 = _deobfuscate_emails(v1)
    if v4 != v1 and v4 not in out:
        out.append(v4)
    for base in (v1, v2):                                    # homoglyph view (only added when it differs from every earlier view)
        v3 = base.translate(_HOMOGLYPHS)
        if v3 != base and v3 != text and v3 not in out:
            out.append(v3)
    return out


def scan_safe_harbor(text_or_obj: Any, known_identifiers: Iterable[KnownId] = ()) -> Dict[str, Any]:
    """Return ``{"hits": {category: count}, "blocked": bool}`` — categories and counts only.

    ``known_identifiers`` are exact (case/space-insensitive, word-bounded) matches of values
    the caller knows are identifying (accession, MRN, name...). An item may be a plain string
    (counted as category R) or a ``(category_code, value)`` tuple, e.g. ``("A", "…")``.
    """
    hits: Dict[str, int] = {}
    chunks = _flatten(text_or_obj)
    for chunk in chunks:
        per: Dict[str, int] = {}
        _scan_text(chunk, per)
        for view in _normalized_views(chunk):               # obfuscated variants: per category the larger count wins (an identifier is never counted twice)
            extra: Dict[str, int] = {}
            _scan_text(view, extra)
            for cat, n in extra.items():
                per[cat] = max(per.get(cat, 0), n)
        for cat, n in per.items():
            hits[cat] = hits.get(cat, 0) + n
    if known_identifiers:
        haystack = "\n".join(chunks)
        norm = re.sub(r"\s+", " ", haystack).casefold()
        for item in known_identifiers:
            cat, val = ("R", item) if isinstance(item, str) else (item[0], item[1])
            val = re.sub(r"\s+", " ", str(val)).strip().casefold()
            if not val:
                continue
            n = len(re.findall(r"(?<!\w)" + re.escape(val) + r"(?!\w)", norm))
            if n:
                hits[cat] = hits.get(cat, 0) + n
    return {"hits": dict(sorted(hits.items())), "blocked": bool(hits)}
