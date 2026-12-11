"""T33-IMP-02: single-patient / single-accession lookup tool: role, unit scope (foreign == absent), one reference per call, window params, audit, rate limit."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime
from types import SimpleNamespace

import pytest

from app.clinical import patient_lookup as P
from app.core.auth import AgentUserContext
from app.core.errors import AgentError

CTX = AgentUserContext(user_id="2001", login_name="tech_a", roles=["Results"], lab_units=["56"])


class FakeDb:
    def __init__(self):
        self.rows = []

    def add(self, r):
        self.rows.append(r)

    def flush(self):
        pass

    def commit(self):
        pass


class _Res:
    def __init__(self, rows):
        self._r = rows

    def fetchall(self):
        return self._r


class Conn:
    """visible = {'patients': {NATIONAL_ID: patient_id}, 'accessions': {ACC: patient_id}}; everything else is invisible (what the scoped views return for foreign data)."""

    def __init__(self, visible, log):
        self.v, self.log = visible, log

    def execute(self, stmt, params=None):
        sql, p = str(stmt), params or {}
        self.log.append((sql, dict(p)))
        if "FROM de_scope.patient_ref" in sql:
            pid = self.v["patients"].get(p["r"])
            return _Res([(pid,)] if pid else [])
        if "FROM de_scope.sample s WHERE upper(s.accession_number)" in sql:
            return _Res([(1,)] if p["r"] in self.v["accessions"] else [])
        if "DISTINCT patient_id FROM de_scope.sample_patient" in sql:
            pid = self.v["accessions"].get(p["r"])
            return _Res([(pid,)] if pid else [])
        if "FROM de_scope.sample_patient sp" in sql:
            return _Res([("ACC-1", "Glucose", "5.1", datetime(2026, 6, 5, 10, 0), datetime(2026, 6, 5, 10, 0), datetime(2026, 6, 5, 11, 0)), ("ACC-1", "Urea", "4", datetime(2026, 6, 5), None, None)])
        if "FROM de_scope.sample s JOIN" in sql:
            return _Res([("ACC-1", "Glucose", None, datetime(2026, 6, 5), datetime(2026, 6, 5), datetime(2026, 6, 6)), ("ACC-1", "Urea", None, datetime(2026, 6, 5), None, None)])
        return _Res([])


@pytest.fixture()
def env(monkeypatch):
    P.reset_rate_limit()
    log, events = [], []
    visible = {"patients": {"INF000010": 49}, "accessions": {"ACL26-0031": 49}}

    @contextmanager
    def fake_scoped(engine, ctx, settings, timeout_ms):
        yield Conn(visible, log)

    class W:
        enabled = True

        def record(self, ctx, **k):
            events.append(k)

    monkeypatch.setattr(P, "scoped_connection", fake_scoped)
    monkeypatch.setattr(P, "get_oe_audit", lambda: W())
    return SimpleNamespace(log=log, events=events, engine=SimpleNamespace(dialect=SimpleNamespace(name="postgresql")), visible=visible)


def _go(env, msg, ctx=CTX, **args):
    db = FakeDb()
    refs = P.extract_refs(msg)
    out = P.lookup_patient_records(db, None, ctx, {"ref": refs[0] if refs else "", **args}, msg, locale="en", engine=env.engine)
    return out, db


def test_own_unit_patient_results_are_returned_and_audited(env):
    out, db = _go(env, "latest results of INF000010")
    assert out["found"] and out["ref_kind"] == "patient" and len(out["table_rows"]) == 2 and out["table_rows"][0][1] == "Glucose" and out["table_rows"][1][4] == "pending"
    assert out["table_columns"] == ["accession", "test", "value", "date", "status"]
    a = db.rows[0]
    assert a.action_type == "PHI_ACCESS" and a.tool_name == "lookup_patient_records" and a.outcome == "SUCCESS" and a.user_id == "2001"
    assert a.input_summary["phi_access"]["patient_pseudo_id"].startswith("pp:") and a.input_summary["ref_hmac_sha256_16"] == P.ref_hash("INF000010") and "INF000010" not in repr(a.input_summary)
    ev = env.events[0]
    assert ev["action"] == "DE_PATIENT_LOOKUP" and ev["patient_ids"] == [49] and ev["result"] == "ALLOW" and ev["purpose"] == "VALIDATION" and ev["rows"] == 2


def test_foreign_and_absent_answer_identically(env):
    foreign, d1 = _go(env, "results of INF000002")            # exists in another unit: not in the scoped views
    ghost, d2 = _go(env, "results of INF000999")
    strip = lambda o: {k: (v.replace("INF000002", "X").replace("INF000999", "X") if isinstance(v, str) else v) for k, v in o.items() if k != "ref"}  # noqa: E731
    assert not foreign["found"] and foreign["reason"] == "NOT_FOUND" and strip(foreign) == strip(ghost)
    assert [(r.outcome, r.error_code) for r in d1.rows] == [(r.outcome, r.error_code) for r in d2.rows] == [("DENIED", "NOT_FOUND")]
    assert all(e["patient_ids"] == [] and e["reason_code"] == "NOT_FOUND" for e in env.events)


def test_accession_status(env):
    out, _ = _go(env, "ACL26-0031 的狀態", kind="status")
    assert out["found"] and out["ref_kind"] == "accession" and "1 released" in out["summary_text"]
    assert env.events[0]["patient_ids"] == [49]
    ghost, _ = _go(env, "status of ACL26-GHOST-31", kind="status")
    assert ghost["reason"] == "NOT_FOUND"


def test_role_required_and_audited(env):
    rcp = AgentUserContext(user_id="9", login_name="rcp", roles=["Reception"], lab_units=["56"])
    db = FakeDb()
    with pytest.raises(AgentError) as e:
        P.lookup_patient_records(db, None, rcp, {"ref": "INF000010"}, "results of INF000010", engine=env.engine)
    assert e.value.status_code == 403 and [(r.outcome, r.error_code) for r in db.rows] == [("DENIED", "RBAC_FORBIDDEN")] and env.log == []


def test_one_reference_only_and_reference_must_be_typed(env):
    out, db = _go(env, "results of INF000010 and INF000011")
    assert out["reason"] == "MULTIPLE_REFS" and env.log == []
    with pytest.raises(AgentError) as e:                                   # a model-supplied id that the user never typed
        P.lookup_patient_records(FakeDb(), None, CTX, {"ref": "INF000010"}, "what are my recent results", engine=env.engine)
    assert e.value.status_code == 422 and env.log == []
    out, _ = _go(env, "results of INF000010", ref="INF000777")              # typed id wins over the model's
    assert out["ref"] == "INF000010"
    assert all(p.get("p") in (None, 49) for _, p in env.log)


@pytest.mark.parametrize("args", [{"days": 0}, {"days": 99999}, {"days": "x"}, {"since": "2026-13-01"}, {"since": "2026-06-30", "until": "2026-06-01"}, {"since": "2000-01-01", "until": "2026-06-01"}])
def test_bad_window_rejected(env, args):
    with pytest.raises(AgentError) as e:
        _go(env, "results of INF000010", **args)
    assert e.value.status_code == 422 and env.log == []


def test_window_params_reach_the_query(env):
    _go(env, "results of INF000010", since="2026-06-01", until="2026-06-30")
    _, p = [x for x in env.log if "since" in x[1]][-1]
    assert p["since"] == date(2026, 6, 1) and p["until"] == date(2026, 6, 30)
    _go(env, "results of INF000010", days=90)
    _, p = [x for x in env.log if "since" in x[1]][-1]
    assert (p["until"] - p["since"]).days == 90
    out, _ = _go(env, "results of INF000010")
    assert (date.fromisoformat(out["window"]["until"]) - date.fromisoformat(out["window"]["since"])).days == P.DEFAULT_DAYS


def test_rate_limit(env):
    for _ in range(P.RATE_LIMIT):
        _go(env, "results of INF000010")
    with pytest.raises(AgentError) as e:
        _go(env, "results of INF000010")
    assert e.value.status_code == 429


def test_no_engine_is_unavailable_not_invented(env):
    env.engine = None
    out, db = _go(env, "results of INF000010")
    assert out["reason"] == "DATA_UNAVAILABLE" and not out["found"] and db.rows[0].outcome == "FAILED"


def test_answer_has_no_identity_columns(env):
    out, _ = _go(env, "results of INF000010")
    blob = repr(out).lower()
    for w in ("first_name", "last_name", "birth", "address", "phone"):
        assert w not in blob
    assert all("person" not in s and "first_name" not in s and "last_name" not in s for s, _ in env.log)       # the queries never touch names


def test_ref_hash_is_keyed_not_plain_sha256(monkeypatch):
    """T33-BR5-1-08: the audit reference hash must not be reproducible from the public id alone (6-digit ids are enumerable), and must depend on the key."""
    import hashlib
    monkeypatch.setattr(P, "_REF_KEY", None)
    monkeypatch.setenv("DE_AUDIT_REF_HMAC_KEY", "unit-test-key-one")
    h1 = P.ref_hash("INF000010")
    assert h1 == P.ref_hash("inf000010") and len(h1) == 16 and h1 != P.ref_hash("INF000011")
    assert h1 != hashlib.sha256(b"INF000010").hexdigest()[:16]                       # the old, enumerable form
    assert not any(hashlib.sha256(f"INF{n:06d}".encode()).hexdigest()[:16] == h1 for n in range(0, 100))
    monkeypatch.setattr(P, "_REF_KEY", None)
    monkeypatch.setenv("DE_AUDIT_REF_HMAC_KEY", "unit-test-key-two")
    assert P.ref_hash("INF000010") != h1                                               # a different key gives a different value
    monkeypatch.setattr(P, "_REF_KEY", None)
    monkeypatch.delenv("DE_AUDIT_REF_HMAC_KEY")
    assert len(P.ref_hash("INF000010")) == 16                                          # falls back to a bridge-secret derived / random key
    monkeypatch.setattr(P, "_REF_KEY", None)
