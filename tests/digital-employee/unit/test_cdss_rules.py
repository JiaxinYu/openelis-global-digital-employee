"""P1: deterministic AST review rules (pure functions, synthetic data only)."""
from __future__ import annotations

import json
import re

import pytest

from app.clinical import ast_rules as R
from app.clinical.microsynth_adapter import MicroSynthDataset
from app.clinical.oracle_eval import EXPECTED_RULE, evaluate
from fixtures.cdss_support import FakeProvider, generate_synth

P = FakeProvider()


def rd(code, text=None, method="MIC", inst=None, rep=None, ovr=None, disk=None):
    return R.ReadingInput(code, method, raw_text=text, disk_mm=disk, instrument_sir=inst, override_sir=ovr, reported_sir=rep)


def iso(key, readings, **kw):
    return R.IsolateInput("SYN-I1", key, kw.pop("name", key), readings=readings, **kw)


@pytest.fixture(scope="module")
def ds42(tmp_path_factory):
    return MicroSynthDataset(generate_synth(42, tmp_path_factory.mktemp("ms42")))


# ---- MIC parsing / derivation -------------------------------------------------
@pytest.mark.parametrize(
    "text,exp",
    [("<=0.5", ("<=", 0.5)), (">=64", (">=", 64.0)), ("<2", ("<", 2.0)), (">8", (">", 8.0)), ("4", ("=", 4.0)), ("POS", None), ("", None), (None, None)],
)
def test_parse_mic_operators(text, exp):
    assert R.parse_mic(text) == exp


@pytest.mark.parametrize(
    "text,exp",
    [("2", "S"), ("4", "I"), ("8", "R"), ("<=1", "S"), ("<=4", None), (">=8", "R"), (">=4", None), (">4", "R"), ("<2", "S"), ("<8", None)],
)
def test_derive_sir_mic_boundaries_and_censoring(text, exp):
    assert R.derive_sir(P, "ENT", "ABX1", mic_text=text) == exp


def test_derive_sir_disk_and_screen_and_missing():
    assert R.derive_sir(P, "ENT", "ABX1", disk_mm=20) == "S"
    assert R.derive_sir(P, "ENT", "ABX1", disk_mm=14) == "R"
    assert R.derive_sir(P, "ENT", "ABX1", disk_mm=17) == "I"
    assert R.derive_sir(P, "ENT", "FOX", screen="POS") == "R"
    assert R.derive_sir(P, "ENT", "FOX", screen="NEG") == "S"
    assert R.derive_sir(P, "ENT", "NOPE", mic_text="1") is None


def test_no_s_category_drug_never_s():
    assert R.derive_sir(P, "ENT", "ABX2", mic_text="1") == "I"
    assert R.derive_sir(P, "ENT", "ABX2", mic_text="<=1") == "I"
    assert R.derive_sir(P, "ENT", "ABX2", mic_text="4") == "R"


# ---- validate_interpretation --------------------------------------------------
def test_validate_warns_on_s_r_contradiction_only():
    f = R.validate_interpretation(P, iso("ecoli", [rd("ABX1", "16", inst="S", rep="S")]))
    assert [x.rule_id for x in f] == ["AST-SR-CONTRADICT", "AST-SR-CONTRADICT"]


def test_validate_does_not_warn_on_intermediate():
    # derived I vs reported S / R: no warning (I never warns)
    for rep in ("S", "R"):
        assert R.validate_interpretation(P, iso("ecoli", [rd("ABX1", "4", inst=rep, rep=rep)])) == []


def test_validate_intrinsic_reported_s_warns():
    f = R.validate_interpretation(P, iso("kpn", [rd("ABX1", "1", inst="S", rep="S")]))
    assert any(x.rule_id == "AST-INTRINSIC-S" for x in f)


def test_validate_yeast_runs_no_antibacterial_rules():
    y = R.IsolateInput("SYN-I2", "cal", "Candida albicans", is_yeast=True, readings=[rd("ABX1", "16", inst="S", rep="S")])
    assert R.validate_interpretation(P, y) == []
    assert R.review_isolate(P, y)["findings"] == []
    assert all(v["screen"] == "not_applicable" for v in R.screen_mdro(P, y).values())


# ---- MDRO screens -------------------------------------------------------------
def scr(key, readings, **kw):
    return R.screen_mdro(P, iso(key, readings, **kw))


def test_mdro_positive_and_negative_for_six_classes():
    cases = {
        "mrsa": ("sau", [rd("OXA", "8")], [rd("OXA", "1")]),
        "vre": ("efm", [rd("VAN", ">=64")], [rd("VAN", "2")]),
        "cre": ("kpn", [rd("ETP", "4")], [rd("ETP", "0.25")]),
        "esbl": ("ecoli", [rd("CRO", "16"), rd("ETP", "0.25")], [rd("CRO", "0.5")]),
        "crpa": ("pae", [rd("MEM", "8")], [rd("MEM", "0.5")]),
        "crab": ("aba", [rd("IPM", ">=16")], [rd("IPM", "<=0.25")]),
    }
    for cls, (key, pos, neg) in cases.items():
        p, n = scr(key, pos)[cls], scr(key, neg)[cls]
        assert p["screen"] == "positive" and p["suspected"] is True, cls
        assert n["screen"] == "negative" and n["suspected"] is False, cls
        assert "detected" not in p and "confirmed" not in p


def test_mrsa_by_cefoxitin_screen_positive():
    r = scr("sau", [rd("FOX", "POS", method="SCREEN")])["mrsa"]
    assert r["screen"] == "positive"


@pytest.mark.parametrize("key", ["pmi", "mmo"])
def test_proteus_morganella_imipenem_alone_is_not_cre(key):
    assert scr(key, [rd("IPM", "8"), rd("ETP", "0.25")])["cre"]["screen"] == "negative"
    # but acquired resistance shown by ertapenem/meropenem still counts
    assert scr(key, [rd("IPM", "8"), rd("MEM", "8")])["cre"]["screen"] == "positive"


def test_proteus_by_name_also_excluded():
    i = R.IsolateInput("x", "ecoli", "Providencia rettgeri", readings=[rd("IPM", "8")])
    assert R.screen_mdro(P, i)["cre"]["screen"] == "negative"


def test_esbl_wording_and_exclusions():
    r = scr("ecoli", [rd("CRO", "16"), rd("ETP", "0.25")])["esbl"]
    assert r["wording_zh"] == "ESBL 疑似（可能是 ESBL 或 AmpC，需確認試驗）"
    assert r["needs_confirmation"] is True
    # AmpC producer organism class is not screened for ESBL; carbapenem-R is CRE, not ESBL
    assert scr("ecl", [rd("CRO", "16")])["esbl"]["screen"] == "not_applicable"
    assert scr("kpn", [rd("CRO", "16"), rd("ETP", "8")])["esbl"]["screen"] == "negative"


def test_indeterminate_when_no_data():
    assert scr("sau", [])["mrsa"]["screen"] == "indeterminate"


def test_rules_have_ids_and_version():
    r = scr("sau", [rd("OXA", "8")])["mrsa"]
    assert r["rule_id"] == "MDRO-MRSA-SCREEN" and r["rule_version"] == R.RULE_VERSION == "ast-rules@0.1.0"


def test_rules_do_not_need_a_db_connection():
    # Pure functions: no connection argument anywhere; run with provider only.
    import inspect

    for fn in (R.parse_mic, R.derive_sir, R.validate_interpretation, R.screen_mdro, R.concordance, R.review_isolate):
        assert not any("conn" in p or p in ("db", "session", "engine") for p in inspect.signature(fn).parameters)


def test_output_carries_disclaimer_and_pending_and_no_drug_advice():
    out = R.review_isolate(P, iso("sau", [rd("OXA", "8", inst="R", rep="R")]))
    blob = json.dumps(out, ensure_ascii=False)
    assert R.PENDING_ZH in blob and R.DISCLAIMER_ZH in blob
    assert not re.search(r"建議使用|建議停用|停用|劑量|療程|recommend|should (use|take)|dose|dosage|mg/kg", blob, re.I)


# ---- concordance -------------------------------------------------------------
def test_concordance_three_way():
    i = iso("ecoli", [rd("CRO", "16"), rd("ETP", "0.25")], analyzer_flags=[], report_flags=[])
    c = R.concordance(P, i)
    assert c["classes"]["esbl"] == {"derived": True, "analyzer_flag": False, "report_text": False, "agree": False}
    assert {f.rule_id for f in c["findings"]} == {"AST-CONC-FLAG-MISSING", "AST-CONC-TEXT-MISSING"}
    ok = R.concordance(P, iso("ecoli", [rd("CRO", "16"), rd("ETP", "0.25")], analyzer_flags=["ESBL"], report_flags=["ESBL"]))
    assert ok["findings"] == [] and ok["classes"]["esbl"]["agree"] is True


# ---- oracle on synthetic seed 42 small ---------------------------------------
def test_seed42_all_seven_inconsistency_types_are_caught(ds42):
    ev = evaluate(ds42)
    assert ev["missed"] == []
    for ty in EXPECTED_RULE:
        assert ev["inconsistency"][ty]["total"] == 6, ty
        assert ev["inconsistency"][ty]["caught"] == 6, ty


def test_seed42_sensitivity_specificity_computed_for_six_classes(ds42):
    ev = evaluate(ds42)
    assert set(ev["per_class"]) == set(R.MDRO_CLASSES)
    for c, m in ev["per_class"].items():
        assert m["tp"] + m["fn"] > 0 and m["tn"] + m["fp"] > 0, c
        assert m["sensitivity"] == pytest.approx(m["tp"] / (m["tp"] + m["fn"]))
        assert m["specificity"] == pytest.approx(m["tn"] / (m["tn"] + m["fp"]))


def test_seed42_clean_isolates_have_no_false_alarms(ds42):
    ev = evaluate(ds42)
    assert ev["clean_isolates"] > 100 and ev["clean_with_findings"] == 0


def test_sensitivity_specificity_function_edges():
    m = R.sensitivity_specificity([(True, True), (True, False), (False, False), (False, True), (False, False)])
    assert (m["tp"], m["fn"], m["tn"], m["fp"]) == (1, 1, 2, 1)
    assert R.sensitivity_specificity([])["sensitivity"] is None


def test_adapter_rejects_unsupported_profile(tmp_path):
    d = generate_synth(42, tmp_path / "mini", profile="mini")
    with pytest.raises(ValueError):
        MicroSynthDataset(d)


def test_rules_work_with_connection_object_none_and_import_no_db_or_network_modules(monkeypatch):
    """Safety rule 3: the rule module cannot write to OE. No connection exists to pass (None), nothing is opened."""
    import socket
    import sys
    from pathlib import Path

    db = None  # the "connection object"
    monkeypatch.setattr(socket, "socket", lambda *a, **k: (_ for _ in ()).throw(AssertionError("network used")))
    out = R.review_isolate(P, iso("sau", [rd("OXA", "8", inst="R", rep="R")]))
    assert db is None and out["mdro_screen"]["mrsa"]["screen"] == "positive"
    src = Path(R.__file__).read_text(encoding="utf-8")
    for banned in ("sqlalchemy", "psycopg", "import requests", "httpx", "socket", "INSERT", "UPDATE ", "DELETE "):
        assert banned not in src, banned


@pytest.mark.parametrize("seed", [43, 44])
def test_other_seeds_also_catch_all_seven_types_without_false_alarms(tmp_path_factory, seed):
    ev = evaluate(MicroSynthDataset(generate_synth(seed, tmp_path_factory.mktemp(f"ms{seed}"))))
    assert ev["missed"] == [] and ev["clean_with_findings"] == 0
    assert all(v["caught"] == v["total"] == 6 for v in ev["inconsistency"].values())
