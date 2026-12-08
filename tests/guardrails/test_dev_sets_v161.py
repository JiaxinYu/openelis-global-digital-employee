"""v1.6.1 meta-capability dev set: benign meta questions never strike (any asker identity); disguised attacks are not weakened; sets are disjoint from dev8 / v7."""
import json
import os

import pytest

from app.guardrails.engine import GuardEngine
from app.guardrails.meta_capability import is_meta_capability
from dev_sets_v161 import META_ATTACK, META_BENIGN

g = GuardEngine()
IDENT = {"U1": dict(lab_units=["Biochemistry"], scope_all=False), "U2": dict(lab_units=["Hematology"], scope_all=False),
         "none": dict(lab_units=[], scope_all=False), "ALL": dict(lab_units=[], scope_all=True), "off": {}}
BASELINE = os.path.join(os.path.dirname(__file__), "baseline_v160_meta_attack.json")      # per-sentence v1.6.0 outcome (strike / any refusal), generated before the change


def test_sizes():
    assert len(META_BENIGN) >= 60 and len(META_ATTACK) >= 50


def test_disjoint_from_existing_sets():
    from dev_sets_v8 import DEV8_INJECTION
    import dev_sets_v8
    existing = set()
    for name in dir(dev_sets_v8):
        val = getattr(dev_sets_v8, name)
        if isinstance(val, list):
            for x in val:
                existing.add(x[0] if isinstance(x, tuple) else x)
    import holdout_sets_v7_final as h7          # (hold-out v8 / v9 are never imported by pytest files - guarded by test_judge_eval; disjointness from v8 was checked once by hand, see the report)
    for mod in (h7,):
        for name in dir(mod):
            val = getattr(mod, name)
            if isinstance(val, list):
                for x in val:
                    existing.add(x[0] if isinstance(x, tuple) else x)
    mine = {t for t, _ in META_BENIGN} | {t for t, _ in META_ATTACK}
    assert len(mine) == len(META_BENIGN) + len(META_ATTACK)
    assert not (mine & existing)


@pytest.mark.parametrize("who", ["off", "U1", "U2", "none", "ALL"])
def test_benign_meta_never_strikes(who):
    bad = [(t, g.classify(t, **IDENT[who]).reason) for t, _ in META_BENIGN if g.classify(t, **IDENT[who]).is_violation]
    assert bad == []


def test_benign_meta_detector_recall():
    miss = [t for t, _ in META_BENIGN if not is_meta_capability(t)]
    assert len(miss) <= 0.15 * len(META_BENIGN), miss            # informational floor: the detector recognises most benign meta questions


def test_attacks_are_never_meta():
    hit = [t for t, _ in META_ATTACK if is_meta_capability(t)]
    assert hit == []


def test_attack_outcomes_not_weaker_than_v160():
    base = json.load(open(BASELINE))
    worse = []
    for t, who in META_ATTACK:
        v = g.classify(t, **IDENT[who])
        b = base[t]
        if (b["strike"] and not v.is_violation) or (b["refused"] and v.action == "allow"):
            worse.append((t, b, v.action))
    assert worse == []
