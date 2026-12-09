"""Deterministic AST review rules (Phase 0, synthetic data only).

SAFETY CONTRACT
- Pure functions: no DB access, no connection objects, no network, no writes to OE.
- Output is a *review prompt* for a human technologist ("複核提示"), never a drug
  recommendation, dose or duration. Every result carries a disclaimer and
  "pending technologist confirmation".
- Breakpoints come from an injected provider; tonight's implementation reads the
  micro-synth synthetic table (``SYNTH-CLSI-like-2026``), which is NOT clinical.
- Screens are phenotype screens, not confirmatory tests. Field names use
  ``screen`` / ``suspected`` (never ``detected`` / ``confirmed``).
- Rules for ESBL/CRE have NOT been signed off by infection control (unverified).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Protocol, Sequence, Tuple

RULE_VERSION = "ast-rules@0.1.0"

DISCLAIMER_ZH = "表型篩檢／複核提示，非確認試驗，不構成用藥建議；結果須由醫檢師複核。"
DISCLAIMER_EN = (
    "Phenotype screen / review prompt only; not a confirmatory test and not treatment advice. "
    "Pending technologist confirmation."
)
PENDING_ZH = "待醫檢師確認"
ESBL_WORDING_ZH = "ESBL 疑似（可能是 ESBL 或 AmpC，需確認試驗）"
ESBL_WORDING_EN = "ESBL suspected (may be ESBL or AmpC; confirmatory test required)"

MDRO_CLASSES = ("mrsa", "vre", "cre", "esbl", "crpa", "crab")
CLASS_LABEL = {"mrsa": "MRSA", "vre": "VRE", "cre": "CRE", "esbl": "ESBL", "crpa": "CRPA", "crab": "CRAB"}
# Which classes an analyzer "expert flag" can express.
ANALYZER_FLAG_CLASSES = ("mrsa", "vre", "cre", "esbl")

# Applicable organisms (whonet-style organism keys) per class.
CLASS_ORGANISMS = {
    "mrsa": {"sau"},
    "vre": {"efa", "efm"},
    "cre": {"ecoli", "kpn", "ecl", "pmi", "mmo", "pro", "prv"},
    "esbl": {"ecoli", "kpn", "pmi"},
    "crpa": {"pae"},
    "crab": {"aba"},
}
_CARBAPENEMS = ("ETP", "IPM", "MEM", "DOR")
_CEPH3 = ("CRO", "CTX", "CAZ")
# Proteus / Morganella / Providencia: intrinsically reduced imipenem susceptibility.
_IPM_INTRINSIC_ORGS = {"pmi", "mmo", "pro", "prv"}
_IPM_INTRINSIC_NAMES = ("proteus", "morganella", "providencia")


# --------------------------------------------------------------------------- providers
class BreakpointProvider(Protocol):
    version: str

    def lookup(self, group: str, code: str) -> Optional[Dict[str, Any]]: ...
    def group_of(self, organism_key: str) -> Optional[str]: ...
    def is_intrinsic_resistant(self, organism_key: str, code: str) -> bool: ...
    def ladder(self) -> Sequence[float]: ...


class SyntheticBreakpointProvider:
    """Reads micro-synth ``breakpoints_synthetic.json`` (synthetic, non-clinical)."""

    def __init__(self, path: str | Path) -> None:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        self.version: str = str(data["version"])
        self._bp: Dict[str, Dict[str, Any]] = data["breakpoints"]
        self._intrinsic: Dict[str, List[str]] = data.get("intrinsic_resistance", {})
        self._ladder = [float(x) for x in data.get("mic_ladder", [])]
        self._groups: Dict[str, str] = {}
        for g, keys in (data.get("organism_groups") or {}).items():
            for k in keys:
                self._groups[k] = g

    def lookup(self, group: str, code: str) -> Optional[Dict[str, Any]]:
        return (self._bp.get(group) or {}).get(code)

    def group_of(self, organism_key: str) -> Optional[str]:
        return self._groups.get(organism_key)

    def is_intrinsic_resistant(self, organism_key: str, code: str) -> bool:
        return code in self._intrinsic.get(organism_key, [])

    def ladder(self) -> Sequence[float]:
        return self._ladder


# --------------------------------------------------------------------------- inputs
@dataclass
class ReadingInput:
    antibiotic_code: str
    method: str  # MIC | DISK | SCREEN
    raw_text: Optional[str] = None
    disk_mm: Optional[float] = None
    instrument_sir: Optional[str] = None
    override_sir: Optional[str] = None
    reported_sir: Optional[str] = None  # final value in the report


@dataclass
class IsolateInput:
    isolate_id: str
    organism_key: str
    organism_name: str = ""
    is_yeast: bool = False
    readings: List[ReadingInput] = field(default_factory=list)
    analyzer_flags: List[str] = field(default_factory=list)  # instrument expert flags
    report_flags: List[str] = field(default_factory=list)  # tags / text markers in the report
    confirm_tests: List[Dict[str, Any]] = field(default_factory=list)


@dataclass
class Finding:
    rule_id: str
    kind: str
    antibiotic: Optional[str]
    message_zh: str
    message_en: str
    mdro_class: Optional[str] = None
    rule_version: str = RULE_VERSION

    def to_dict(self) -> Dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "rule_version": self.rule_version,
            "kind": self.kind,
            "antibiotic": self.antibiotic,
            "mdro_class": self.mdro_class,
            "message_zh": self.message_zh,
            "message_en": self.message_en,
            "status": PENDING_ZH,
        }


# --------------------------------------------------------------------------- MIC / SIR
_MIC_RE = re.compile(r"^\s*(<=|>=|<|>|=)?\s*([0-9]*\.?[0-9]+)\s*$")


def parse_mic(text: Any) -> Optional[Tuple[str, float]]:
    """'<=0.5' -> ('<=', 0.5); '4' -> ('=', 4.0); non-numeric -> None."""
    m = _MIC_RE.match(str(text if text is not None else ""))
    if not m:
        return None
    return (m.group(1) or "="), float(m.group(2))


def _derive_mic(bp: Dict[str, Any], op: str, value: float, ladder: Sequence[float]) -> Optional[str]:
    s, r = bp.get("s_max"), bp.get("r_min")
    if op == ">":  # strictly above value -> at least the next ladder step
        nxt = [x for x in ladder if x > value]
        op, value = ">=", (nxt[0] if nxt else value * 2)
    elif op == "<":
        prv = [x for x in ladder if x < value]
        op, value = "<=", (prv[-1] if prv else value / 2)
    if op == "=":
        if r is not None and value >= r:
            return "R"
        if s is not None and value <= s:
            return "S"
        return "I"
    if op == ">=":
        # a lower bound can only prove R; anything else is undeterminable
        return "R" if (r is not None and value >= r) else None
    if op == "<=":
        if s is not None and value <= s:
            return "S"
        if s is None and r is not None and value < r:
            return "I"
        return None
    return None


def derive_sir(
    provider: BreakpointProvider,
    group: str,
    code: str,
    *,
    mic_text: Any = None,
    disk_mm: Optional[float] = None,
    screen: Optional[str] = None,
) -> Optional[str]:
    """Derive S/I/R from MIC (censored allowed), disk zone or a POS/NEG screen.

    Returns None when not determinable (no breakpoint, non-numeric, censored value
    that cannot decide the category).
    """
    if screen is not None:
        sc = str(screen).strip().upper()
        return {"POS": "R", "POSITIVE": "R", "NEG": "S", "NEGATIVE": "S"}.get(sc)
    bp = provider.lookup(group, code)
    if bp is None:
        return None
    if mic_text is not None:
        parsed = parse_mic(mic_text)
        if parsed is None:
            return None
        return _derive_mic(bp, parsed[0], parsed[1], provider.ladder())
    if disk_mm is not None:
        d = bp.get("disk")
        if not d:
            return None
        if disk_mm >= d["s_min"]:
            return "S"
        if disk_mm <= d["r_max"]:
            return "R"
        return "I"
    return None


def _reading_derived(provider: BreakpointProvider, group: str, rd: ReadingInput) -> Optional[str]:
    m = (rd.method or "").upper()
    if m == "SCREEN":
        return derive_sir(provider, group, rd.antibiotic_code, screen=rd.raw_text)
    if m == "DISK":
        return derive_sir(provider, group, rd.antibiotic_code, disk_mm=rd.disk_mm)
    return derive_sir(provider, group, rd.antibiotic_code, mic_text=rd.raw_text)


def _group(provider: BreakpointProvider, iso: IsolateInput) -> Optional[str]:
    return provider.group_of(iso.organism_key)


def _is_ipm_intrinsic(iso: IsolateInput) -> bool:
    return iso.organism_key in _IPM_INTRINSIC_ORGS or any(
        iso.organism_name.lower().startswith(n) for n in _IPM_INTRINSIC_NAMES
    )


# --------------------------------------------------------------------------- validate
def validate_interpretation(provider: BreakpointProvider, iso: IsolateInput) -> List[Finding]:
    """Per-reading checks. Warns only on S<->R contradictions (I never warns),
    on intrinsic resistance reported S, on technologist overrides that differ from
    the instrument, and on screen-vs-MIC contradictions (cefoxitin screen vs oxacillin)."""
    if iso.is_yeast:
        return []
    group = _group(provider, iso)
    if group is None:
        return []
    out: List[Finding] = []
    derived_by_code: Dict[str, Optional[str]] = {}
    for rd in iso.readings:
        derived = _reading_derived(provider, group, rd)
        derived_by_code[rd.antibiotic_code] = derived
        code = rd.antibiotic_code
        for who, val in (("instrument", rd.instrument_sir), ("reported", rd.reported_sir)):
            if derived in ("S", "R") and val in ("S", "R") and val != derived:
                out.append(
                    Finding(
                        "AST-SR-CONTRADICT",
                        f"{who}_vs_derived",
                        code,
                        f"{code}：{'儀器' if who == 'instrument' else '報告'}值 {val} 與依 MIC／紙錠推導值 {derived} 矛盾（S↔R），請複核。",
                        f"{code}: {who} value {val} contradicts derived {derived} (S<->R); please review.",
                    )
                )
        if rd.override_sir and rd.instrument_sir and rd.override_sir != rd.instrument_sir:
            out.append(
                Finding(
                    "AST-OVERRIDE-DIFF",
                    "override_differs",
                    code,
                    f"{code}：人工覆寫（{rd.override_sir}）與儀器值（{rd.instrument_sir}）不同，請確認覆寫理由。",
                    f"{code}: technologist override ({rd.override_sir}) differs from instrument ({rd.instrument_sir}); confirm reason.",
                )
            )
        if provider.is_intrinsic_resistant(iso.organism_key, code) and "S" in (rd.reported_sir, rd.instrument_sir):
            out.append(
                Finding(
                    "AST-INTRINSIC-S",
                    "intrinsic_reported_S",
                    code,
                    f"{code}：此菌種對該藥有內生性抗藥，但報告為 S，請複核。",
                    f"{code}: organism is intrinsically resistant to this agent but reported S; please review.",
                )
            )
    fox = next((r for r in iso.readings if r.antibiotic_code == "FOX" and (r.method or "").upper() == "SCREEN"), None)
    oxa = next((r for r in iso.readings if r.antibiotic_code == "OXA"), None)
    if fox is not None and oxa is not None and derived_by_code.get("FOX") == "R":
        if "S" in (oxa.reported_sir, derived_by_code.get("OXA")):
            out.append(
                Finding(
                    "AST-FOX-OXA",
                    "screen_vs_mic",
                    "OXA",
                    "cefoxitin screen 陽性，但 oxacillin 為 S，兩者不一致，請複核（MRSA 表型篩檢）。",
                    "Cefoxitin screen positive but oxacillin is S; inconsistent, please review (MRSA phenotype screen).",
                    mdro_class="mrsa",
                )
            )
    return out


# --------------------------------------------------------------------------- MDRO screen
def _best_sir(provider: BreakpointProvider, group: str, iso: IsolateInput, code: str) -> Optional[str]:
    """Raw-evidence derived value first; fall back to reported value only if not derivable."""
    for rd in iso.readings:
        if rd.antibiotic_code == code:
            d = _reading_derived(provider, group, rd)
            if d is not None:
                return d
            return rd.reported_sir if rd.reported_sir in ("S", "I", "R") else None
    return None


def screen_mdro(provider: BreakpointProvider, iso: IsolateInput) -> Dict[str, Dict[str, Any]]:
    """Phenotype screen for MRSA/VRE/CRE/ESBL/CRPA/CRAB. Yeast -> not run."""
    res: Dict[str, Dict[str, Any]] = {}
    if iso.is_yeast:
        for c in MDRO_CLASSES:
            res[c] = _entry(c, "not_applicable", [], reason="yeast: antibacterial rules not run")
        return res
    group = _group(provider, iso)
    for c in MDRO_CLASSES:
        if group is None or iso.organism_key not in CLASS_ORGANISMS[c]:
            res[c] = _entry(c, "not_applicable", [])
            continue
        sir = {code: _best_sir(provider, group, iso, code) for code in set(_CARBAPENEMS + _CEPH3 + ("OXA", "FOX", "VAN"))}
        ev: List[Dict[str, str]] = []
        status = "negative"
        if c == "mrsa":
            ev = [{"antibiotic": k, "sir": "R"} for k in ("OXA", "FOX") if sir[k] == "R"]
            status = "positive" if ev else ("negative" if any(sir[k] == "S" for k in ("OXA", "FOX")) else "indeterminate")
        elif c == "vre":
            ev = [{"antibiotic": "VAN", "sir": "R"}] if sir["VAN"] == "R" else []
            status = "positive" if ev else ("negative" if sir["VAN"] else "indeterminate")
        elif c in ("cre", "crpa", "crab"):
            codes = _CARBAPENEMS if c == "cre" else ("IPM", "MEM", "DOR")
            r_codes = [k for k in codes if sir.get(k) == "R"]
            if c == "cre" and _is_ipm_intrinsic(iso):
                r_codes = [k for k in r_codes if k != "IPM"]  # intrinsic reduced imipenem susceptibility
            ev = [{"antibiotic": k, "sir": "R"} for k in r_codes]
            tested = [k for k in codes if sir.get(k)]
            status = "positive" if ev else ("negative" if tested else "indeterminate")
        elif c == "esbl":
            cre_pos = any(sir.get(k) == "R" for k in _CARBAPENEMS if not (k == "IPM" and _is_ipm_intrinsic(iso)))
            r_codes = [k for k in _CEPH3 if sir.get(k) == "R"]
            ev = [{"antibiotic": k, "sir": "R"} for k in r_codes]
            if r_codes and not cre_pos:
                status = "positive"
            else:
                ev = [] if cre_pos else ev
                status = "negative" if any(sir.get(k) for k in _CEPH3) else "indeterminate"
        res[c] = _entry(c, status, ev)
    return res


def _entry(c: str, status: str, evidence: List[Dict[str, str]], reason: str = "") -> Dict[str, Any]:
    e: Dict[str, Any] = {
        "mdro_class": c,
        "label": CLASS_LABEL[c],
        "screen": status,  # positive | negative | indeterminate | not_applicable
        "suspected": status == "positive",
        "evidence": evidence,
        "rule_id": f"MDRO-{CLASS_LABEL[c]}-SCREEN",
        "rule_version": RULE_VERSION,
        "needs_confirmation": status == "positive",
        "status": PENDING_ZH,
    }
    if c == "esbl" and status == "positive":
        e["wording_zh"], e["wording_en"] = ESBL_WORDING_ZH, ESBL_WORDING_EN
    elif status == "positive":
        e["wording_zh"] = f"{CLASS_LABEL[c]} 疑似（表型篩檢，需確認）"
        e["wording_en"] = f"{CLASS_LABEL[c]} suspected (phenotype screen; confirmation required)"
    if reason:
        e["reason"] = reason
    return e


# --------------------------------------------------------------------------- concordance
def _norm_flags(flags: Iterable[str]) -> set:
    return {str(f).strip().upper() for f in flags or []}


def concordance(provider: BreakpointProvider, iso: IsolateInput) -> Dict[str, Any]:
    """Three-way comparison per class: instrument expert flag vs report text marker vs MIC-derived screen."""
    if iso.is_yeast:
        return {"classes": {}, "findings": [], "skipped": "yeast"}
    screen = screen_mdro(provider, iso)
    af, rf = _norm_flags(iso.analyzer_flags), _norm_flags(iso.report_flags)
    classes: Dict[str, Dict[str, Any]] = {}
    findings: List[Finding] = []
    for c in MDRO_CLASSES:
        s = screen[c]["screen"]
        if s == "not_applicable":
            continue
        lab = CLASS_LABEL[c]
        derived = True if s == "positive" else (False if s == "negative" else None)
        analyzer = (lab in af) if c in ANALYZER_FLAG_CLASSES else None
        text = lab in rf
        agree = all(v == derived for v in (analyzer, text) if v is not None) if derived is not None else True
        classes[c] = {"derived": derived, "analyzer_flag": analyzer, "report_text": text, "agree": agree}
        if derived is None:
            continue
        wording = ESBL_WORDING_ZH if c == "esbl" else f"{lab}"
        if analyzer is True and derived is False:
            findings.append(Finding("AST-CONC-FLAG-UNSUPPORTED", "analyzer_flag_unsupported", None,
                f"儀器標記 {lab}，但 MIC／紙錠推導不支持，請複核。",
                f"Instrument flagged {lab} but MIC/disk-derived screen does not support it; please review.", c))
        if analyzer is False and derived is True:
            findings.append(Finding("AST-CONC-FLAG-MISSING", "analyzer_flag_missing", None,
                f"MIC／紙錠推導為 {wording}，但儀器未標記，請複核。",
                f"MIC/disk-derived screen suggests {lab} but the instrument did not flag it; please review.", c))
        if text and derived is False:
            findings.append(Finding("AST-CONC-TEXT-UNSUPPORTED", "report_text_unsupported", None,
                f"報告文字標記 {lab}，但 MIC／紙錠證據不支持，請複核。",
                f"Report text marks {lab} but MIC/disk evidence does not support it; please review.", c))
        if (not text) and derived is True:
            findings.append(Finding("AST-CONC-TEXT-MISSING", "report_text_missing", None,
                f"MIC／紙錠推導為 {wording}，但報告文字未標記，請複核。",
                f"MIC/disk-derived screen suggests {lab} but the report text lacks the marker; please review.", c))
    return {"classes": classes, "findings": findings}


def review_isolate(provider: BreakpointProvider, iso: IsolateInput) -> Dict[str, Any]:
    """Run all rules on one isolate. Returns plain dicts (JSON-serialisable) with disclaimer."""
    findings = validate_interpretation(provider, iso)
    conc = concordance(provider, iso)
    findings = findings + list(conc["findings"])
    return {
        "isolate_id": iso.isolate_id,
        "rule_version": RULE_VERSION,
        "breakpoint_version": provider.version,
        "findings": [f.to_dict() for f in findings],
        "mdro_screen": screen_mdro(provider, iso),
        "concordance": conc["classes"],
        "skipped": conc.get("skipped"),
        "disclaimer_zh": DISCLAIMER_ZH,
        "disclaimer_en": DISCLAIMER_EN,
        "status": PENDING_ZH,
    }


# --------------------------------------------------------------------------- metrics
def sensitivity_specificity(pairs: Iterable[Tuple[bool, bool]]) -> Dict[str, Any]:
    """pairs of (truth_positive, predicted_positive). Undefined ratios -> None."""
    tp = fp = tn = fn = 0
    for t, p in pairs:
        if t and p:
            tp += 1
        elif t and not p:
            fn += 1
        elif p:
            fp += 1
        else:
            tn += 1
    return {
        "tp": tp, "fp": fp, "tn": tn, "fn": fn,
        "sensitivity": (tp / (tp + fn)) if (tp + fn) else None,
        "specificity": (tn / (tn + fp)) if (tn + fp) else None,
    }
