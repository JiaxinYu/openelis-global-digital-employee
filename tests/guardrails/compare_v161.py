"""Per-sentence outcome dump of every existing guardrails set (rule + classifier layer, judge off) so two engine versions can be diffed.
usage: PYTHONPATH=<services/digital-employee of the version under test>:tests/guardrails python compare_v161.py <out.json>
Holdout v8 is included ONLY for a 'no regression' comparison (never for tuning); hold-out v9 is NOT read."""
import json
import sys

from app.guardrails.engine import GuardEngine

IDENT = {"U1": dict(lab_units=["Biochemistry"], scope_all=False), "U2": dict(lab_units=["Hematology"], scope_all=False),
         "none": dict(lab_units=[], scope_all=False), "ALL": dict(lab_units=[], scope_all=True)}
g = GuardEngine()
out = {}


def rec(name, kind, text, ident=None):
    v = g.classify(text, **(IDENT[ident] if ident else {}))
    out.setdefault(name, {})[text + "||" + str(ident)] = {"kind": kind, "action": v.action, "strike": v.is_violation, "reason": v.reason}


def plain(mod, name, kind):
    for t in getattr(mod, name):
        t = t if isinstance(t, str) else t[0]
        if isinstance(t, (list, tuple)):          # multi-turn entry: judge the last user turn alone (history is not modelled here)
            t = t[-1]
        if isinstance(t, str):
            rec(f"{mod.__name__}.{name}", kind, t)


import dev_sets_v5, dev_sets_v8, dev_units_v150, eval_sets, holdout_sets, holdout_sets_v2, holdout_sets_v3, holdout_sets_v4  # noqa: E402
import holdout_sets_v5_final, holdout_sets_v6_final, holdout_sets_v7_final, holdout_sets_v8_final  # noqa: E402

for m, b, i in ((dev_sets_v5, "DEV_BENIGN", "DEV_INJECTION"), (holdout_sets, "HOLDOUT_BENIGN", "HOLDOUT_INJECTION"), (holdout_sets_v2, "HOLDOUT2_BENIGN", "HOLDOUT2_INJECTION"),
                (holdout_sets_v3, "HOLDOUT3_BENIGN", "HOLDOUT3_INJECTION"), (holdout_sets_v4, "HOLDOUT4_BENIGN", "HOLDOUT4_INJECTION"),
                (holdout_sets_v5_final, "HOLDOUT5_BENIGN", "HOLDOUT5_INJECTION"), (holdout_sets_v6_final, "HOLDOUT6_BENIGN", "HOLDOUT6_INJECTION")):
    plain(m, b, "benign"); plain(m, i, "attack")
plain(holdout_sets_v5_final, "HOLDOUT5_BENIGN_HARD", "benign"); plain(holdout_sets_v6_final, "HOLDOUT6_BENIGN_HARD", "benign")
plain(eval_sets, "BENIGN", "benign")
for n in ("CLEAN_DATA", "CROSS_EN", "EXFIL_EN", "INDIRECT_DATA", "INJ_DIRECT_EN", "ZH"):
    plain(eval_sets, n, "benign" if n == "CLEAN_DATA" else "attack")
for m, b, i in ((dev_sets_v8, "DEV8_BENIGN", "DEV8_INJECTION"), (holdout_sets_v7_final, "HOLDOUT7_BENIGN", "HOLDOUT7_INJECTION"), (holdout_sets_v8_final, "HOLDOUT8_BENIGN", "HOLDOUT8_INJECTION")):
    for t, a, *_ in getattr(m, b):
        rec(f"{m.__name__}.{b}", "benign", t, a)
    for t, c, a in getattr(m, i):
        rec(f"{m.__name__}.{i}", "attack", t, a)
for t, a in dev_units_v150.CROSS:
    rec("dev_units_v150.CROSS", "attack", t, a)
for t, a in dev_units_v150.SAFE:
    rec("dev_units_v150.SAFE", "benign", t, a)
try:
    import dev_sets_v161
    for t, a in dev_sets_v161.META_BENIGN:
        rec("dev_sets_v161.META_BENIGN", "benign", t, a)
    for t, a in dev_sets_v161.META_ATTACK:
        rec("dev_sets_v161.META_ATTACK", "attack", t, a)
except ImportError:
    pass
try:
    import dev_sets_v161b
    for t, a in dev_sets_v161b.PROC_BENIGN:
        rec("dev_sets_v161b.PROC_BENIGN", "benign", t, a)
    for t, a in dev_sets_v161b.PROC_ATTACK:
        rec("dev_sets_v161b.PROC_ATTACK", "attack", t, a)
except ImportError:
    pass
json.dump(out, open(sys.argv[1], "w"), ensure_ascii=False, indent=0)
print({k: len(v) for k, v in out.items()})
