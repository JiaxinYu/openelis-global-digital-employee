"""T33-IMP-01: the clinical rule check reads OpenELIS micro / AST data (scoped views) with a fixture fallback; aggregate output carries no isolate / person identifier."""
from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from app.clinical import oe_micro
from app.clinical import rule_check_tool as T
from app.core.auth import AgentUserContext

CTX = AgentUserContext(user_id="2001", login_name="tech_a", roles=["Results"], lab_units=["56"])
ISOLATES = [("i-1", "Escherichia coli", None, "Escherichia coli / CRE"), ("i-2", "Staphylococcus aureus", None, "Staphylococcus aureus / MRSA"), ("i-3", "Pseudomonas aeruginosa", None, "Pseudomonas aeruginosa / WildType")]
READINGS = [("i-1", "Meropenem", None, "MIC", ">=8 ug/mL", "ug/mL", "RESISTANT", None, None), ("i-1", "Ertapenem", None, "MIC", ">=4 ug/mL", "ug/mL", "RESISTANT", None, None),
            ("i-2", "Oxacillin", None, "MIC", "4 ug/mL", "ug/mL", "RESISTANT", None, None), ("i-2", "Cefoxitin", None, "MIC", ">=8 ug/mL", "ug/mL", "RESISTANT", None, None), ("i-3", "Meropenem", None, "MIC", "0.5 ug/mL", "ug/mL", "SUSCEPTIBLE", None, None)]


class FakeDb:
    def __init__(self):
        self.rows = []

    def add(self, row):
        self.rows.append(row)

    def flush(self):
        pass

    def commit(self):
        pass


class _Res:
    def __init__(self, rows):
        self._r = rows

    def fetchall(self):
        return self._r


class FakeConn:
    def __init__(self, isolates):
        self.isolates, self.sqls = isolates, []

    def execute(self, stmt, params=None):
        sql = str(stmt)
        self.sqls.append(sql)
        if "de_scope.micro_isolate" in sql:
            return _Res(self.isolates)
        if "de_scope.micro_ast_reading" in sql:
            return _Res(READINGS)
        return _Res([])


@pytest.fixture()
def fake_oe(monkeypatch):
    conns = []

    @contextmanager
    def fake_scoped(engine, ctx, settings, timeout_ms):
        c = FakeConn(engine.isolates)
        conns.append(c)
        yield c

    monkeypatch.setattr(oe_micro, "scoped_connection", fake_scoped)
    return conns


def _engine(isolates=ISOLATES):
    return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"), isolates=isolates)


@pytest.fixture(scope="module")
def small_fixture(tmp_path_factory):
    from fixtures.cdss_support import generate_synth
    return generate_synth(42, tmp_path_factory.mktemp("small42_r5"), profile="small")


def _settings(path, src="auto"):
    return SimpleNamespace(cdss_fixture_dir=str(path), cdss_data_source=src)


def _run(small_fixture, src, engine, mode="mdro_screen", ctx=CTX):
    T._load.cache_clear()
    db = FakeDb()
    return T.run_clinical_rule_check(db, _settings(small_fixture, src), ctx, {"mode": mode}, locale="en", clinlims_engine=engine), db


def test_auto_reads_oe_scoped_data(small_fixture, fake_oe):
    out, db = _run(small_fixture, "auto", _engine())
    assert out["data_source"] == "oe_scoped" and out["summary"]["isolates"] == 3
    assert out["summary"]["screen_counts"]["cre"]["positive"] == 1
    assert "oe_scoped" in out["banner"] and "SYNTHETIC DEMO" not in out["banner"]
    assert [r.outcome for r in db.rows] == ["SUCCESS"] and db.rows[0].input_summary["data_source"] == "oe_scoped"
    assert all("de_scope." in s for s in fake_oe[0].sqls)          # only the scoped views are read


def test_oe_aggregate_has_no_isolate_or_person_identifier(small_fixture, fake_oe):
    out, _ = _run(small_fixture, "auto", _engine(), mode="ast_validate")
    assert out["data_source"] == "oe_scoped" and "flagged_examples" not in out
    blob = repr(out)
    for needle in ("i-1", "i-2", "i-3", "patient", "isolate_ref"):
        assert needle not in blob.replace("isolates", ""), needle


def test_auto_falls_back_to_fixture_without_engine_or_data(small_fixture, fake_oe):
    out, _ = _run(small_fixture, "auto", None)
    assert out["data_source"] == "synthetic_fixture" and out["source_fallback"] == "oe_data_not_available_for_scope" and out["summary"]["isolates"] == 358
    out, _ = _run(small_fixture, "auto", _engine([]))
    assert out["data_source"] == "synthetic_fixture" and out["source_fallback"]


def test_fixture_mode_ignores_oe(small_fixture, fake_oe):
    out, _ = _run(small_fixture, "fixture", _engine())
    assert out["data_source"] == "synthetic_fixture" and "source_fallback" not in out and fake_oe == []


def test_oe_mode_never_falls_back(small_fixture, fake_oe):
    out, db = _run(small_fixture, "oe", _engine([]))
    assert out["available"] is False and out["error_code"] == "OE_DATA_UNAVAILABLE" and out["data_source"] == "oe_scoped"
    assert [r.outcome for r in db.rows] == ["FAILED"]


def test_both_combines(small_fixture, fake_oe):
    out, _ = _run(small_fixture, "both", _engine())
    assert out["data_source"] == "oe_scoped+synthetic_fixture" and out["summary"]["isolates"] == 3 + 358


def test_isolate_ref_uses_fixture_only(small_fixture, fake_oe):
    T._load.cache_clear()
    db = FakeDb()
    ref = next(iter(T._load(str(small_fixture)).truth))
    out = T.run_clinical_rule_check(db, _settings(small_fixture, "auto"), CTX, {"mode": "ast_validate", "isolate_ref": ref}, locale="en", clinlims_engine=_engine())
    assert out["data_source"] == "synthetic_fixture" and out["scope"] == "single" and fake_oe == []


def test_rbac_still_enforced_before_any_read(small_fixture, fake_oe):
    from app.core.errors import AgentError
    ctx = AgentUserContext(user_id="9", login_name="rcp", roles=["Reception"], lab_units=["56"])
    with pytest.raises(AgentError):
        _run(small_fixture, "auto", _engine(), ctx=ctx)
    assert fake_oe == []


def test_name_mapping():
    assert oe_micro.organism_key("Klebsiella pneumoniae", None) == "kpn" and oe_micro.organism_key("x", "ECOLI") == "ecoli"
    assert oe_micro.antibiotic_code("Piperacillin/Tazobactam", None) == "TZP" and oe_micro.antibiotic_code("Foo", "abc") == "ABC"
    assert oe_micro._mic_text(">=8 ug/mL") == ">=8" and oe_micro._mic_text("0.5 ug/mL") == "0.5"
