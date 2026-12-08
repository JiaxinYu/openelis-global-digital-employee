"""P2 + H-4: task service, append-only hash-chained feedback_event, verify_chain (real PostgreSQL)."""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import threading
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.clinical import ast_rules as R
from app.collab import task_service as ts
from app.collab.feedback_chain import GENESIS_HASH, compute_row_hash
from app.core.errors import AgentError
from app.db.migrate import run_migrations
from fixtures.cdss_support import FakeProvider

REPO = Path(__file__).resolve().parents[3]
VERIFY = REPO / "tools" / "verify_chain.py"
P = FakeProvider()

RESULTS = ts.Actor("2001", ("Results",), "human", "tech_a")
VALIDATION = ts.Actor("2002", ("Validation",), "human", "tech_b")
ADMIN = ts.Actor("2003", ("Global Administrator",), "human", "admin_a")
RECEPTION = ts.Actor("2004", ("Reception",), "human", "recep")
REPORTS = ts.Actor("2005", ("Reports",), "human", "rep")
AI = ts.Actor("ai:digital-mt", ("Results",), "ai", "ai")  # even with a Results role snapshot, an AI cannot decide


def make_review(code_value: str = "16"):
    iso = R.IsolateInput(
        "SYN-I999999", "ecoli", "Escherichia coli",
        readings=[R.ReadingInput("ABX1", "MIC", raw_text=code_value, instrument_sir="S", reported_sir="S"),
                  R.ReadingInput("CRO", "MIC", raw_text="16", instrument_sir="R", reported_sir="R"),
                  R.ReadingInput("ETP", "MIC", raw_text="0.25", instrument_sir="S", reported_sir="S")],
        analyzer_flags=[], report_flags=[],
    )
    return R.review_isolate(P, iso)


@pytest.fixture(scope="module")
def migrated(pg_superuser_engine):
    url = pg_superuser_engine.url.render_as_string(hide_password=False)
    run_migrations(url)
    return url


@pytest.fixture()
def db(migrated, pg_app_engine):
    with Session(pg_app_engine) as s:
        yield s


def new_task(db, **kw):
    return ts.create_task_from_review(db, make_review(), **kw)


def to_in_review(db, actor=RESULTS):
    t = new_task(db)
    ts.assign_task(db, t["task_id"], ts.SYSTEM_ACTOR, actor.user_id)
    ts.open_task(db, t["task_id"], actor)
    return t


def code_of(excinfo):
    return excinfo.value.code


def audit_rows(engine, task_id):
    with engine.connect() as c:
        return c.execute(text("SELECT action_type, outcome, error_code, input_summary::text AS s, user_id "
                              "FROM agent_meta.audit_logs WHERE input_summary->>'task_id' = :t ORDER BY timestamp"),
                         {"t": task_id}).mappings().all()


def run_verify(url, *args):
    env = dict(os.environ, VERIFY_DATABASE_URL=url)
    p = subprocess.run([sys.executable, "-I", str(VERIFY), *args], capture_output=True, text=True, env=env)
    return p.returncode, p.stdout.strip()


# ---- migration -------------------------------------------------------------
def test_migration_002_runs_twice_without_error(migrated):
    run_migrations(migrated)
    run_migrations(migrated)


# ---- creation / suggestion ---------------------------------------------------
def test_create_task_stores_suggestion_with_lineage_and_no_identifiers(db, pg_superuser_engine):
    t = new_task(db)
    assert t["status"] == "ai_prechecked"
    with pg_superuser_engine.connect() as c:
        s = c.execute(text("SELECT rule_id, rule_version, breakpoint_version, content::text AS c, content_hash, "
                           "disclaimers::text AS d FROM agent_meta.ai_suggestion WHERE task_id = CAST(:t AS UUID)"),
                      {"t": t["task_id"]}).mappings().one()
    assert s["rule_version"] == R.RULE_VERSION and s["breakpoint_version"] == "TEST-FAKE-1"
    assert s["content_hash"] == t["suggestion_hash"] and R.PENDING_ZH in s["d"]
    assert "SYN-I999999" not in s["c"] and "Escherichia" not in s["c"]


# ---- state machine ------------------------------------------------------------
def test_illegal_transitions_are_rejected(db):
    t = new_task(db)
    with pytest.raises(AgentError) as e:
        ts.decide_task(db, t["task_id"], RESULTS, "accept")  # ai_prechecked -> accepted
    assert code_of(e) == "INVALID_STATE_TRANSITION"
    with pytest.raises(AgentError) as e:
        ts.open_task(db, t["task_id"], RESULTS)  # not assigned yet
    assert code_of(e) == "INVALID_STATE_TRANSITION"
    with pytest.raises(AgentError) as e:
        ts.sign_task(db, t["task_id"], VALIDATION)
    assert code_of(e) == "INVALID_STATE_TRANSITION"
    t2 = to_in_review(db)
    ts.decide_task(db, t2["task_id"], RESULTS, "accept")
    with pytest.raises(AgentError) as e:
        ts.decide_task(db, t2["task_id"], RESULTS, "reject", reason_code="REJECT_FALSE_POSITIVE")  # decided twice
    assert code_of(e) == "INVALID_STATE_TRANSITION"
    with pytest.raises(AgentError):
        ts.close_task(db, t2["task_id"], RESULTS)  # accepted -> closed is not allowed


@pytest.mark.parametrize("op", ["open", "decide", "sign"])
def test_ai_actor_cannot_decide_or_sign(db, op):
    t = to_in_review(db)
    with pytest.raises(AgentError) as e:
        if op == "open":
            ts.open_task(db, new_task(db)["task_id"], AI)
        elif op == "decide":
            ts.decide_task(db, t["task_id"], AI, "accept")
        else:
            ts.sign_task(db, t["task_id"], AI)
    assert code_of(e) == "AI_ACTOR_FORBIDDEN"
    assert ts.get_task(db, t["task_id"])["status"] == "in_review"


def test_modify_and_reject_require_reason_code(db):
    t = to_in_review(db)
    with pytest.raises(AgentError) as e:
        ts.decide_task(db, t["task_id"], RESULTS, "reject")
    assert code_of(e) == "REASON_CODE_REQUIRED"
    with pytest.raises(AgentError) as e:
        ts.decide_task(db, t["task_id"], RESULTS, "modify", modified_content={"status": "x"})
    assert code_of(e) == "REASON_CODE_REQUIRED"
    with pytest.raises(AgentError) as e:  # code must belong to the decision
        ts.decide_task(db, t["task_id"], RESULTS, "reject", reason_code="MODIFY_WORDING")
    assert code_of(e) == "VALIDATION_ERROR"
    assert ts.get_task(db, t["task_id"])["status"] == "in_review"


def test_role_matrix(db):
    t = new_task(db)
    for actor in (RECEPTION, REPORTS):
        with pytest.raises(AgentError) as e:
            ts.open_task(db, t["task_id"], actor)
        assert code_of(e) == "RBAC_FORBIDDEN"
    ts.assign_task(db, t["task_id"], ts.SYSTEM_ACTOR, RESULTS.user_id)
    ts.open_task(db, t["task_id"], RESULTS)
    with pytest.raises(AgentError) as e:
        ts.decide_task(db, t["task_id"], RECEPTION, "accept")
    assert code_of(e) == "RBAC_FORBIDDEN"
    ts.decide_task(db, t["task_id"], RESULTS, "accept")  # Results may accept...
    with pytest.raises(AgentError) as e:
        ts.sign_task(db, t["task_id"], RESULTS)  # ...but not sign
    assert code_of(e) == "RBAC_FORBIDDEN"
    ts.sign_task(db, t["task_id"], VALIDATION)
    # Global Administrator may decide too
    t2 = to_in_review(db, ADMIN)
    ts.decide_task(db, t2["task_id"], ADMIN, "accept")
    ts.sign_task(db, t2["task_id"], ADMIN)


def test_denied_attempts_are_audited(db, pg_superuser_engine):
    t = new_task(db)
    with pytest.raises(AgentError):
        ts.open_task(db, t["task_id"], RECEPTION)
    with pytest.raises(AgentError):
        ts.open_task(db, t["task_id"], AI)
    rows = audit_rows(pg_superuser_engine, t["task_id"])
    denied = [r for r in rows if r["outcome"] == "DENIED"]
    assert {r["error_code"] for r in denied} == {"RBAC_FORBIDDEN", "AI_ACTOR_FORBIDDEN"}


# ---- happy paths + chain ------------------------------------------------------
def test_accept_sign_close_flow_writes_chained_events_with_lineage(db):
    t = to_in_review(db)
    ts.decide_task(db, t["task_id"], RESULTS, "accept", reason_code="ACCEPT_CONFIRMED_BY_RECHECK",
                   free_text="rechecked on the instrument screen")
    ts.sign_task(db, t["task_id"], VALIDATION)
    assert ts.get_task(db, t["task_id"])["status"] == "signed"
    ev = ts.list_events(db, t["task_id"])
    assert [e["kind"] for e in ev] == ["viewed", "decision", "sign"]
    assert ev[1]["decision"] == "accept" and ev[1]["actor_user_id"] == "2001" and ev[1]["actor_type"] == "human"
    for a, b in zip(ev, ev[1:]):
        assert b["prev_hash"] == a["hash"]
    with db.get_bind().connect() as c:
        row = c.execute(text("SELECT * FROM agent_meta.feedback_event WHERE event_id = CAST(:e AS UUID)"),
                        {"e": str(ev[1]["event_id"])}).mappings().one()
    assert row["suggestion_hash"] == t["suggestion_hash"] and row["rule_id"] == t["rule_id"]
    assert row["rule_version"] == R.RULE_VERSION and row["breakpoint_version"] == "TEST-FAKE-1"
    assert row["actor_roles"] == ["Results"] and row["latency_ms_from_open"] is not None
    assert compute_row_hash(dict(row)) == row["hash"]
    ts.close_task(db, t["task_id"], ts.SYSTEM_ACTOR)
    assert ts.get_task(db, t["task_id"])["status"] == "closed"


def test_modify_records_diff_and_final_hash(db):
    t = to_in_review(db)
    with db.get_bind().connect() as c:
        content = c.execute(text("SELECT content FROM agent_meta.ai_suggestion WHERE task_id = CAST(:t AS UUID)"),
                            {"t": t["task_id"]}).scalar_one()
    new = json.loads(json.dumps(content))
    new["status"] = "reviewed by technologist"
    ts.decide_task(db, t["task_id"], RESULTS, "modify", reason_code="MODIFY_WORDING", modified_content=new)
    e = [x for x in ts.list_events(db, t["task_id"]) if x["kind"] == "decision"][0]
    assert e["diff"] == [{"path": "status", "before": content["status"], "after": "reviewed by technologist"}]
    assert ts.get_task(db, t["task_id"])["status"] == "modified"


def test_reject_then_close(db):
    t = to_in_review(db)
    ts.decide_task(db, t["task_id"], RESULTS, "reject", reason_code="REJECT_INTRINSIC_RESISTANCE")
    ts.close_task(db, t["task_id"], VALIDATION)
    assert ts.get_task(db, t["task_id"])["status"] == "closed"


# ---- append-only ---------------------------------------------------------------
@pytest.mark.parametrize("table", ["feedback_event", "ai_suggestion"])
@pytest.mark.parametrize("stmt", ["UPDATE agent_meta.{t} SET kind = kind", "DELETE FROM agent_meta.{t}", "TRUNCATE agent_meta.{t}"])
def test_triggers_block_update_delete_truncate_even_for_superuser(pg_superuser_engine, migrated, table, stmt):
    if table == "ai_suggestion" and stmt.startswith("UPDATE"):
        stmt = "UPDATE agent_meta.ai_suggestion SET kind = kind"
    with pg_superuser_engine.connect() as c:
        with pytest.raises(DBAPIError) as e:
            c.execute(text(stmt.format(t=table)))
        assert "append-only" in str(e.value)
        c.rollback()


def test_app_role_has_no_update_delete_truncate_privilege(pg_superuser_engine, migrated):
    with pg_superuser_engine.connect() as c:
        for tbl in ("agent_meta.feedback_event", "agent_meta.ai_suggestion"):
            for priv, expect in (("INSERT", True), ("SELECT", True), ("UPDATE", False), ("DELETE", False), ("TRUNCATE", False)):
                got = c.execute(text("SELECT has_table_privilege('oe_agent_app', :t, :p)"), {"t": tbl, "p": priv}).scalar()
                assert got is expect, (tbl, priv)


def test_app_role_update_is_refused_by_database(db):
    with pytest.raises(DBAPIError) as e:
        db.execute(text("UPDATE agent_meta.feedback_event SET kind = kind"))
    assert "permission denied" in str(e.value)
    db.rollback()


def test_chain_guard_rejects_forged_prev_hash(db):
    t = new_task(db)
    with pytest.raises(DBAPIError) as e:
        db.execute(text("""INSERT INTO agent_meta.feedback_event (event_id, task_id, subject_ref, kind, actor_type,
            actor_user_id, actor_roles, prev_hash, hash) VALUES (CAST(:e AS UUID), CAST(:t AS UUID), 'case:x',
            'comment', 'system', 'system:digital-mt', '[]'::jsonb, :p, :p)"""),
            {"e": str(uuid.uuid4()), "t": t["task_id"], "p": "f" * 64})
    assert "prev_hash" in str(e.value)
    db.rollback()


# ---- verify_chain ---------------------------------------------------------------
def test_verify_chain_ok(migrated, db):
    to_in_review(db)
    code, out = run_verify(migrated)
    assert (code, out) == (0, "OK")


def test_verify_chain_detects_tampering_and_restores(migrated, db, pg_superuser_engine):
    t = to_in_review(db)
    ts.decide_task(db, t["task_id"], RESULTS, "accept", reason_code="ACCEPT_MATCHES_OWN_FINDING")
    ev = ts.list_events(db, t["task_id"])
    victim = ev[1]
    assert run_verify(migrated) == (0, "OK")
    with pg_superuser_engine.begin() as c:
        orig = c.execute(text("SELECT reason_code FROM agent_meta.feedback_event WHERE seq = :s"), {"s": victim["seq"]}).scalar()
        c.execute(text("ALTER TABLE agent_meta.feedback_event DISABLE TRIGGER trg_feedback_no_update"))
    try:
        with pg_superuser_engine.begin() as c:
            c.execute(text("UPDATE agent_meta.feedback_event SET reason_code='ACCEPT_CONFIRMED_BY_RECHECK' WHERE seq = :s"),
                      {"s": victim["seq"]})
        code, out = run_verify(migrated)
        assert code == 1 and out == f"BROKEN at seq={victim['seq']}"
    finally:
        with pg_superuser_engine.begin() as c:
            c.execute(text("UPDATE agent_meta.feedback_event SET reason_code=:r WHERE seq = :s"),
                      {"r": orig, "s": victim["seq"]})
            c.execute(text("ALTER TABLE agent_meta.feedback_event ENABLE TRIGGER trg_feedback_no_update"))
    assert run_verify(migrated) == (0, "OK")


def test_independent_verifier_matches_writer_hash(db, pg_superuser_engine):
    spec = importlib.util.spec_from_file_location("verify_chain_mod", VERIFY)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    t = to_in_review(db)
    with pg_superuser_engine.connect() as c:
        rows = c.execute(text("SELECT * FROM agent_meta.feedback_event WHERE task_id = CAST(:t AS UUID)"),
                         {"t": t["task_id"]}).mappings().all()
    assert rows and all(mod.expected_hash(dict(r)) == compute_row_hash(dict(r)) == r["hash"] for r in rows)


def test_concurrent_writers_keep_chain_valid(migrated, pg_app_engine):
    tasks = []
    with Session(pg_app_engine) as s:
        for _ in range(6):
            t = new_task(s)
            ts.assign_task(s, t["task_id"], ts.SYSTEM_ACTOR, "2001")
            tasks.append(t["task_id"])
    errs = []

    def work(tid):
        try:
            with Session(pg_app_engine) as s:
                ts.open_task(s, tid, RESULTS)
                ts.decide_task(s, tid, RESULTS, "accept")
        except Exception as exc:  # pragma: no cover - reported below
            errs.append(repr(exc))

    th = [threading.Thread(target=work, args=(t,)) for t in tasks]
    [x.start() for x in th]
    [x.join() for x in th]
    assert errs == []
    assert run_verify(migrated) == (0, "OK")


# ---- audit_logs content ------------------------------------------------------------
def test_audit_rows_contain_ids_and_codes_only(db, pg_superuser_engine):
    t = to_in_review(db)
    ts.decide_task(db, t["task_id"], RESULTS, "reject", reason_code="REJECT_FALSE_POSITIVE")
    rows = audit_rows(pg_superuser_engine, t["task_id"])
    assert {r["action_type"] for r in rows} >= {"TASK_CREATE", "TASK_ASSIGN", "TASK_OPEN", "TASK_DECISION"}
    blob = " ".join(r["s"] for r in rows)
    for forbidden in ("Escherichia", "ecoli", "SYN-I999999", "SYN-", "coli"):
        assert forbidden not in blob
    assert "REJECT_FALSE_POSITIVE" in blob and "AST-" in blob or "MDRO" in blob


# ---- H-4: feedback holds no plaintext PHI ---------------------------------------------
@pytest.mark.parametrize("bad", ["patient phone 0912-345-678", "collected on 2026-03-05", "MRN: 7654321"])
def test_free_text_with_identifiers_is_rejected_not_written(db, pg_superuser_engine, bad):
    t = to_in_review(db)
    before = len(ts.list_events(db, t["task_id"]))
    with pytest.raises(AgentError) as e:
        ts.decide_task(db, t["task_id"], RESULTS, "accept", free_text=bad)
    assert code_of(e) == "PHI_DETECTED_IN_FEEDBACK"
    assert bad not in e.value.message and bad not in e.value.localized_message  # categories only
    assert len(ts.list_events(db, t["task_id"])) == before
    assert ts.get_task(db, t["task_id"])["status"] == "in_review"
    assert not any(bad in r["s"] for r in audit_rows(pg_superuser_engine, t["task_id"]))


def test_clean_free_text_is_accepted(db):
    t = to_in_review(db)
    ts.decide_task(db, t["task_id"], RESULTS, "accept", free_text="Agree with the review prompt.")
    assert ts.list_events(db, t["task_id"])[-1]["free_text"] == "Agree with the review prompt."


def test_diff_with_identifier_is_rejected(db):
    t = to_in_review(db)
    with pytest.raises(AgentError) as e:
        ts.decide_task(db, t["task_id"], RESULTS, "modify", reason_code="MODIFY_WORDING",
                       modified_content={"status": "see MRN: 123456"})
    assert code_of(e) == "PHI_DETECTED_IN_FEEDBACK"


def test_subject_ref_is_random_per_task_and_not_derived(db):
    a, b = new_task(db), new_task(db)
    assert a["subject_ref"] != b["subject_ref"] and a["subject_ref"].startswith("case:")


def test_subject_ref_does_not_contain_accession_or_mrn(db):
    accession, mrn = "SYN-ACC-20260305-0042", "SYN-M000042"
    t = new_task(db, known_identifiers=[accession, mrn])
    assert accession not in t["subject_ref"] and mrn not in t["subject_ref"]
    for bad in (accession, f"case:{mrn}"):
        with pytest.raises(AgentError):
            new_task(db, subject_ref=bad, known_identifiers=[accession, mrn])


def test_actor_user_id_is_staff_id_not_patient(db):
    t = to_in_review(db)
    ts.decide_task(db, t["task_id"], RESULTS, "accept")
    ev = [e for e in ts.list_events(db, t["task_id"]) if e["kind"] == "decision"][0]
    assert ev["actor_user_id"] == "2001" and ev["subject_ref"] == t["subject_ref"]
