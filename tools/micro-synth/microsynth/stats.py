"""Summary statistics over a generated directory (also importable for the data report)."""
from __future__ import annotations

import json
import statistics
from collections import Counter

from .io import load_dir
from .params import MDRO_CLASSES


def _med(xs):
    xs = [x for x in xs if x is not None]
    return round(statistics.median(xs), 1) if xs else None


def _p90(xs):
    xs = sorted(x for x in xs if x is not None)
    return xs[min(len(xs) - 1, int(0.9 * len(xs)))] if xs else None


def compute(data):
    sp, iso, tr = data["specimens"], data["isolates"], data["truth_labels"]
    out = {"seed": data["manifest"]["seed"], "profile": data["manifest"]["profile"]}
    out["counts"] = {k: len(data[k]) for k in ["patients", "encounters", "specimens", "isolates", "ast_runs", "ast_readings",
                                              "confirm_tests", "critical_communications", "prior_history", "culture_readings",
                                              "report_versions"]}
    inj_cases = {t["case_id"] for t in tr if t["injected"]}
    nat = [s for s in sp if s["case_id"] not in inj_cases]     # coverage-injected cases excluded from natural rates
    by = Counter(s["specimen_type"] for s in nat)
    pos = Counter(s["specimen_type"] for s in nat if s["growth_result"] != "NO_GROWTH")
    contam = Counter(s["specimen_type"] for s in nat if s["growth_result"] == "CONTAMINANT_SUSPECTED")
    out["specimens"] = {t: {"n": by[t], "positive": pos[t], "positive_pct": round(100 * pos[t] / by[t], 1),
                            "contaminant": contam[t]} for t in sorted(by)}
    out["blood_contamination_pct"] = round(100 * contam["BLOOD"] / by["BLOOD"], 2) if by["BLOOD"] else None
    pbo = {}
    for t in tr:
        if not t["injected"]:
            d = pbo.setdefault(t["organism"], Counter())
            d[t["phenotype_category"]] += 1
    out["natural_phenotype_by_organism"] = {o: dict(sorted(c.items())) for o, c in sorted(pbo.items())}
    out["natural_cases"] = len(nat)
    out["organisms"] = dict(Counter(i["organism_name"] for i in iso).most_common())
    prev = {}
    for k, (label, orgs) in MDRO_CLASSES.items():
        p = sum(1 for t in tr if k in t["applicable"] and t["labels"][k] == "positive")
        n = sum(1 for t in tr if k in t["applicable"] and t["labels"][k] == "negative")
        inj = sum(1 for t in tr if k in t["applicable"] and t["labels"][k] == "positive" and t["injected"])
        nat_p = sum(1 for t in tr if k in t["applicable"] and t["labels"][k] == "positive" and not t["injected"])
        nat_n = sum(1 for t in tr if k in t["applicable"] and t["labels"][k] == "negative" and not t["injected"])
        prev[label] = {"positive": p, "negative": n, "injected_positive": inj,
                       "natural_prevalence_pct": round(100 * nat_p / (nat_p + nat_n), 1) if nat_p + nat_n else None}
    out["mdro"] = prev
    inc = Counter(x["type"] for t in tr for x in t["inconsistencies"])
    out["inconsistencies"] = dict(sorted(inc.items()))
    out["injected_isolates"] = sum(1 for t in tr if t["injected"])
    out["tat_minutes_median"] = {
        k: _med([s.get(k) for s in sp]) for k in ["tat_collect_to_receive_min", "tat_receive_to_inoculate_min",
                                                  "tat_collect_to_first_report_min", "tat_collect_to_id_min",
                                                  "tat_collect_to_ast_prelim_min", "tat_collect_to_final_min"]}
    out["tat_minutes_p90"] = {k: _p90([s.get(k) for s in sp]) for k in out["tat_minutes_median"]}
    out["amended_cases"] = sum(1 for s in sp if s["amended"])
    out["multi_isolate_cases"] = sum(1 for s in sp if (s.get("n_isolates") or 0) > 1)
    out["ward_icu_pct"] = round(100 * sum(1 for e in data["encounters"] if e["is_icu"]) / len(data["encounters"]), 1)
    return out


def render(st):
    lines = [f"seed={st['seed']} profile={st['profile']}", "", "[counts]"]
    lines += [f"  {k:26s}{v:>8d}" for k, v in st["counts"].items()]
    lines += ["", "[specimens, natural (non-injected) cases only] type n positive% contaminant"]
    lines += [f"  {t:8s}{v['n']:>6d}{v['positive_pct']:>8.1f}%{v['contaminant']:>6d}" for t, v in st["specimens"].items()]
    lines += [f"  blood contamination % of blood cultures: {st['blood_contamination_pct']}", "", "[MDRO] pos neg injected_pos natural_prev%"]
    lines += [f"  {k:6s}{v['positive']:>5d}{v['negative']:>5d}{v['injected_positive']:>6d}{str(v['natural_prevalence_pct']):>8s}"
              for k, v in st["mdro"].items()]
    lines += ["", "[organisms]"] + [f"  {k:40s}{v:>5d}" for k, v in st["organisms"].items()]
    lines += ["", "[natural phenotype categories by organism]"]
    lines += [f"  {o:40s}{json.dumps(c)}" for o, c in st["natural_phenotype_by_organism"].items()]
    lines += ["", "[inconsistencies]"] + [f"  {k:36s}{v:>4d}" for k, v in st["inconsistencies"].items()]
    lines += ["", "[TAT minutes] median / p90"]
    lines += [f"  {k:34s}{str(st['tat_minutes_median'][k]):>9s}{str(st['tat_minutes_p90'][k]):>9s}" for k in st["tat_minutes_median"]]
    lines += ["", f"amended={st['amended_cases']} multi_isolate_cases={st['multi_isolate_cases']} "
              f"injected_isolates={st['injected_isolates']} icu%={st['ward_icu_pct']}"]
    return "\n".join(lines)


def stats_dir(path):
    return compute(load_dir(path))
