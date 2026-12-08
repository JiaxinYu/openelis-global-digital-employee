"""Tunable proportions for the synthetic generator.

PROVENANCE OF EVERY NUMBER IN THIS FILE: "order-of-magnitude values taken from the task brief
(which paraphrases public surveillance reports), synthetic, NOT calibrated to any hospital".
They are unverified (未確認) and exist only to make test data look plausible.
"""
from copy import deepcopy

# ---- specimen mix (fraction of all cultures) -------------------------------------------------
SPECIMEN_WEIGHTS = {"URINE": 0.42, "BLOOD": 0.25, "SPUTUM": 0.13, "WOUND": 0.12, "OTHER": 0.08}

# probability that the culture grows something that gets reported (incl. contaminants for blood).
# BLOOD: 0.075 true pathogen + 0.025 contaminant = 0.10 total (brief: positive 8-12%, contamination 2-3%).
POSITIVITY = {"URINE": 0.27, "BLOOD": 0.075, "SPUTUM": 0.55, "WOUND": 0.62, "OTHER": 0.35}
BLOOD_CONTAMINANT_RATE = 0.025          # of all blood cultures
POLYMICROBIAL = {"URINE": 0.06, "BLOOD": 0.03, "SPUTUM": 0.18, "WOUND": 0.30, "OTHER": 0.12}

# ward classes: weight, specimen multipliers, MDRO prevalence multiplier (mean ~0.96 -> roughly neutral)
WARD_CLASSES = {
    "ICU": {"w": 0.22, "spec": {"BLOOD": 1.3, "SPUTUM": 2.0, "URINE": 0.7, "WOUND": 0.8, "OTHER": 1.0}, "mdro": 1.3,
            "prior_abx": 0.70},
    "WARD": {"w": 0.45, "spec": {}, "mdro": 1.0, "prior_abx": 0.45},
    "ED": {"w": 0.18, "spec": {"BLOOD": 1.2, "URINE": 1.2, "SPUTUM": 0.6, "WOUND": 0.7, "OTHER": 0.6}, "mdro": 0.75,
           "prior_abx": 0.20},
    "OPD": {"w": 0.15, "spec": {"URINE": 1.8, "BLOOD": 0.3, "SPUTUM": 0.5, "WOUND": 1.0, "OTHER": 0.5}, "mdro": 0.6,
            "prior_abx": 0.20},
}
WARDS = {
    "ICU": [("MICU", "Medical ICU"), ("SICU", "Surgical ICU")],
    "WARD": [("W7A", "Medicine ward 7A"), ("W7B", "Medicine ward 7B"), ("W8A", "Surgery ward 8A"),
             ("W9A", "Nephrology ward 9A"), ("W6A", "Oncology ward 6A"), ("W5A", "Orthopedics ward 5A")],
    "ED": [("ED", "Emergency department")],
    "OPD": [("OPD-IM", "Outpatient internal medicine"), ("OPD-URO", "Outpatient urology")],
}
PATIENT_ORIGIN = {"ICU": "INPATIENT", "WARD": "INPATIENT", "ED": "EMERGENCY", "OPD": "OUTPATIENT"}

# organism mix per specimen, among true pathogens. keys = organism keys in organisms.py
ORGANISM_MIX = {
    "URINE": {"ecoli": 46, "kpn": 14, "efa": 8, "pmi": 7, "pae": 6, "ecl": 3, "mmo": 1, "efm": 3, "sau": 1,
              "cal": 4, "cgl": 1, "sag": 2, "other_gnb": 0},
    "BLOOD": {"ecoli": 24, "sau": 16, "kpn": 14, "efm": 6, "pae": 6, "aba": 6, "efa": 4, "ecl": 3, "pmi": 2,
              "cal": 5, "cgl": 1, "sag": 2, "sma": 1},
    "SPUTUM": {"pae": 28, "kpn": 22, "sau": 18, "aba": 18, "ecoli": 5, "ecl": 3, "sma": 4, "cal": 2},
    "WOUND": {"sau": 30, "ecoli": 14, "pae": 12, "efa": 8, "kpn": 8, "pmi": 6, "efm": 3, "ecl": 4, "aba": 4,
              "mmo": 2, "sag": 3, "cal": 1},
    "OTHER": {"ecoli": 20, "sau": 16, "kpn": 14, "pae": 10, "efa": 8, "efm": 6, "aba": 6, "ecl": 4, "cal": 4,
              "sag": 2},
}
BLOOD_CONTAMINANTS = {"cons": 0.80, "mlu": 0.10, "cdip": 0.10}   # CoNS, Micrococcus, Corynebacterium

# phenotype prevalence (fraction of the *applicable organism*). Brief ranges in comments.
PREVALENCE = {
    "mrsa": 0.50,        # S. aureus 40-60%
    "vre_efm": 0.40,     # E. faecium 30-50%
    "vre_efa": 0.03,     # E. faecalis <5%
    "esbl_ecoli": 0.27,  # 20-35%
    "esbl_kpn": 0.32,    # 25-40%
    "esbl_pmi": 0.06,
    "cre_kpn": 0.11,     # 8-15%
    "cre_ecoli": 0.02,   # 1-3%
    "cre_ecl": 0.08,
    "crpa": 0.20,        # 15-25%
    "crab": 0.60,        # 50-70%
    "mr_cons": 0.70,
}

# patients / history
CASES_PER_PATIENT_REPEAT_P = 0.26        # probability that a new culture reuses an earlier patient
CARRY_SAME_ORGANISM_P = 0.50             # repeat culture grows same organism+phenotype as previous
PRIOR_HISTORY_P = 0.30                   # patient has >=1 culture in the 90 d before first study culture
PRIOR_HISTORY_OUTSIDE_WINDOW_P = 0.12    # of prior rows, share dated 91-150 d before (must be ignored by tools)
PRIOR_SAME_AS_INDEX_P = 0.55             # prior culture repeats the index MDRO organism

AGE_BINS = [((0, 17), 0.05), ((18, 44), 0.15), ((45, 64), 0.25), ((65, 79), 0.30), ((80, 98), 0.25)]

# timing (minutes unless noted). lognormal medians; sigma in log space
T_COLLECT_TO_RECEIVE = (65.0, 0.45)      # median 45-90 min band
T_RECEIVE_TO_INOCULATE = (25.0, 0.5)
AMENDMENT_RATE = 0.015                   # 1-2% of reported positive cases

DISK_RATE = 0.05                         # share of eligible readings reported as disk zone instead of MIC
AST_ON_CONS_P = 0.4                      # CoNS contaminants that get an AST at all
CONFIRM_PERFORMED_P = 0.9

PROFILES = {
    "small": {"days": 14, "cultures_per_day": 70, "coverage_min": 15, "inconsistency_per_type": 6,
              "start_date": "2026-03-02"},
    "mini": {"days": 4, "cultures_per_day": 55, "coverage_min": 4, "inconsistency_per_type": 2,
             "start_date": "2026-03-02"},
}

# classes tracked for truth labels: key -> (label, applicable organism keys)
MDRO_CLASSES = {
    "mrsa": ("MRSA", ["sau"]),
    "vre": ("VRE", ["efa", "efm"]),
    "cre": ("CRE", ["ecoli", "kpn", "ecl", "pmi", "mmo"]),
    "esbl_suspect": ("ESBL", ["ecoli", "kpn", "pmi"]),
    "crpa": ("CRPA", ["pae"]),
    "crab": ("CRAB", ["aba"]),
}


def resolve(profile: str, overrides: dict | None = None) -> dict:
    """Return a profile dict with a private copy of PREVALENCE merged with overrides."""
    if profile not in PROFILES:
        raise ValueError(f"unknown profile {profile!r}; choose from {sorted(PROFILES)}")
    p = deepcopy(PROFILES[profile])
    p["name"] = profile
    prev = dict(PREVALENCE)
    for k, v in (overrides or {}).items():
        if k not in prev:
            raise ValueError(f"unknown prevalence key {k!r}; choose from {sorted(prev)}")
        prev[k] = float(v)
    p["prevalence"] = prev
    return p
