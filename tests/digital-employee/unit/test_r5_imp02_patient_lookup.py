"""T33-IMP-02: single-patient / single-accession lookup tool: role, unit scope (foreign == absent), one reference per call, window params, audit, rate limit."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime
from types import SimpleNamespace

import pytest

from app.audit import ref_hmac as H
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


KEY1 = "k1-" + "a1b2c3d4e5f60718293a4b5c6d7e8f90" * 2         # synthetic test keys (>= 32 bytes, not placeholders)
KEY2 = "k2-" + "0f9e8d7c6b5a49382716a5b4c3d2e1f0" * 2


@pytest.fixture()
def env(monkeypatch):
    monkeypatch.setenv("DE_AUDIT_HMAC_KEY", KEY1)
    monkeypatch.delenv("DE_AUDIT_HMAC_KEY_PREVIOUS", raising=False)
    H.reset_for_tests()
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


def test_ref_hash_is_keyed_not_plain_sha256(env):
    """T33-BR5-1-08: the audit reference hash must not be reproducible from the public id alone (6-digit ids are enumerable), and must depend on the key."""
    import hashlib
    h1 = P.ref_hash("INF000010")
    assert h1 == P.ref_hash("inf000010") and len(h1) == 16 and h1 != P.ref_hash("INF000011")
    assert h1 != hashlib.sha256(b"INF000010").hexdigest()[:16]                       # the old, enumerable form
    assert not any(hashlib.sha256(f"INF{n:06d}".encode()).hexdigest()[:16] == h1 for n in range(0, 100))


def test_same_ref_different_key_differs(env, monkeypatch):
    h1 = H.ref_digest("INF000010")
    monkeypatch.setenv("DE_AUDIT_HMAC_KEY", KEY2)
    h2 = H.ref_digest("INF000010")
    assert h1[1] != h2[1] and h1[0] != h2[0]


def test_key_id_is_fingerprint_of_key_not_the_key(env):
    import hashlib
    import hmac
    kid, _ = H.ref_digest("INF000010")
    assert kid == hmac.new(KEY1.encode(), b"oe-de-audit-key-id-v1", hashlib.sha256).hexdigest()[:8] and len(kid) == 8
    assert kid not in KEY1 and kid != hashlib.sha256(KEY1.encode()).hexdigest()[:8]


def test_audit_rows_carry_key_id_and_hash(env):
    _, db = _go(env, "results of INF000010")
    s = db.rows[0].input_summary
    assert s["key_id"] == "k" + H.current_key().key_id and s["ref_hmac_sha256_16"] == H.ref_digest("INF000010")[1]


@pytest.mark.parametrize("bad", ["", "short-key", "x" * 31, "<generate: openssl rand -hex 32>", "change-me-" + "z9y8x7w6v5u4t3s2r1q0" * 2, "a" * 64, "0123456789abcdef0123456789abcdef"[:31]])
def test_missing_or_weak_key_fails_closed(env, monkeypatch, bad):
    monkeypatch.setenv("DE_AUDIT_HMAC_KEY", bad)
    H.reset_for_tests()
    assert H.current_key() is None
    with pytest.raises(H.AuditKeyUnavailable):
        H.ref_digest("INF000010")
    with pytest.raises(AgentError) as ei:
        _go(env, "results of INF000010")
    assert ei.value.code == "DATA_UNAVAILABLE" and ei.value.status_code == 503
    assert env.log == []                                                               # no scoped query was issued
    db = FakeDb()
    with pytest.raises(AgentError):
        P.lookup_patient_records(db, None, CTX, {"ref": "INF000010"}, "results of INF000010", locale="en", engine=env.engine)
    assert db.rows[0].error_code == "DATA_UNAVAILABLE" and db.rows[0].input_summary["ref_hmac_sha256_16"] is None and db.rows[0].input_summary["key_id"] is None


def test_no_random_fallback_when_unset(env, monkeypatch):
    monkeypatch.delenv("DE_AUDIT_HMAC_KEY")
    H.reset_for_tests()
    assert H.current_key() is None and not H.key_available()


def test_not_derived_from_bridge_shared_secret(env, monkeypatch):
    monkeypatch.delenv("DE_AUDIT_HMAC_KEY")
    monkeypatch.setenv("BRIDGE_SHARED_SECRET", "b" * 8 + "Q7x!pL2#vR9$wE5&tY1*uI3(oP6)aS4" + "zz")
    H.reset_for_tests()
    assert H.current_key() is None
    with pytest.raises(AgentError):
        _go(env, "results of INF000010")
    monkeypatch.setenv("DE_AUDIT_REF_HMAC_KEY", KEY1)                                    # the pre-release name is not honoured either
    H.reset_for_tests()
    assert H.current_key() is None


def test_rotation_new_rows_use_new_key_old_rows_verify_with_previous(env, monkeypatch):
    old_kid, old_digest = H.ref_digest("INF000010")                                      # written while KEY1 was current
    monkeypatch.setenv("DE_AUDIT_HMAC_KEY", KEY2)
    monkeypatch.setenv("DE_AUDIT_HMAC_KEY_PREVIOUS", " ," + KEY1 + ", ")
    H.reset_for_tests()
    new_kid, new_digest = H.ref_digest("INF000010")
    assert new_kid != old_kid and new_digest != old_digest and new_kid == H.current_key().key_id
    _, db = _go(env, "results of INF000010")
    assert db.rows[0].input_summary["key_id"] == "k" + new_kid and db.rows[0].input_summary["ref_hmac_sha256_16"] == new_digest
    assert H.verify_ref("INF000010", new_digest) and H.verify_ref("inf000010", old_digest)
    assert H.verify_ref("INF000010", old_digest, key_id=old_kid) and not H.verify_ref("INF000010", old_digest, key_id=new_kid)
    assert not H.verify_ref("INF000011", old_digest) and not H.verify_ref("INF000010", "0" * 16)
    monkeypatch.delenv("DE_AUDIT_HMAC_KEY_PREVIOUS")                                     # without PREVIOUS the old row can no longer be matched
    H.reset_for_tests()
    assert not H.verify_ref("INF000010", old_digest)


def test_weak_previous_key_is_ignored(env, monkeypatch):
    monkeypatch.setenv("DE_AUDIT_HMAC_KEY_PREVIOUS", "short," + KEY2)
    H.reset_for_tests()
    assert H.verify_ref("INF000010", H.ref_digest("INF000010")[1]) and len(H._load()[1]) == 1


def test_logs_and_errors_never_contain_key_material(env, monkeypatch, caplog):
    import logging
    caplog.set_level(logging.DEBUG)
    secret_weak = "weak-secret-value-xyz"
    for val in ("", secret_weak, "<generate: openssl rand -hex 32>"):
        monkeypatch.setenv("DE_AUDIT_HMAC_KEY", val)
        monkeypatch.setenv("DE_AUDIT_HMAC_KEY_PREVIOUS", secret_weak + ",PREVSECRET")
        H.reset_for_tests()
        with pytest.raises(AgentError) as ei:
            _go(env, "results of INF000010")
        with pytest.raises(H.AuditKeyUnavailable) as e2:
            H.ref_digest("INF000010")
        for t in (repr(ei.value), str(ei.value), str(e2.value), caplog.text):
            assert secret_weak not in t and "PREVSECRET" not in t
    assert "DE_AUDIT_HMAC_KEY" in caplog.text                                             # a warning naming the variable (not the value) was logged
    monkeypatch.setenv("DE_AUDIT_HMAC_KEY", KEY1)
    monkeypatch.setenv("DE_AUDIT_HMAC_KEY_PREVIOUS", KEY2)
    H.reset_for_tests()
    _, db = _go(env, "results of INF000010")
    H.ref_digest("INF000010"); H.verify_ref("INF000010", "0" * 16)
    assert KEY1 not in caplog.text and KEY2 not in caplog.text and KEY1 not in repr(db.rows[0].input_summary) and KEY1 not in repr(env.events)


def test_missing_key_warning_logged_once(env, monkeypatch, caplog):
    monkeypatch.delenv("DE_AUDIT_HMAC_KEY")
    H.reset_for_tests()
    for _ in range(3):
        with pytest.raises(AgentError):
            _go(env, "results of INF000010")
    assert sum("DE_AUDIT_HMAC_KEY" in r.getMessage() for r in caplog.records) == 1