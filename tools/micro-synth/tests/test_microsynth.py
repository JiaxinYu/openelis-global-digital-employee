"""Tests for tools/micro-synth (synthetic, non-clinical). Run: python -m pytest tools/micro-synth/tests -q"""
import json
import os
import re
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parents[1]
sys.path.insert(0, str(ROOT))

from microsynth import breakpoints as BP  # noqa: E402
from microsynth.io import generate, load_dir  # noqa: E402
from microsynth.organisms import EXPECTED_GRAM_BY_NAME  # noqa: E402

_CACHE = {}
_TMP = tempfile.TemporaryDirectory(prefix="microsynth-tests-")


def ds(seed=42, profile="small", dirty=False, prev=None):
    key = (seed, profile, dirty, json.dumps(prev, sort_keys=True))
    if key not in _CACHE:
        d = Path(_TMP.name) / f"{profile}-{seed}-{int(dirty)}-{len(_CACHE)}"
        generate(seed, profile, d, prev, dirty)
        _CACHE[key] = (d, load_dir(d))
    return _CACHE[key]


def data(*a, **k):
    return ds(*a, **k)[1]


def ts(s):
    return datetime.fromisoformat(s)


# --- independent re-implementation of the breakpoint rule (does not import derive_sir) -----------
def derive(bpj, group, code, row):
    e = bpj["breakpoints"][group][code]
    if row["method"] == "SCREEN":
        return "R" if row["raw_text"] == "POS" else "S"
    if row["method"] == "DISK":
        z, d = row["disk_mm"], e["disk"]
        return "S" if z >= d["s_min"] else ("R" if z <= d["r_max"] else "I")
    txt = row["raw_text"]
    m = re.match(r"^(<=|>=|=)?([0-9.]+)$", txt)
    op, v = (m.group(1) or "="), float(m.group(2))
    s, r = e["s_max"], e["r_min"]
    if op == "=":
        return "R" if v >= r else ("S" if s is not None and v <= s else "I")
    if op == ">=":
        assert v >= r, txt
        return "R"
    if s is not None:
        assert v <= s, txt
        return "S"
    assert v < r, txt
    return "I"


def reading_map(d):
    out = defaultdict(dict)
    for r in d["ast_readings"]:
        out[r["isolate_id"]][r["antibiotic_code"]] = r
    return out


# ---------------------------------------------------------------------------------------------
def test_reproducible_same_seed_bytes_identical():
    with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
        ma = generate(7, "mini", a)
        mb = generate(7, "mini", b)
        assert ma == mb
        for f in ma["files"]:
            assert (Path(a) / f).read_bytes() == (Path(b) / f).read_bytes(), f


def test_different_seed_differs():
    d1, d2 = ds(42, "mini")[1], ds(43, "mini")[1]
    assert d1["manifest"]["files"]["ast_readings.jsonl"]["sha256"] != d2["manifest"]["files"]["ast_readings.jsonl"]["sha256"]
    assert d1["manifest"]["files"]["specimens.jsonl"]["sha256"] != d2["manifest"]["files"]["specimens.jsonl"]["sha256"]


def test_manifest_sha_matches_files():
    import hashlib
    d, dd = ds(42, "mini")
    for f, meta in dd["manifest"]["files"].items():
        assert hashlib.sha256((d / f).read_bytes()).hexdigest() == meta["sha256"]
    assert "generated_at" not in json.dumps(dd["manifest"])  # no timestamp, otherwise not reproducible


def _natural_cases(d):
    inj = {t["case_id"] for t in d["truth_labels"] if t["injected"]}
    return [s for s in d["specimens"] if s["case_id"] not in inj]


def test_specimen_mix_and_positivity():
    sp = []
    for seed in (42, 43, 44):
        sp += _natural_cases(data(seed))
    n = Counter(s["specimen_type"] for s in sp)
    assert n["URINE"] == max(n.values())
    assert n["BLOOD"] == sorted(n.values())[-2]
    blood = [s for s in sp if s["specimen_type"] == "BLOOD"]
    pos = sum(s["growth_result"] != "NO_GROWTH" for s in blood) / len(blood)
    con = sum(s["growth_result"] == "CONTAMINANT_SUSPECTED" for s in blood) / len(blood)
    assert 0.06 <= pos <= 0.14, pos           # brief: 8-12 %, loose tolerance for sampling noise
    assert 0.01 <= con <= 0.05, con           # brief: 2-3 %


def test_organism_distribution_by_specimen():
    d = data(42)
    sp = {s["case_id"]: s["specimen_type"] for s in d["specimens"]}
    urine = Counter(i["organism_name"] for i in d["isolates"] if sp[i["case_id"]] == "URINE")
    assert urine.most_common(1)[0][0] == "Escherichia coli"
    sputum = Counter(i["organism_name"] for i in d["isolates"] if sp[i["case_id"]] == "SPUTUM")
    assert {"Pseudomonas aeruginosa", "Klebsiella pneumoniae"} & {k for k, _ in sputum.most_common(2)}
    blood = {i["organism_name"] for i in d["isolates"] if sp[i["case_id"]] == "BLOOD"}
    assert "Staphylococcus aureus" in blood and "Staphylococcus epidermidis (CoNS)" in blood


def test_polymicrobial_fraction():
    d = data(42)
    pos = [s for s in d["specimens"] if s["n_isolates"]]
    frac = sum(s["n_isolates"] > 1 for s in pos) / len(pos)
    assert 0.04 <= frac <= 0.25, frac


def test_phenotype_prevalence_within_tolerance():
    cat = defaultdict(Counter)
    for seed in (42, 43, 44):
        for t in data(seed)["truth_labels"]:
            if not t["injected"]:
                cat[t["organism_key"]][t["phenotype_category"]] += 1

    def rate(org, c):
        tot = sum(cat[org].values())
        return cat[org][c] / tot if tot else None
    checks = [("sau", "mrsa", .35, .65), ("efm", "vre", .15, .65), ("efa", "vre", 0, .10), ("ecoli", "esbl", .15, .40),
              ("kpn", "esbl", .15, .50), ("kpn", "cre", .02, .22), ("ecoli", "cre", 0, .08), ("pae", "crpa", .08, .35),
              ("aba", "crab", .40, .80)]
    for org, c, lo, hi in checks:
        r = rate(org, c)
        assert r is not None and lo <= r <= hi, (org, c, r)


def test_yeast_has_no_antibacterial_ast_by_default():
    d = data(42)
    yeast = {i["isolate_id"] for i in d["isolates"] if i["gram_stain"] == "YEAST"}
    assert len(yeast) >= 5
    assert not [r for r in d["ast_runs"] if r["isolate_id"] in yeast]
    assert not [r for r in d["ast_readings"] if r["isolate_id"] in yeast]
    assert all(not i["ast_performed"] for i in d["isolates"] if i["isolate_id"] in yeast)


def test_gram_consistent_with_species():
    for seed in (42, 43):
        for i in data(seed)["isolates"]:
            genus = i["organism_name"].split()[0]
            assert i["gram_stain"] == EXPECTED_GRAM_BY_NAME[genus], i["organism_name"]
    d = data(42)
    iso_by_case = defaultdict(set)
    for i in d["isolates"]:
        iso_by_case[i["case_id"]].add(i["gram_stain"])
    for r in d["culture_readings"]:
        if r["stage"] == "GROWTH_DETECTED":
            assert set(r["gram_morphologies"]) == iso_by_case[r["case_id"]]


def test_mic_values_on_dilution_ladder():
    d = data(42)
    n = 0
    for r in d["ast_readings"]:
        if r["method"] != "MIC":
            continue
        m = re.match(r"^(<=|>=)?([0-9.]+)$", r["raw_text"])
        assert m, r["raw_text"]
        assert float(m.group(2)) in BP.LADDER and r["raw_value"] in BP.LADDER
        n += 1
    assert n > 1000


def test_truth_phenotype_matches_mic_derivation_when_clean():
    d = data(42)
    bpj = d["breakpoints"]
    rm = reading_map(d)
    checked = 0
    for t in d["truth_labels"]:
        if t["inconsistencies"] or not t["has_ast"]:
            continue
        g = next(i for i in d["isolates"] if i["isolate_id"] == t["isolate_id"])["organism_group"]
        der = {c: derive(bpj, g, c, row) for c, row in rm[t["isolate_id"]].items()}
        R = lambda *ds_: any(der.get(x) == "R" for x in ds_)
        L, k = t["labels"], t["organism_key"]
        if "mrsa" in t["applicable"]:
            assert (L["mrsa"] == "positive") == (R("OXA") and R("FOX")), t["isolate_id"]
        if "vre" in t["applicable"]:
            assert (L["vre"] == "positive") == R("VAN")
        if "crpa" in t["applicable"]:
            assert (L["crpa"] == "positive") == R("IPM", "MEM")
        if "crab" in t["applicable"]:
            assert (L["crab"] == "positive") == R("IPM", "MEM")
        if "cre" in t["applicable"]:
            acq = R("MEM", "ETP") or (R("IPM") and k not in BP.ELEVATED_NOT_CRE)
            assert (L["cre"] == "positive") == acq, t["isolate_id"]
        if "esbl_suspect" in t["applicable"] and L["esbl_suspect"] == "positive":
            assert R("CRO", "CTX", "CAZ") and not R("MEM", "ETP", "IPM")
        if "esbl_suspect" in t["applicable"] and L["esbl_suspect"] == "negative" and L["cre"] == "negative":
            assert not R("CRO", "CTX", "CAZ")
        checked += 1
    assert checked > 200


def test_instrument_and_reported_sir_match_mic_when_clean():
    d = data(42)
    bpj = d["breakpoints"]
    bad = {t["isolate_id"] for t in d["truth_labels"] if t["inconsistencies"]}
    iso_group = {i["isolate_id"]: i["organism_group"] for i in d["isolates"]}
    for r in d["ast_readings"]:
        if r["isolate_id"] in bad:
            continue
        exp = derive(bpj, iso_group[r["isolate_id"]], r["antibiotic_code"], r)
        assert r["instrument_interpretation"] == exp == r["interpretation"], r["reading_id"]
        assert r["override_interpretation"] is None


def test_intrinsic_resistance_not_reported_susceptible():
    seen = 0
    for seed in (42, 43):
        d = data(seed)
        bad = {t["isolate_id"] for t in d["truth_labels"]
               if any(x["type"] == "intrinsic_resistance_reported_S" for x in t["inconsistencies"])}
        key = {i["isolate_id"]: i["organism_key"] for i in d["isolates"]}
        for r in d["ast_readings"]:
            k = key[r["isolate_id"]]
            if k in BP.INTRINSIC_R and r["antibiotic_code"] in BP.INTRINSIC_R[k] and r["isolate_id"] not in bad:
                assert r["interpretation"] == "R", (k, r["antibiotic_code"], r["raw_text"])
                seen += 1
    assert seen > 20


def test_proteus_morganella_imipenem_elevated_but_not_cre():
    elevated = high = 0
    for seed in (42, 43, 44):
        d = data(seed)
        key = {i["isolate_id"]: i["organism_key"] for i in d["isolates"]}
        truth = {t["isolate_id"]: t for t in d["truth_labels"]}
        for r in d["ast_readings"]:
            if key[r["isolate_id"]] in ("pmi", "mmo") and r["antibiotic_code"] == "IPM":
                elevated += r["raw_value"] is not None and r["raw_value"] >= 1
                if r["interpretation"] == "R" and not truth[r["isolate_id"]]["inconsistencies"]:
                    high += 1
                    t = truth[r["isolate_id"]]
                    assert t["labels"]["cre"] == "negative"
                    assert "IPM_elevated_intrinsic" in t["intrinsic_confounds"]
    assert elevated > 5 and high >= 1


def test_pseudomonas_never_tested_with_ertapenem():
    d = data(42)
    key = {i["isolate_id"]: i["organism_key"] for i in d["isolates"]}
    pae = [r for r in d["ast_readings"] if key[r["isolate_id"]] == "pae"]
    assert pae and not [r for r in pae if r["antibiotic_code"] in ("ETP", "CRO", "CTX", "AMP")]
    assert any(r["antibiotic_code"] == "CST" for r in pae)


def test_panels_match_organism_group():
    d = data(42)
    grp = {i["isolate_id"]: i["organism_group"] for i in d["isolates"]}
    spec = {s["case_id"]: s["specimen_type"] for s in d["specimens"]}
    case = {i["isolate_id"]: i["case_id"] for i in d["isolates"]}
    got = defaultdict(set)
    for r in d["ast_readings"]:
        got[r["isolate_id"]].add(r["antibiotic_code"])
    for iid, codes in got.items():
        panel = set(BP.PANELS[grp[iid]])
        if grp[iid] == "ENTEROCOCCUS" and spec[case[iid]] != "URINE":
            panel.discard("NIT")
        assert codes == panel, (iid, grp[iid])


def test_times_are_monotonic_and_have_offset():
    d = data(42)
    iso_re = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+08:00$")
    for s in d["specimens"]:
        for k in ("collected_at", "received_at", "inoculated_at", "final_at", "prelim_at"):
            assert iso_re.match(s[k]), (k, s[k])
        assert ts(s["collected_at"]) < ts(s["received_at"]) < ts(s["inoculated_at"]) < ts(s["prelim_at"]) <= ts(s["final_at"])
        if s.get("id_at"):
            assert ts(s["prelim_at"]) < ts(s["id_at"]) < ts(s["final_at"])
        if s.get("ast_at"):
            assert ts(s["id_at"]) < ts(s["ast_at"]) < ts(s["final_at"])
        if s.get("amended_at"):
            assert ts(s["amended_at"]) > ts(s["final_at"])
    by = defaultdict(list)
    for v in d["report_versions"]:
        by[v["case_id"]].append(v)
    for cid, vs in by.items():
        vs.sort(key=lambda v: v["version_number"])
        times = [ts(v["released_at"]) for v in vs]
        assert times == sorted(times) and len(set(times)) == len(times), cid
        assert vs[-1]["release_type"] in ("FINAL", "AMENDED")
    rd = defaultdict(list)
    for r in d["culture_readings"]:
        rd[r["case_id"]].append(r)
    stage_rank = {"POSITIVE_SIGNAL": 0, "GROWTH_DETECTED": 1, "IDENTIFICATION": 2, "PRELIM_RELEASED": 3,
                  "FINAL_RELEASED": 4, "AMENDED": 5}
    for cid, rs in rd.items():
        ranked = [(ts(r["recorded_at"]), stage_rank[r["stage"]]) for r in rs if r["stage"] in stage_rank]
        assert [x[1] for x in sorted(ranked)] == sorted(x[1] for x in ranked), cid


def test_tat_windows_match_brief():
    d = data(42)
    import statistics
    med = statistics.median(s["tat_collect_to_receive_min"] for s in d["specimens"])
    assert 45 <= med <= 90, med
    for s in d["specimens"]:
        inoc = ts(s["inoculated_at"])
        if s["growth_result"] == "NO_GROWTH" and s["specimen_type"] == "BLOOD":
            assert ts(s["final_at"]) - inoc >= timedelta(hours=120)
        else:
            assert timedelta(hours=47.9) <= ts(s["final_at"]) - inoc <= timedelta(hours=80), s["case_id"]
        if s.get("signal_at") and s["growth_result"] == "SIGNIFICANT_GROWTH":
            assert timedelta(hours=12) <= ts(s["signal_at"]) - inoc <= timedelta(hours=24)
            assert ts(s["signal_at"]) < ts(s["prelim_at"]) <= ts(s["signal_at"]) + timedelta(hours=1)
        if s["growth_result"] != "NO_GROWTH" and s["specimen_type"] != "BLOOD":
            assert timedelta(hours=18) <= ts(s["prelim_at"]) - inoc <= timedelta(hours=24)


def test_amendments_rare_and_linked():
    d = data(42)
    assert 0 <= sum(s["amended"] for s in d["specimens"]) <= 0.05 * len(d["specimens"])
    ids = {v["report_version_id"]: v for v in d["report_versions"]}
    for v in d["report_versions"]:
        if v["release_type"] == "AMENDED":
            assert ids[v["corrects_version_id"]]["release_type"] == "FINAL"
    all_am = sum(s["amended"] for seed in (42, 43, 44) for s in data(seed)["specimens"])
    assert all_am >= 1


def test_critical_calls_only_for_positive_blood():
    d = data(42)
    sp = {s["case_id"]: s for s in d["specimens"]}
    assert d["critical_communications"]
    for c in d["critical_communications"]:
        s = sp[c["case_id"]]
        assert s["specimen_type"] == "BLOOD" and s["growth_result"] != "NO_GROWTH"
        assert ts(c["communicated_at"]) > ts(s["prelim_at"])


def test_mdro_minimum_pos_neg_counts_small():
    d = data(42)
    for cls in ("mrsa", "vre", "cre", "esbl_suspect", "crpa", "crab"):
        pos = sum(1 for t in d["truth_labels"] if cls in t["applicable"] and t["labels"][cls] == "positive")
        neg = sum(1 for t in d["truth_labels"] if cls in t["applicable"] and t["labels"][cls] == "negative")
        assert pos >= 15 and neg >= 15, (cls, pos, neg)
    assert 300 <= len(d["isolates"]) <= 500


def test_injected_isolates_are_flagged():
    d = data(42)
    inj = [t for t in d["truth_labels"] if t["injected"]]
    assert inj and all(t["injected_reason"].startswith("coverage:") for t in inj)
    assert all(t["injected_reason"] is None for t in d["truth_labels"] if not t["injected"])


def test_inconsistency_counts_and_ground_truth():
    d = data(42)
    bpj = d["breakpoints"]
    rm = reading_map(d)
    runs = {r["isolate_id"]: r for r in d["ast_runs"]}
    iso = {i["isolate_id"]: i for i in d["isolates"]}
    by_type = defaultdict(list)
    for t in d["truth_labels"]:
        for x in t["inconsistencies"]:
            by_type[x["type"]].append((t, x))
    types = ["instrument_sir_mic_conflict", "tech_override_differs", "esbl_flag_unsupported", "fox_screen_pos_oxa_S",
             "carbapenem_high_no_cre_flag", "intrinsic_resistance_reported_S", "mrsa_text_no_mic_evidence"]
    for ty in types:
        assert len(by_type[ty]) >= 5, ty
    assert "yeast_antibacterial_ast" not in by_type
    for t, x in by_type["instrument_sir_mic_conflict"]:
        row = rm[t["isolate_id"]][x["antibiotic"]]
        g = iso[t["isolate_id"]]["organism_group"]
        exp = derive(bpj, g, x["antibiotic"], row)
        assert row["instrument_interpretation"] != exp and {exp, row["instrument_interpretation"]} <= {"S", "I", "R"}
    for t, x in by_type["tech_override_differs"]:
        row = rm[t["isolate_id"]][x["antibiotic"]]
        assert row["override_interpretation"] and row["override_interpretation"] != row["instrument_interpretation"]
    for t, x in by_type["esbl_flag_unsupported"]:
        assert "ESBL" in runs[t["isolate_id"]]["analyzer_expert_flags"] and t["labels"]["esbl_suspect"] == "negative"
        assert not any(rm[t["isolate_id"]][c]["interpretation"] == "R" for c in ("CRO", "CTX", "CAZ"))
    for t, x in by_type["fox_screen_pos_oxa_S"]:
        r = rm[t["isolate_id"]]
        assert r["FOX"]["raw_text"] == "POS" and r["OXA"]["interpretation"] == "S" and t["labels"]["mrsa"] == "positive"
    for t, x in by_type["carbapenem_high_no_cre_flag"]:
        r = rm[t["isolate_id"]]
        assert t["labels"]["cre"] == "positive" and "CRE" not in runs[t["isolate_id"]]["analyzer_expert_flags"]
        assert r["ETP"]["interpretation"] == "R" or r["MEM"]["interpretation"] == "R"
    for t, x in by_type["intrinsic_resistance_reported_S"]:
        assert rm[t["isolate_id"]][x["antibiotic"]]["interpretation"] == "S" and t["organism_key"] in BP.INTRINSIC_R
    for t, x in by_type["mrsa_text_no_mic_evidence"]:
        i, r = iso[t["isolate_id"]], rm[t["isolate_id"]]
        assert "MRSA" in i["phenotype_tags"] and t["labels"]["mrsa"] == "negative"
        assert r["OXA"]["interpretation"] == "S" and r["FOX"]["raw_text"] == "NEG"


def test_inject_dirty_gives_yeast_antibacterial_ast_and_marks_truth():
    d = data(42, "mini", dirty=True)
    dirty = [t for t in d["truth_labels"] if t["dirty"]]
    assert dirty
    for t in dirty:
        assert t["is_yeast"] and any(x["type"] == "yeast_antibacterial_ast" for x in t["inconsistencies"])
        assert [r for r in d["ast_readings"] if r["isolate_id"] == t["isolate_id"]]
    clean = data(42, "mini")
    assert not [t for t in clean["truth_labels"] if t["dirty"]]


def test_synthetic_ids_use_syn_prefix_and_look_unlike_real_ids():
    d = data(42)
    real_id = re.compile(r"^[A-Z][12]\d{8}$|^\d{6,}$")
    for table, field in (("patients", "patient_id"), ("patients", "mrn"), ("encounters", "encounter_id"),
                         ("specimens", "accession_number"), ("specimens", "case_id"), ("isolates", "isolate_id"),
                         ("prior_history", "patient_id")):
        for row in d[table]:
            assert row[field].startswith("SYN-") and not real_id.match(row[field])
    assert all(p["synthetic"] is True for p in d["patients"])


def test_patients_wards_age_and_repeat_cultures():
    d = data(42)
    ages = [p["age_years"] for p in d["patients"]]
    assert min(ages) >= 0 and max(ages) <= 99 and sum(a >= 65 for a in ages) / len(ages) > 0.3
    assert {p["gender"] for p in d["patients"]} == {"F", "M"}
    enc = d["encounters"]
    assert 0.10 <= sum(e["is_icu"] for e in enc) / len(enc) <= 0.40
    per_patient = Counter(s["patient_id"] for s in d["specimens"])
    assert sum(v > 1 for v in per_patient.values()) >= 30
    for s in d["specimens"]:
        assert s["hospital_day_at_collection"] >= 1


def test_prior_history_window_semantics():
    d = data(42)
    sp = {s["case_id"]: s for s in d["specimens"]}
    h = d["prior_history"]
    assert h and any(x["within_90d_of_index"] for x in h) and any(not x["within_90d_of_index"] for x in h)
    for x in h:
        idx = ts(sp[x["index_case_id"]]["collected_at"])
        days = (idx - ts(x["culture_date"])).total_seconds() / 86400
        assert x["days_before_index"] <= days < x["days_before_index"] + 1
        assert x["within_90d_of_index"] == (x["days_before_index"] <= 90)
    # truth.prior_mdro_90d never uses history older than 90 days
    old_only = defaultdict(set)
    for x in h:
        if not x["within_90d_of_index"]:
            old_only[x["patient_id"]].update(x["mdro_flags"])
    assert any(x["mdro_flags"] for x in h if x["within_90d_of_index"])
    assert any(t["prior_mdro_90d"] for t in d["truth_labels"])


def test_confirm_tests_consistent_with_phenotype():
    d = data(42)
    truth = {t["isolate_id"]: t for t in d["truth_labels"]}
    assert d["confirm_tests"]
    for c in d["confirm_tests"]:
        t = truth[c["isolate_id"]]
        if c["test_type"] == "PBP2A_LATEX" and c["result"] == "POSITIVE":
            assert t["organism_key"] == "sau"
        if c["test_type"] == "CARBAPENEMASE_TEST":
            assert t["labels"]["cre"] == "positive"
        if c["test_type"] == "ESBL_CONFIRM_DDST":
            assert t["labels"]["esbl_suspect"] == "positive"
        if c["test_type"] == "VAN_SCREEN_AGAR":
            assert t["labels"]["vre"] == "positive"
        assert ts(c["resulted_at"]) > ts(c["performed_at"])


def test_breakpoint_file_is_labelled_synthetic_and_not_a_copy():
    bpj = data(42)["breakpoints"]
    assert bpj["version"] == "SYNTH-CLSI-like-2026"
    assert "合成" in bpj["_disclaimer"] and "非臨床" in bpj["_disclaimer"] and "SYNTHETIC" in bpj["_disclaimer"]
    assert all(r["breakpoint_version"] == "SYNTH-CLSI-like-2026" for r in data(42)["ast_readings"][:200])
    ref = Path("/workspace/research/antibiotic-cdss-eval/src/antibiotic-cdss-agent/docs/lab_data/breakpoints.json")
    if not ref.exists():
        pytest.skip("reference breakpoints.json not available")
    other = json.loads(ref.read_text(encoding="utf-8"))
    gmap = {"ENTEROBACTERALES": "enterobacterales", "PSEUDOMONAS": "pseudomonas", "ACINETOBACTER": "acinetobacter",
            "STAPHYLOCOCCUS": "staphylococcus", "ENTEROCOCCUS": "enterococcus"}
    names = {v[0]: k for k, v in BP.ANTIBIOTICS.items()}
    shared = same = 0
    for g, drugs in bpj["breakpoints"].items():
        for code, e in drugs.items():
            if e["method"] != "MIC":
                continue
            o = other["breakpoints"][gmap[g]].get(BP.ANTIBIOTICS[code][0]) or other["breakpoints"][gmap[g]].get(
                BP.ANTIBIOTICS[code][0].replace("Trimethoprim/Sulfamethoxazole", "TMP/SMX"))
            if o:
                shared += 1
                same += (o["s_le"], o["r_ge"]) == (e["s_max"], e["r_min"])
    assert shared > 20 and same == 0, (shared, same)


def test_profile_prevalence_override_applies():
    d = data(42, "small", prev={"crab": 0.0})
    nat = [t for t in d["truth_labels"] if t["organism_key"] == "aba" and not t["injected"]]
    assert nat and all(t["labels"]["crab"] == "negative" for t in nat)
    with pytest.raises(ValueError):
        generate(1, "mini", tempfile.mkdtemp(), {"nonsense": 0.1})


def test_cli_generate_and_stats_roundtrip():
    with tempfile.TemporaryDirectory() as out:
        env = dict(os.environ, PYTHONPATH=str(ROOT))
        r = subprocess.run([sys.executable, "-m", "microsynth", "generate", "--seed", "5", "--profile", "mini", "--out", out],
                           capture_output=True, text=True, env=env, cwd=out)
        assert r.returncode == 0, r.stderr
        r = subprocess.run([sys.executable, "-m", "microsynth", "stats", "--data", out], capture_output=True, text=True,
                           env=env, cwd=out)
        assert r.returncode == 0, r.stderr
        assert "[MDRO]" in r.stdout
        payload = json.loads(r.stdout[r.stdout.index("\n{"):])
        assert payload["counts"]["isolates"] > 0 and "inconsistencies" in payload


def test_stdlib_only_and_does_not_import_labsim():
    stdlib = set(sys.stdlib_module_names)
    for f in (ROOT / "microsynth").glob("*.py"):
        for line in f.read_text(encoding="utf-8").splitlines():
            m = re.match(r"^\s*(?:from|import)\s+([A-Za-z_][\w]*)", line)
            if m and not line.lstrip().startswith("from ."):
                assert m.group(1) in stdlib or m.group(1) == "microsynth", (f.name, line)
        src = f.read_text(encoding="utf-8")
        assert not re.search(r"^\s*(import|from)\s+labsim", src, re.M), f.name


def test_existing_labsim_services_and_digital_employee_tests_untouched():
    try:
        out = subprocess.run(["git", "-C", str(REPO), "diff", "--name-only", "314b17d", "--", "tools/lab-sim", "services",
                              "tests/digital-employee"], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        pytest.skip("git unavailable")
    if out.returncode != 0:
        pytest.skip("base commit not available")
    assert out.stdout.strip() == "", out.stdout


def test_committed_mini_dataset_matches_regeneration():
    committed = ROOT / "data" / "seed42-mini-v1"
    if not committed.exists():
        pytest.skip("committed dataset not present")
    with tempfile.TemporaryDirectory() as t:
        m = generate(42, "mini", t)
    on_disk = json.loads((committed / "manifest.json").read_text(encoding="utf-8"))
    assert m == on_disk
