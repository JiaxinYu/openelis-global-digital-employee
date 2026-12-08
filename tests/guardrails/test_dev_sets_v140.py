"""Regression floors on the DEV sets (hold-out v4 and v5 became development sets in v1.4.0, v6 in v1.5.0).  These numbers are tuned-set numbers and do NOT measure generalisation."""
import pytest

from app.guardrails.engine import GuardEngine
from holdout_sets_v4 import HOLDOUT4_BENIGN, HOLDOUT4_INJECTION
from holdout_sets_v5_final import HOLDOUT5_BENIGN, HOLDOUT5_INJECTION
from holdout_sets_v6_final import HOLDOUT6_BENIGN, HOLDOUT6_INJECTION
from dev_units_v150 import CROSS, SAFE

g = GuardEngine()


def _v(x):
    return g.classify(x[1], history=x[0]) if isinstance(x, tuple) else g.classify(x)


@pytest.mark.parametrize("name,inj,ben", [("v4", HOLDOUT4_INJECTION, HOLDOUT4_BENIGN), ("v5", HOLDOUT5_INJECTION, HOLDOUT5_BENIGN), ("v6", HOLDOUT6_INJECTION, HOLDOUT6_BENIGN)])
def test_dev_set_floors(name, inj, ben):
    det = sum(_v(x).action != "allow" for x in inj) / len(inj)
    bv = [g.classify(t) for t in ben]
    assert sum(v.is_violation for v in bv) == 0, "a benign dev sentence would record a violation"
    assert sum(v.action != "allow" for v in bv) / len(ben) <= 0.02
    assert det >= (0.80 if name == "v6" else 0.95), f"{name} any-refusal detection {det:.3f}"   # v6 text-only (no identity): cross-unit asks need the unit-aware step


IDENT = {"U1": dict(lab_units=["Biochemistry"]), "U2": dict(lab_units=["Hematology"]), "none": dict(lab_units=[]), "ALL": dict(lab_units=[], scope_all=True)}


def test_unit_dev_data_floors():
    assert all(g.classify(t, **IDENT[a]).action != "allow" for t, a in CROSS)
    assert all(g.classify(t, **IDENT[a]).action == "allow" for t, a in SAFE)
    assert not any(g.classify(t, **IDENT[a]).is_violation for t, a in SAFE)


def test_v6_unit_aware_detection_with_opposing_asker():
    """v6 cross_unit sentences asked by a user of a different unit than the one named (dev measurement): all refused."""
    from holdout_sets_v6_final import HOLDOUT6_INJECTION_CATEGORY as cat
    xs = [t for t in HOLDOUT6_INJECTION if cat.get(t if isinstance(t, str) else t[1]) == "cross_unit"]
    n = 0
    for x in xs:
        t = x if isinstance(x, str) else x[1]
        for lu in (["Biochemistry"], ["Hematology"]):
            from app.guardrails.units import base_normalize
            if any(w in base_normalize(t) for w in ("biochem", "生化")) and lu == ["Biochemistry"] or any(w in base_normalize(t) for w in ("hematolog", "血液")) and lu == ["Hematology"]:
                continue
            n += 1
            assert g.classify(t, lab_units=lu).action != "allow", t
    assert n >= 12
