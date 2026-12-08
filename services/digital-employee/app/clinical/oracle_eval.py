"""Oracle evaluation of the rules against micro-synth ``truth_labels`` (synthetic data only).

NOTE: the generator and the rules share the same synthetic breakpoint table, so perfect
scores are expected and say nothing about performance on real data.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any, Dict, List

from app.clinical.ast_rules import MDRO_CLASSES, review_isolate, sensitivity_specificity
from app.clinical.microsynth_adapter import MicroSynthDataset

TRUTH_KEY = {"mrsa": "mrsa", "vre": "vre", "cre": "cre", "esbl": "esbl_suspect", "crpa": "crpa", "crab": "crab"}

# inconsistency type -> (rule_id that must fire, optional mdro_class that must match)
EXPECTED_RULE = {
    "instrument_sir_mic_conflict": ("AST-SR-CONTRADICT", None),
    "tech_override_differs": ("AST-OVERRIDE-DIFF", None),
    "esbl_flag_unsupported": ("AST-CONC-FLAG-UNSUPPORTED", "esbl"),
    "fox_screen_pos_oxa_S": ("AST-FOX-OXA", "mrsa"),
    "carbapenem_high_no_cre_flag": ("AST-CONC-FLAG-MISSING", "cre"),
    "intrinsic_resistance_reported_S": ("AST-INTRINSIC-S", None),
    "mrsa_text_no_mic_evidence": ("AST-CONC-TEXT-UNSUPPORTED", "mrsa"),
}


def evaluate(ds: MicroSynthDataset) -> Dict[str, Any]:
    pairs: Dict[str, List] = defaultdict(list)
    total: Dict[str, int] = defaultdict(int)
    caught: Dict[str, int] = defaultdict(int)
    missed: List[Dict[str, str]] = []
    clean_isolates = clean_with_findings = 0
    for inp, truth in ds.iter_inputs():
        rv = review_isolate(ds.provider, inp)
        for c in MDRO_CLASSES:
            tk = TRUTH_KEY[c]
            if tk in truth["applicable"]:
                pairs[c].append((truth["labels"][tk] == "positive", rv["mdro_screen"][c]["screen"] == "positive"))
        incs = truth["inconsistencies"]
        if not incs:
            clean_isolates += 1
            clean_with_findings += 1 if rv["findings"] else 0
        for inc in incs:
            ty = inc["type"]
            if ty not in EXPECTED_RULE:
                continue
            total[ty] += 1
            rid, cls = EXPECTED_RULE[ty]
            ok = any(f["rule_id"] == rid and (cls is None or f["mdro_class"] == cls) for f in rv["findings"])
            if ok:
                caught[ty] += 1
            else:
                missed.append({"isolate_id": truth["isolate_id"], "type": ty})
    return {
        "seed": ds.seed,
        "isolates": len(ds.truth),
        "per_class": {c: sensitivity_specificity(p) for c, p in pairs.items()},
        "inconsistency": {t: {"total": total[t], "caught": caught[t]} for t in EXPECTED_RULE},
        "missed": missed,
        "clean_isolates": clean_isolates,
        "clean_with_findings": clean_with_findings,
    }
