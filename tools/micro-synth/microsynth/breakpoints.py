"""SYNTHETIC breakpoints (version SYNTH-CLSI-like-2026).

SYNTHETIC / NON-CLINICAL / TEST USE ONLY. Numbers are loosely CLSI-shaped but were designed
independently and deliberately offset from any real table; they are not signed off by anyone
and must never be used for clinical interpretation.
"""
from __future__ import annotations

import re

VERSION = "SYNTH-CLSI-like-2026"
DISCLAIMER = "合成、非臨床、僅供測試 (SYNTHETIC, NON-CLINICAL, TEST USE ONLY; not clinically validated)"

LADDER = [0.06, 0.12, 0.25, 0.5, 1, 2, 4, 8, 16, 32, 64, 128, 256]

# code -> (display name, WHONET-style abx code (unverified vs micro_whonet_antibiotic), class)
ANTIBIOTICS = {
    "AMP": ("Ampicillin", "AMP", "penicillin"),
    "AMC": ("Amoxicillin/Clavulanate", "AMC", "penicillin+BLI"),
    "SAM": ("Ampicillin/Sulbactam", "SAM", "penicillin+BLI"),
    "TZP": ("Piperacillin/Tazobactam", "TZP", "penicillin+BLI"),
    "PEN": ("Penicillin", "PEN", "penicillin"),
    "OXA": ("Oxacillin", "OXA", "penicillinase-stable penicillin"),
    "FOX": ("Cefoxitin screen", "FOX", "cephamycin"),
    "CFZ": ("Cefazolin", "CFZ", "cephalosporin-1"),
    "CRO": ("Ceftriaxone", "CRO", "cephalosporin-3"),
    "CTX": ("Cefotaxime", "CTX", "cephalosporin-3"),
    "CAZ": ("Ceftazidime", "CAZ", "cephalosporin-3"),
    "FEP": ("Cefepime", "FEP", "cephalosporin-4"),
    "ETP": ("Ertapenem", "ETP", "carbapenem"),
    "IPM": ("Imipenem", "IPM", "carbapenem"),
    "MEM": ("Meropenem", "MEM", "carbapenem"),
    "GEN": ("Gentamicin", "GEN", "aminoglycoside"),
    "GEH": ("Gentamicin high-level", "GEH", "aminoglycoside"),
    "AMK": ("Amikacin", "AMK", "aminoglycoside"),
    "CIP": ("Ciprofloxacin", "CIP", "fluoroquinolone"),
    "LVX": ("Levofloxacin", "LVX", "fluoroquinolone"),
    "SXT": ("Trimethoprim/Sulfamethoxazole", "SXT", "folate-pathway"),
    "CST": ("Colistin", "COL", "polymyxin"),
    "ERY": ("Erythromycin", "ERY", "macrolide"),
    "CLI": ("Clindamycin", "CLI", "lincosamide"),
    "VAN": ("Vancomycin", "VAN", "glycopeptide"),
    "TEC": ("Teicoplanin", "TEC", "glycopeptide"),
    "LNZ": ("Linezolid", "LNZ", "oxazolidinone"),
    "DAP": ("Daptomycin", "DAP", "lipopeptide"),
    "TCY": ("Tetracycline", "TCY", "tetracycline"),
    "NIT": ("Nitrofurantoin", "NIT", "nitrofuran"),
}

PANELS = {
    "ENTEROBACTERALES": ["AMP", "AMC", "CFZ", "CRO", "CTX", "CAZ", "FEP", "TZP", "ETP", "IPM", "MEM", "GEN", "AMK",
                         "CIP", "LVX", "SXT"],
    "PSEUDOMONAS": ["CAZ", "FEP", "TZP", "IPM", "MEM", "AMK", "GEN", "CIP", "LVX", "CST"],
    "ACINETOBACTER": ["SAM", "CAZ", "FEP", "TZP", "IPM", "MEM", "AMK", "GEN", "CIP", "LVX", "SXT", "CST"],
    "STAPHYLOCOCCUS": ["PEN", "OXA", "FOX", "ERY", "CLI", "SXT", "VAN", "LNZ", "DAP", "TCY"],
    "ENTEROCOCCUS": ["AMP", "VAN", "TEC", "LNZ", "GEH", "NIT"],   # NIT: urine only
}

# (s_max, r_min); s_max None => S undefined (colistin: I/R only). Values between => I.
_BP = {
    "ENTEROBACTERALES": {
        "AMP": (4, 16), "AMC": (8, 16), "CFZ": (1, 4), "CRO": (1, 2), "CTX": (1, 2), "CAZ": (4, 8), "FEP": (2, 8),
        "TZP": (8, 32), "ETP": (0.25, 1), "IPM": (0.5, 4), "MEM": (0.5, 2), "GEN": (2, 8), "AMK": (8, 32),
        "CIP": (0.12, 0.5), "LVX": (0.25, 1), "SXT": (1, 8),
    },
    "PSEUDOMONAS": {
        "TZP": (16, 64), "CAZ": (8, 16), "FEP": (8, 16), "IPM": (2, 4), "MEM": (2, 4), "AMK": (16, 32),
        "GEN": (4, 8), "CIP": (0.5, 1), "LVX": (1, 2), "CST": (None, 8),
    },
    "ACINETOBACTER": {
        "SAM": (8, 16), "TZP": (16, 64), "CAZ": (8, 16), "FEP": (8, 16), "IPM": (2, 4), "MEM": (2, 4),
        "AMK": (16, 32), "GEN": (4, 8), "CIP": (1, 2), "LVX": (2, 4), "SXT": (2, 8), "CST": (None, 8),
    },
    "STAPHYLOCOCCUS": {
        "PEN": (0.12, 0.5), "OXA": (2, 8), "ERY": (0.5, 4), "CLI": (0.5, 2), "SXT": (2, 8), "VAN": (2, 8),
        "LNZ": (4, 16), "DAP": (1, 4), "TCY": (4, 16),
    },
    "ENTEROCOCCUS": {
        "AMP": (8, 32), "VAN": (4, 16), "TEC": (8, 32), "LNZ": (2, 4), "GEH": (128, 256), "NIT": (32, 64),
    },
}
# disk zone (mm): (s_min, r_max): zone>=s_min -> S ; zone<=r_max -> R ; else I
_ZONE = {
    "ENTEROBACTERALES": {"AMP": (15, 12), "CRO": (24, 18), "CAZ": (21, 16), "FEP": (24, 18), "ETP": (22, 18),
                         "IPM": (22, 18), "MEM": (22, 18), "GEN": (17, 13), "AMK": (18, 14), "CIP": (27, 22),
                         "LVX": (24, 18), "SXT": (18, 12)},
    "PSEUDOMONAS": {"CAZ": (19, 14), "FEP": (19, 14), "IPM": (19, 15), "MEM": (19, 15), "GEN": (15, 12),
                    "AMK": (17, 13), "CIP": (25, 19), "LVX": (21, 15)},
    "ACINETOBACTER": {"SAM": (17, 13), "CAZ": (19, 14), "FEP": (19, 14), "IPM": (19, 15), "MEM": (19, 15),
                      "GEN": (15, 12), "CIP": (22, 17)},
    "STAPHYLOCOCCUS": {"ERY": (24, 14), "CLI": (22, 15), "SXT": (17, 12), "TCY": (20, 13)},
    "ENTEROCOCCUS": {"AMP": (18, 15), "VAN": (16, 13)},
}
# instrument reporting range per drug (low, high): MIC <= low -> "<=low", MIC >= high -> ">=high"
RANGE = {
    "AMP": (2, 32), "AMC": (2, 32), "SAM": (2, 32), "CFZ": (1, 64), "CRO": (0.25, 64), "CTX": (0.25, 64),
    "CAZ": (1, 64), "FEP": (0.5, 32), "TZP": (4, 128), "ETP": (0.12, 8), "IPM": (0.25, 16), "MEM": (0.25, 16),
    "GEN": (1, 16), "AMK": (4, 64), "CIP": (0.12, 4), "LVX": (0.12, 8), "SXT": (0.5, 16), "CST": (0.5, 16),
    "PEN": (0.06, 8), "OXA": (0.25, 32), "ERY": (0.25, 8), "CLI": (0.25, 4), "VAN": (0.5, 32), "TEC": (0.5, 32),
    "LNZ": (1, 32), "DAP": (0.25, 8), "TCY": (1, 32), "GEH": (32, 256), "NIT": (16, 256),
}
# organism-key -> drugs for which resistance is intrinsic (should never be reported S)
INTRINSIC_R = {"kpn": ["AMP"], "ecl": ["AMP", "AMC", "CFZ"], "mmo": ["AMP", "AMC", "CFZ"]}
# organism-key -> drugs whose MIC is naturally elevated without being acquired carbapenem resistance
ELEVATED_NOT_CRE = {"pmi": ["IPM"], "mmo": ["IPM"]}
# organism-key -> drugs that are not tested (e.g. P. aeruginosa is not tested against ertapenem)
NOT_TESTED = {"pae": ["ETP", "CRO", "CTX", "AMP", "AMC", "CFZ"], "aba": ["ETP", "CRO", "CTX"]}
SCREENS = {"FOX": {"POS": "R", "NEG": "S", "organism_group": "STAPHYLOCOCCUS"}}

_MIC_RE = re.compile(r"^\s*(>=|<=|>|<|=)?\s*([0-9]*\.?[0-9]+)\s*$")


def _check():
    for g, tbl in _BP.items():
        for d, (s, r) in tbl.items():
            lo, hi = RANGE[d]
            assert lo in LADDER and hi in LADDER and (s is None or s in LADDER) and r in LADDER, (g, d)
            assert s is None or lo <= s, (g, d, "range low above S breakpoint")
            assert hi >= r, (g, d, "range high below R breakpoint")
            assert s is None or s < r
    for g, drugs in PANELS.items():
        for d in drugs:
            assert d == "FOX" or d in _BP[g], (g, d)


_check()


def parse_mic(text):
    """'<=0.5' -> ('<=', 0.5); '4' -> ('=', 4.0); returns None for non-numeric (screens)."""
    m = _MIC_RE.match(str(text or ""))
    if not m:
        return None
    return (m.group(1) or "="), float(m.group(2))


def bp_for(group: str, code: str):
    ent = _BP.get(group, {}).get(code)
    return None if ent is None else {"s_max": ent[0], "r_min": ent[1]}


def derive_sir(group: str, code: str, op: str, value: float):
    """MIC (with operator) -> S/I/R via synthetic breakpoints; None if not determinable."""
    bp = bp_for(group, code)
    if bp is None:
        return None
    s, r = bp["s_max"], bp["r_min"]
    if op == ">":
        op, value = ">=", next((x for x in LADDER if x > value), value * 2)
    elif op == "<":
        op, value = "<=", max([x for x in LADDER if x < value] or [LADDER[0]])
    if op == "=":
        if value >= r:
            return "R"
        if s is not None and value <= s:
            return "S"
        return "I"
    if op == ">=":
        if value >= r:
            return "R"
        return None
    if op == "<=":
        if s is not None and value <= s:
            return "S"
        if s is None and value < r:
            return "I"
        return None
    return None


def derive_from_zone(group: str, code: str, zone_mm: float):
    z = _ZONE.get(group, {}).get(code)
    if z is None:
        return None
    s_min, r_max = z
    if zone_mm >= s_min:
        return "S"
    if zone_mm <= r_max:
        return "R"
    return "I"


def screen_to_sir(code: str, text: str):
    return SCREENS.get(code, {}).get(str(text).upper())


def mic_text(code: str, value: float):
    lo, hi = RANGE[code]
    f = _fmt(value)
    if value <= lo:
        return "<=" + _fmt(lo)
    if value >= hi:
        return ">=" + _fmt(hi)
    return f


def _fmt(v):
    return str(int(v)) if float(v).is_integer() else repr(float(v))


def as_json() -> dict:
    groups = {}
    for g, drugs in PANELS.items():
        ent = {}
        for d in drugs:
            name, whonet, cls = ANTIBIOTICS[d]
            if d == "FOX":
                ent[d] = {"antibiotic": name, "whonet_abx_code": whonet, "method": "SCREEN",
                          "pos_means": "R", "neg_means": "S"}
                continue
            bp = bp_for(g, d)
            e = {"antibiotic": name, "whonet_abx_code": whonet, "method": "MIC", "units": "mg/L",
                 "s_max": bp["s_max"], "r_min": bp["r_min"], "instrument_range": list(RANGE[d]),
                 "note": "I/R only: no S category (simplified)" if bp["s_max"] is None else ""}
            z = _ZONE.get(g, {}).get(d)
            if z:
                e["disk"] = {"units": "mm", "s_min": z[0], "r_max": z[1]}
            ent[d] = e
        groups[g] = ent
    return {
        "_disclaimer": DISCLAIMER,
        "version": VERSION,
        "authority": "SYNTHETIC",
        "rule": "S if MIC<=s_max; R if MIC>=r_min; otherwise I. s_max=null => never S. Disk: S if zone>=s_min; "
                "R if zone<=r_max; otherwise I. Screens: POS=R, NEG=S.",
        "mic_ladder": LADDER,
        "organism_groups": {"ENTEROBACTERALES": ["ecoli", "kpn", "ecl", "pmi", "mmo"], "PSEUDOMONAS": ["pae"],
                            "ACINETOBACTER": ["aba"], "STAPHYLOCOCCUS": ["sau", "cons"],
                            "ENTEROCOCCUS": ["efa", "efm"]},
        "breakpoints": groups,
        "intrinsic_resistance": INTRINSIC_R,
        "elevated_mic_not_acquired_resistance": ELEVATED_NOT_CRE,
        "not_tested": NOT_TESTED,
    }
