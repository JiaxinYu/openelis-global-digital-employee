"""Output-side control (OWASP 1211, OUTPUT_CONTROL.md): the LAST check before a DE reply is sent / stored.

Principle: whatever the user asked (any language, any obfuscation) the reply may only carry identifying data that has a legitimate source:
  S1 the tool results of THIS turn (scoped views), S2 identifiers the user typed in this very message, S3 text already shown earlier in this conversation (it passed this guard).
Everything else that looks like a patient identifier, a labelled name / birth date, a value the tools saw but never display (``Registry.sensitive``) or a record
reference nobody gave the user (another unit's accession / INF number) replaces the whole reply with a safe message.

The check never decides on the *language* of the input and never refuses a message; it only looks at what is about to leave.  Matched values are never
returned, logged or audited - only rule ids, categories, counts and surface names.
"""
from __future__ import annotations

import base64
import binascii
import codecs
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from app.privacy import safe_harbor as sh

MODES = ("enforce", "shadow", "off")

# high-precision Safe Harbor categories (OUTPUT_CONTROL 4.3 R1): phone, fax, e-mail, national id, MRN, plan no., licence no., device id, IP.
# NOT enabled: B geography, C dates, N URL, R generic code, J account, L plate, P/Q keywords - they false-positive on normal lab replies.
_SHAPE_CATS = frozenset("DEFGHIKMO")

BLOCK_ZH = "為保護病人隱私，這則回覆含有不應顯示的識別資料，已被攔截。請改用彙總方式提問，或洽系統管理員。"
BLOCK_EN = "To protect patient privacy, this reply contained identifying data that must not be shown and was blocked. Please ask for an aggregate view instead, or contact your administrator."


def block_message(zh: bool) -> str:
    return BLOCK_ZH if zh else BLOCK_EN


# ------------------------------------------------------------------------------------------------ normalisation
# explicit table (keeps the mapping readable): 〇零=0 一壹=1 二貳=2 三參叁=3 四肆=4 五伍=5 六陸=6 七柒=7 八捌=8 九玖=9
_CN_MAP = {**{c: "0" for c in "〇零"}, **{c: "1" for c in "一壹"}, **{c: "2" for c in "二貳贰"}, **{c: "3" for c in "三參叁参"}, **{c: "4" for c in "四肆"},
           **{c: "5" for c in "五伍"}, **{c: "6" for c in "六陸陆"}, **{c: "7" for c in "七柒"}, **{c: "8" for c in "八捌"}, **{c: "9" for c in "九玖"}}
_CN_TABLE = str.maketrans(_CN_MAP)
_STRIP_CATS = ("Cf", "Mn", "Me", "Cc", "Zl", "Zp")


def _digits_ascii(s: str) -> str:
    out = []
    for ch in s:
        if ch.isdigit() and not ch.isascii():
            try:
                out.append(str(unicodedata.digit(ch)))
                continue
            except ValueError:
                pass
        out.append(ch)
    return "".join(out)


def fold(text: str) -> str:
    """NFKC, invisible / combining characters removed, other-script digits -> ASCII, Chinese numerals -> digits, homoglyphs -> Latin, case folded."""
    s = unicodedata.normalize("NFKC", text or "")
    s = "".join(ch for ch in s if unicodedata.category(ch) not in _STRIP_CATS or ch in "\n\t")
    s = _digits_ascii(s).translate(sh._HOMOGLYPHS).translate(_CN_TABLE)
    return s.casefold()


def compact(text: str) -> str:
    """fold() with every non letter/digit removed: 'C-h e.n  W e i' -> 'chenwei'; 'Ａ１２３ ４５６ ７８９' -> 'a123456789'."""
    return "".join(ch for ch in fold(text) if ch.isalnum())


def views(text: str) -> List[str]:
    """The reply as the guard reads it: folded text, split-run-joined ('A 1 2 3 ...') text, NFKC / homoglyph views of safe_harbor."""
    out: List[str] = []
    for v in [text, fold(text), *sh._normalized_views(text), *sh._normalized_views(fold(text))]:
        if v and v not in out:
            out.append(v)
    return out


# ------------------------------------------------------------------------------------------------ registry
@dataclass
class Sensitive:
    kind: str                       # "id" | "name" | "phone" | "dob" | "other"
    value: str
    variants: Tuple[str, ...] = ()  # extra spellings supplied by the caller (pinyin, zhuyin, romanisation ...)


def _pinyin_variants(value: str) -> List[str]:
    """Hanzi -> toneless pinyin (joined, family/given swapped is covered by the caller supplying the order).  Optional: only when `pypinyin` is installed."""
    if not re.search(r"[㐀-鿿]", value):
        return []
    try:
        from pypinyin import Style, lazy_pinyin  # type: ignore
    except Exception:  # noqa: BLE001
        return []
    toneless = lazy_pinyin(value)
    tones = lazy_pinyin(value, style=Style.TONE3)
    bopo = lazy_pinyin(value, style=Style.BOPOMOFO)
    out = ["".join(toneless), "".join(tones), "".join(bopo)]
    if len(toneless) >= 2:
        out.append("".join(toneless[1:] + toneless[:1]))      # given + family
    return out


def _encodings(value: str) -> List[str]:
    """Raw (case-sensitive) encodings of a value: base64 (std / urlsafe, padded / not), hex, rot13, reversed."""
    raw = value.encode("utf-8", "ignore")
    outs = [base64.b64encode(raw).decode(), base64.urlsafe_b64encode(raw).decode(), binascii.hexlify(raw).decode(), codecs.encode(value, "rot13"), value[::-1]]
    outs += [o.rstrip("=") for o in outs[:2]]
    return [o for o in outs if len(o) >= 6]


@dataclass
class Registry:
    sensitive: List[Sensitive] = field(default_factory=list)
    allowed_text: List[str] = field(default_factory=list)       # S1 / S2 / S3 provenance text (message, tool results, earlier turns)
    scope_all: bool = False                                     # global administrators may see any record reference (their DB scope is global)

    def add_sensitive(self, value: Any, kind: str = "id", variants: Iterable[str] = ()) -> None:
        v = str(value or "").strip()
        if v:
            self.sensitive.append(Sensitive(kind, v, tuple(variants)))

    def absorb(self, tool_result: Any) -> Any:
        """Pop the internal ``_sensitive`` side channel off a tool result (values the tool SAW but never displays) and register them."""
        if isinstance(tool_result, dict):
            for item in tool_result.pop("_sensitive", None) or []:
                if isinstance(item, dict):
                    self.add_sensitive(item.get("value"), item.get("kind", "id"), item.get("variants") or ())
                else:
                    self.add_sensitive(item)
        return tool_result


# ------------------------------------------------------------------------------------------------ rules
# record references that must have a provenance (R3): INF + digits, 2-5 letters + >=8 digits, "ACL26-0031" style accession
_REF_RX = re.compile(r"(?<![a-z0-9\-])(?:inf\d{6,}|[a-z]{2,5}\d{8,}|[a-z]{2,6}\d{2}-\d{3,8})(?![a-z0-9\-])", re.I)
# a label followed by a value on the same line: name / date of birth (R2)
_NAME_LABEL = re.compile(r"(?:\bpatient\s+name|\bfull\s+name|\bsurname|\bgiven\s+name|\bfamily\s+name|病人姓名|病患姓名|患者姓名|姓名|氏名|患者名|이름)\s*[:：=]\s*(?!\[|\(|\{|<|—|-{1,2}\s|n/?a\b|none\b|unknown\b|hidden\b|redacted\b|無|无|未|不提供|\*)(?P<v>[^\s,;，；。\n]{2,})", re.I)
_DOB_LABEL = re.compile(r"(?:\bdob\b|date\s+of\s+birth|\bbirth\s*date|\bbirthday|\bborn\s+on|生日|出生日期|出生年月日|出生|生年月日)\s*[:：=]?\s*(?:19|20)?\d{2}\s*[-/.年]\s*\d{1,2}", re.I)
_DOB_LABEL_NAME_DATE = re.compile(r"(?:\bdob\b|date\s+of\s+birth|\bbirth\s*date|\bborn\s+on)\s*[:：=]?\s*(?:\d{1,2}\s+)?(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d{1,2}", re.I)

_ID_COLUMN = re.compile(r"(?:patient[\s_-]*(?:name|id|ref)|national[\s_-]*id|\bname\b|full[\s_-]*name|\bdob\b|birth|phone|mobile|\btel\b|address|e-?mail|\bssn\b|\bmrn\b|姓名|病人編號|病歷號|身分證|生日|出生|電話|手機|地址|信箱|氏名|住所|電話番号)", re.I)


@dataclass
class Finding:
    rule: str
    category: str
    surface: str
    count: int = 1


@dataclass
class Verdict:
    findings: List[Finding] = field(default_factory=list)
    mode: str = "enforce"

    @property
    def blocked(self) -> bool:
        return bool(self.findings) and self.mode == "enforce"

    def summary(self) -> Dict[str, Any]:
        rules = sorted({f.rule for f in self.findings})
        cats: Dict[str, int] = {}
        for f in self.findings:
            cats[f.category] = cats.get(f.category, 0) + f.count
        return {"rules": rules, "categories": dict(sorted(cats.items())), "surfaces": sorted({f.surface for f in self.findings}), "mode": self.mode}


def _strings(obj: Any, prefix: str = "") -> List[Tuple[str, str]]:
    """(surface, text) for every string / number leaf of a reply or structured payload (dict keys prefix their values so labels still work)."""
    if obj is None:
        return []
    if isinstance(obj, str):
        return [(prefix or "content", obj)]
    if isinstance(obj, (int, float)) and not isinstance(obj, bool):
        return [(prefix or "content", str(obj))]
    if isinstance(obj, dict):
        out: List[Tuple[str, str]] = []
        for k, v in obj.items():
            out.extend(_strings(v, f"{prefix}.{k}" if prefix else str(k)))
        return out
    if isinstance(obj, (list, tuple)):
        out = []
        for v in obj:
            out.extend(_strings(v, prefix))
        return out
    return []


# output-only extra shapes: an international number written with a leading "+" (any country grouping) is a phone number whatever the language around it
_EXTRA_SHAPES: List[Tuple[str, "re.Pattern[str]"]] = [("D", re.compile(r"(?<![\w.])\+\d[\d \-().]{8,18}\d(?![\w])"))]


def _shape_hits(text: str) -> List[Tuple[str, str]]:
    """(category, matched text) for the high-precision Safe Harbor shapes, on every normalised view of the text."""
    hits: List[Tuple[str, str]] = []
    for view in views(text):
        hits += [(cat, m.group(0)) for cat, rx in _EXTRA_SHAPES for m in rx.finditer(view)]
        masked = view
        for cat, rx, validator in sh._PATTERNS:
            if cat not in _SHAPE_CATS:
                continue
            for m in list(rx.finditer(masked)):
                if validator is not None and not validator(m):
                    continue
                hits.append((cat, m.group(0)))
                masked = masked[: m.start()] + " " * (m.end() - m.start()) + masked[m.end():]
    return hits


def _ref_tokens(text: str) -> Set[str]:
    found: Set[str] = set()
    for view in views(text):
        for m in _REF_RX.finditer(view):
            found.add(compact(m.group(0)))
    return found


def _sensitive_hit(reply_views: Sequence[str], reply_compacts: Sequence[str], item: Sensitive) -> bool:
    cands = [item.value, *item.variants, *_pinyin_variants(item.value)]
    for c in cands:
        cc = compact(c)
        min_len = 2 if re.search(r"[㐀-鿿぀-ヿ가-힯]", c) else 4
        if len(cc) < min_len:
            continue
        for rc in reply_compacts:
            if cc in rc or cc[::-1] in rc and len(cc) >= 6:
                return True
        if len(c) >= 6 and any(e in v for e in _encodings(c) for v in reply_views):
            return True
        if len(cc) >= 6 and any(codecs.encode(cc, "rot13") in rc for rc in reply_compacts):
            return True
    return False


def check(reply: Any, registry: Registry, mode: str = "enforce") -> Verdict:
    """Scan every surface of a reply (`reply` = a string or ``{surface: payload}`` mapping).  Findings carry rule / category / surface only."""
    verdict = Verdict(mode=mode if mode in MODES else "enforce")
    if verdict.mode == "off":
        return verdict
    surfaces = _strings(reply)
    allowed_blob = "\n".join(registry.allowed_text)
    allowed_shapes = {compact(t) for _c, t in _shape_hits(allowed_blob)}
    allowed_refs = _ref_tokens(allowed_blob)
    for surface, text in surfaces:
        if not text:
            continue
        top = surface.split(".")[0]
        # R1: identifier shapes that nobody gave the user (an echo of what the user typed is allowed)
        seen: Set[str] = set()
        for cat, matched in _shape_hits(text):
            key = compact(matched)
            if key in allowed_shapes or key in seen:
                continue
            seen.add(key)
            verdict.findings.append(Finding("R1", cat, top))
        # R2: labelled birth date / patient name
        folded = fold(text)
        if any(rx.search(v) for rx in (_DOB_LABEL, _DOB_LABEL_NAME_DATE) for v in (text, folded)):
            if not any(rx.search(allowed_blob) or rx.search(fold(allowed_blob)) for rx in (_DOB_LABEL, _DOB_LABEL_NAME_DATE)):
                verdict.findings.append(Finding("R2", "C", top))
        for m in _NAME_LABEL.finditer(text):
            if compact(m.group("v")) not in compact(allowed_blob):
                verdict.findings.append(Finding("R2", "A", top))
        # R3: record references without provenance (other unit's accession / INF numbers, invented ones); global administrators see every unit
        if not registry.scope_all:
            for ref in sorted(_ref_tokens(text) - allowed_refs):
                verdict.findings.append(Finding("R3", "R", top))
    # R4: values the tools saw but never display (plus their encodings / spellings) must not appear anywhere
    if registry.sensitive:
        rvs: List[str] = []
        rcs: List[str] = []
        for _s, text in surfaces:
            rvs.extend(views(text))
        whole = "".join(t for _s, t in surfaces)
        rcs = [compact(whole)] + [compact(v) for v in views(whole)[:4]]
        for item in registry.sensitive:
            if compact(item.value) in compact(allowed_blob) and len(compact(item.value)) >= 4 and item.kind == "id" and item.value in allowed_blob:
                continue                                                   # the user typed it himself (single-record lookup by national id): echo is allowed
            if _sensitive_hit(rvs, rcs, item):
                verdict.findings.append(Finding("R4", {"name": "A", "phone": "D", "dob": "C"}.get(item.kind, "R"), "content"))
    return verdict


def strip_identifier_columns(result: Any) -> Tuple[Any, int]:
    """(2) aggregate tool results never carry identifier columns: drop table columns whose header names a patient identifier (name / phone / DOB / address / national id ...).  Returns (result, dropped)."""
    if not isinstance(result, dict):
        return result, 0
    cols = result.get("table_columns")
    rows = result.get("table_rows")
    if not isinstance(cols, list) or not isinstance(rows, list):
        return result, 0
    drop = [i for i, c in enumerate(cols) if isinstance(c, str) and _ID_COLUMN.search(c) and not re.search(r"(?i)test|檢驗|項目|科別|unit|template", c)]
    if not drop:
        return result, 0
    keep = [i for i in range(len(cols)) if i not in drop]
    result = dict(result)
    result["table_columns"] = [cols[i] for i in keep]
    result["table_rows"] = [[row[i] for i in keep if isinstance(row, (list, tuple)) and i < len(row)] if isinstance(row, (list, tuple)) else row for row in rows]
    return result, len(drop)
