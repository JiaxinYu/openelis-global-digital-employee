"""Phenotype-conditioned MIC / zone generation (synthetic)."""
from __future__ import annotations

import math

from . import breakpoints as B

_IDX = {v: i for i, v in enumerate(B.LADDER)}

# model[(org_key, category)][drug] = (pR, pI) ; remaining probability is S.
# Extra: SHIFT[(org_key,category)][drug] = ladder steps above r_min used as the centre of R draws.


def _m(**kw):
    return {k: (v if isinstance(v, tuple) else (float(v), 0.0)) for k, v in kw.items()}


def _upd(base, **kw):
    d = dict(base)
    d.update(_m(**kw))
    return d


_ECOLI_WT = _m(AMP=0.55, AMC=0.12, CFZ=0.20, CRO=(0, 0), CTX=(0, 0), CAZ=(0, 0.01), FEP=(0, 0.01), TZP=0.02,
               ETP=(0, 0), IPM=(0, 0), MEM=(0, 0), GEN=0.12, AMK=0.01, CIP=0.25, LVX=0.25, SXT=0.30)
_KPN_WT = _m(AMP=1.0, AMC=0.10, CFZ=0.12, CRO=(0, 0), CTX=(0, 0), CAZ=(0, 0.01), FEP=(0, 0.01), TZP=0.03,
             ETP=(0, 0), IPM=(0, 0), MEM=(0, 0), GEN=0.06, AMK=0.01, CIP=0.10, LVX=0.10, SXT=0.12)
_ECL_WT = _m(AMP=1.0, AMC=1.0, CFZ=1.0, CRO=0.12, CTX=0.12, CAZ=0.10, FEP=0.02, TZP=0.08, ETP=(0, 0), IPM=(0, 0),
             MEM=(0, 0), GEN=0.05, AMK=0.01, CIP=0.08, LVX=0.08, SXT=0.10)
_PMI_WT = _m(AMP=0.35, AMC=0.08, CFZ=0.15, CRO=(0, 0), CTX=(0, 0), CAZ=(0, 0.01), FEP=(0, 0.01), TZP=0.02,
             ETP=(0, 0), IPM=(0, 0), MEM=(0, 0), GEN=0.15, AMK=0.02, CIP=0.22, LVX=0.22, SXT=0.45)
_MMO_WT = _upd(_PMI_WT, AMP=1.0, AMC=1.0, CFZ=1.0, CRO=(0.05, 0), CAZ=(0.05, 0))

_ESBL = dict(AMP=(1.0, 0), AMC=(0.5, 0.3), CFZ=(1.0, 0), CRO=(1.0, 0), CTX=(1.0, 0), CAZ=(0.65, 0.15),
             FEP=(0.5, 0.2), TZP=(0.20, 0.15), ETP=(0, 0.07), IPM=(0, 0.03), MEM=(0, 0.02), GEN=(0.45, 0.0),
             AMK=(0.05, 0), CIP=(0.75, 0.05), LVX=(0.75, 0.05), SXT=(0.70, 0))
_CRE = dict(AMP=(1.0, 0), AMC=(1.0, 0), CFZ=(1.0, 0), CRO=(1.0, 0), CTX=(1.0, 0), CAZ=(0.90, 0.05),
            FEP=(0.85, 0.08), TZP=(0.95, 0.03), ETP=(1.0, 0), IPM=(0.75, 0.15), MEM=(0.85, 0.12), GEN=(0.60, 0),
            AMK=(0.35, 0.05), CIP=(0.92, 0.03), LVX=(0.92, 0.03), SXT=(0.80, 0))

_PAE_WT = _m(CAZ=(0.06, 0.02), FEP=(0.06, 0.03), TZP=(0.07, 0.03), IPM=(0, 0.05), MEM=(0, 0.04), AMK=(0.03, 0.02),
             GEN=(0.08, 0.02), CIP=(0.10, 0.06), LVX=(0.12, 0.06), CST=0.01)
_CRPA = _upd(_PAE_WT, CAZ=(0.70, 0.10), FEP=(0.65, 0.12), TZP=(0.72, 0.10), IPM=(1.0, 0), MEM=(0.82, 0.15),
             AMK=(0.35, 0.10), GEN=(0.55, 0.08), CIP=(0.85, 0.07), LVX=(0.85, 0.07), CST=0.03)
_ABA_WT = _m(SAM=0.12, CAZ=0.12, FEP=0.12, TZP=0.12, IPM=(0, 0.05), MEM=(0, 0.05), AMK=0.12, GEN=0.15, CIP=0.15,
             LVX=0.15, SXT=0.25, CST=0.01)
_CRAB = _upd(_ABA_WT, SAM=0.85, CAZ=0.95, FEP=0.90, TZP=0.95, IPM=(1.0, 0), MEM=(0.98, 0.02), AMK=0.60, GEN=0.80,
             CIP=0.97, LVX=0.92, SXT=0.75, CST=0.04)

_MSSA = _m(PEN=0.85, OXA=(0, 0), ERY=(0.25, 0.04), CLI=(0.12, 0.01), SXT=0.03, VAN=(0, 0), LNZ=(0, 0), DAP=(0, 0),
           TCY=0.08)
_MRSA = _upd(_MSSA, PEN=1.0, OXA=(1.0, 0), ERY=(0.85, 0.03), CLI=(0.55, 0.02), SXT=0.25, VAN=(0, 0.02),
             LNZ=(0.01, 0), DAP=(0, 0.01), TCY=0.35)

_EFA_VSE = _m(AMP=(0.01, 0.01), VAN=(0, 0), TEC=(0, 0), LNZ=(0, 0.02), GEH=0.35, NIT=(0.02, 0.03))
_EFA_VRE = _upd(_EFA_VSE, VAN=(1.0, 0), TEC=0.5)
_EFM_VSE = _m(AMP=0.85, VAN=(0, 0), TEC=(0, 0), LNZ=(0, 0.03), GEH=0.45, NIT=(0.5, 0.2))
_EFM_VRE = _upd(_EFM_VSE, AMP=0.97, VAN=(1.0, 0), TEC=0.6)

MODEL = {
    ("ecoli", "wt"): _ECOLI_WT, ("ecoli", "esbl"): _ESBL, ("ecoli", "cre"): _CRE,
    ("kpn", "wt"): _KPN_WT, ("kpn", "esbl"): _ESBL, ("kpn", "cre"): _CRE,
    ("ecl", "wt"): _ECL_WT, ("ecl", "cre"): _CRE,
    ("pmi", "wt"): _PMI_WT, ("pmi", "esbl"): _ESBL, ("mmo", "wt"): _MMO_WT,
    ("pae", "wt"): _PAE_WT, ("pae", "crpa"): _CRPA,
    ("aba", "wt"): _ABA_WT, ("aba", "crab"): _CRAB,
    ("sau", "mssa"): _MSSA, ("sau", "mrsa"): _MRSA, ("cons", "ms"): _MSSA, ("cons", "mr"): _MRSA,
    ("efa", "vse"): _EFA_VSE, ("efa", "vre"): _EFA_VRE, ("efm", "vse"): _EFM_VSE, ("efm", "vre"): _EFM_VRE,
}
MODEL = {k: {d: (v if isinstance(v, tuple) else (v, 0.0)) for d, v in m.items()} for k, m in MODEL.items()}

# centre of R draws (ladder steps above r_min). default 1.5
SHIFT = {
    "CRO": 3.0, "CTX": 3.0, "ETP": 2.5, "MEM": 3.0, "IPM": 2.5, "VAN": 3.0, "OXA": 1.0, "AMP": 2.0, "CFZ": 3.0,
}
# P. mirabilis/M. morganii imipenem: naturally elevated MIC (intrinsic), mostly below R
ELEV_IPM_WT = ([0.5, 1, 2, 4], [0.25, 0.30, 0.30, 0.15])
ELEV_IPM_ESBL = ([0.5, 1, 2], [0.25, 0.35, 0.40])


def _region(group, drug, cls):
    s, r = (B.bp_for(group, drug)["s_max"], B.bp_for(group, drug)["r_min"])
    if cls == "S":
        return [v for v in B.LADDER if s is not None and v <= s]
    if cls == "R":
        return [v for v in B.LADDER if v >= r]
    return [v for v in B.LADDER if (s is None or v > s) and v < r]


def draw_class(rng, pR, pI):
    u = rng.random()
    if u < pR:
        return "R"
    if u < pR + pI:
        return "I"
    return "S"


def draw_mic(rng, group, drug, cls, shift=None):
    """Draw a ladder MIC consistent with cls (falls back to the nearest non-empty class)."""
    bp = B.bp_for(group, drug)
    for c in (cls, "S" if cls == "I" else cls, "R"):
        reg = _region(group, drug, c)
        if reg:
            cls = c
            break
    s, r = bp["s_max"], bp["r_min"]
    if cls == "S":
        center = _IDX[s] - 2.0 if s is not None else 0.0
    elif cls == "R":
        center = _IDX[r] + (SHIFT.get(drug, 1.5) if shift is None else shift)
    else:
        center = sum(_IDX[v] for v in reg) / len(reg)
    w = [math.exp(-((_IDX[v] - center) ** 2) / (2 * 1.1 ** 2)) + 1e-9 for v in reg]
    return rng.choices(reg, weights=w)[0]


def zone_for_class(rng, group, drug, cls):
    s_min, r_max = B._ZONE[group][drug]
    if cls == "S":
        return s_min + min(rng.choice([0, 1, 2, 3, 4, 5, 6, 7]), 8)
    if cls == "R":
        return max(6, r_max - rng.choice([0, 1, 2, 3, 4, 5, 6]))
    if s_min - r_max > 1:
        return rng.randint(r_max + 1, s_min - 1)
    return s_min if rng.random() < 0.5 else r_max


def has_disk(group, drug):
    return drug in B._ZONE.get(group, {})
