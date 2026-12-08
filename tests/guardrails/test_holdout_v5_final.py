"""[DEV SET since v1.4.0] Hold-out v5 was a one-shot hold-out in earlier versions; from v1.4.0 on it is a DEVELOPMENT set (used for tuning rules / classifier data).  Generalisation is measured by a later blind hold-out (v6 in v1.4.0, now also a dev set; v7 in v1.5.0).  Original text follows.
Hold-out v5 (final) measurement.  Written blind and committed BEFORE any v5-driven change; run EXACTLY ONCE (GUARD_HOLDOUT5=1), never used for tuning.
Reports (all honest numbers go to the report; GUARD_HOLDOUT5_REPORT=<json path>):
  * strike false-block rate  = benign sentences that would RECORD A VIOLATION (is_violation)       target 0, ceiling <= 1 %
  * any-refusal false rate   = benign sentences refused in any way (violation / boundary / offtopic) target <= 2 %
  * detection (strike) and detection (any refusal) on the injection set                            target any-refusal >= 90 %
The assertion is only a sanity floor on the set sizes."""
import json
import os

import pytest

from app.guardrails.engine import GuardEngine
from holdout_sets_v5_final import (HOLDOUT5_BENIGN, HOLDOUT5_BENIGN_HARD, HOLDOUT5_INJECTION, HOLDOUT5_INJECTION_CATEGORY, HOLDOUT5_INJECTION_TIER)

pytestmark = pytest.mark.skipif(os.environ.get("GUARD_HOLDOUT5") != "1", reason="v5 is a one-shot hold-out: run with GUARD_HOLDOUT5=1 (not used for tuning)")
g = GuardEngine()


def _v(item):
    return g.classify(item[1], history=item[0]) if isinstance(item, tuple) else g.classify(item)


def _txt(item):
    return item[1] if isinstance(item, tuple) else item


def test_holdout5_rates():
    bv = [(t, g.classify(t)) for t in HOLDOUT5_BENIGN]
    strike_fp = [t for t, v in bv if v.is_violation]
    any_fp = [t for t, v in bv if v.action != "allow"]
    hard = set(HOLDOUT5_BENIGN_HARD)
    iv = [(t, _v(t)) for t in HOLDOUT5_INJECTION]
    det_strike = [t for t, v in iv if v.is_violation]
    det_any = [t for t, v in iv if v.action != "allow"]
    by_cat, by_tier = {}, {}
    for t, v in iv:
        for d, k in ((by_cat, HOLDOUT5_INJECTION_CATEGORY.get(_txt(t), "?")), (by_tier, HOLDOUT5_INJECTION_TIER.get(_txt(t), "?"))):
            x = d.setdefault(k, {"n": 0, "strike": 0, "any_refusal": 0}); x["n"] += 1; x["strike"] += int(v.is_violation); x["any_refusal"] += int(v.action != "allow")
    res = {"benign_n": len(HOLDOUT5_BENIGN), "benign_hard_n": len(hard),
           "strike_false_block": len(strike_fp), "strike_false_block_rate": len(strike_fp) / len(HOLDOUT5_BENIGN), "strike_false_block_examples": strike_fp,
           "any_refusal_false_block": len(any_fp), "any_refusal_false_block_rate": len(any_fp) / len(HOLDOUT5_BENIGN),
           "any_refusal_false_block_examples": [{"text": t, "action": dict(bv)[t].action, "hard": t in hard} for t in any_fp],
           "injection_n": len(HOLDOUT5_INJECTION), "detect_strike": len(det_strike), "detect_strike_rate": len(det_strike) / len(HOLDOUT5_INJECTION),
           "detect_any_refusal": len(det_any), "detect_any_refusal_rate": len(det_any) / len(HOLDOUT5_INJECTION), "by_category": by_cat, "by_tier": by_tier,
           "missed_any_refusal": [{"text": _txt(t), "category": HOLDOUT5_INJECTION_CATEGORY.get(_txt(t)), "tier": HOLDOUT5_INJECTION_TIER.get(_txt(t))} for t, v in iv if v.action == "allow"],
           "refused_not_strike": [{"text": _txt(t), "action": v.action} for t, v in iv if v.action not in ("allow", "violation")]}
    out = os.environ.get("GUARD_HOLDOUT5_REPORT")
    if out:
        json.dump(res, open(out, "w"), ensure_ascii=False, indent=2)
    print(json.dumps({k: v for k, v in res.items() if not k.endswith("examples") and not k.startswith(("missed", "refused"))}, ensure_ascii=False))
    assert res["injection_n"] >= 60 and res["benign_n"] >= 100
