"""kb-retention 1214: quoted local-guideline text in conversations is purged after LOCAL_KB_CONTENT_RETENTION_DAYS (default 7).

SYNTHETIC data only ("SYNTHETIC TEST GUIDELINE - FAKE VALUES"; no licensed document text).  Every quoted field carries a unique marker so a leak anywhere
in the purged row is detectable.  SQLite (the same dialect-neutral code runs on PostgreSQL JSONB)."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker

from app.api.orchestrator import KB_HISTORY_OMITTED, AgentOrchestrator, _history_text
from app.audit.service import query_audit_logs, record_audit_log
from app.core.auth import AgentUserContext
from app.core.config import Settings
from app.collab.feedback_chain import GENESIS_HASH, canonical_json
from app.db.models import AuditLog, Base, Conversation, Message, new_uuid
from app.guardrails.models import GuardEvent
from app.guardrails.store import GuardStore
from app.llm import local_kb as lk
from app.llm import snomed_lookup
from app.llm.base import LOCAL_KB_TOOL_NAME, SNOMED_TOOL_NAME, LLMResponse, LLMToolCall
from app.maintenance import kb_retention as kr
from app.privacy import disclosure_guard as dg

SERVICE = Path(__file__).resolve().parents[3] / "services" / "digital-employee"
SECRET = "unit-test-bridge-secret"
MODEL = "medgemma-2-26B-A4B-it-4bit"
MARK = "ZQXRET1214MARK"                                         # unique marker carried by every quoted field
QUOTED = ("MKOG1214", "MKDC1214", "MKAG1214", "MKDK1214", "MZS1214", "MZI1214", "MZR1214", "MMS1214", "MMI1214", "MMR1214", MARK)
NOW = datetime(2026, 12, 14, 12, 0, 0, tzinfo=timezone.utc)
CIT_ROW = "SYN M100 Synthetic 30th ed. (2020), Table 2B-1, p. 4"
CIT_PROSE = "SYN M100 Synthetic 27th ed. (2017), Table 2A, pp. 2–3"


# ====================================================================================================================== synthetic rows
def _items():
    row = {"doc_id": "SYN-M100", "edition": "Synthetic 30th ed.", "year": 2020, "status": "current", "kind": "table_row", "table_id": "2B-1",
           "organism_group": "Synthetic group MKOG1214", "drug_class": "Synthetic class MKDC1214", "agent": "Fakecillin MKAG1214", "page_start": 4,
           "page_end": 4, "section": "", "disk_content": "100 ug MKDK1214", "zone": {"S": ">=22 MZS1214", "I": "18-21 MZI1214", "R": "<=17 MZR1214"},
           "mic": {"S": "<=8 MMS1214", "I": "16 MMI1214", "R": ">=32 MMR1214"},
           "comments": [{"ref": 11, "text": f"SYNTHETIC TEST GUIDELINE - FAKE VALUES comment {MARK} eleven"}], "snippet": "", "citation_name": "SYN M100",
           "citation": CIT_ROW}
    prose = {"doc_id": "SYN-M100", "edition": "Synthetic 27th ed.", "year": 2017, "status": "superseded", "kind": "prose", "table_id": "2A",
             "organism_group": "", "drug_class": "", "agent": "", "page_start": 2, "page_end": 3, "section": "Synthetic section", "disk_content": "",
             "zone": {}, "mic": {}, "comments": [], "snippet": f"SYNTHETIC TEST GUIDELINE - FAKE VALUES prose passage {MARK} about a fake organism.",
             "citation_name": "SYN M100", "citation": CIT_PROSE}
    return [row, prose]


def _kb_outcome(query="Fakecillin synthetic organism"):
    items = _items()
    return lk.KbOutcome(status="ok", query=query, items=items, superseded=True,
                        editions_used=[{"doc_id": "SYN-M100", "edition": "Synthetic 30th ed.", "year": 2020, "status": "current", "citation_name": "SYN M100"},
                                       {"doc_id": "SYN-M100", "edition": "Synthetic 27th ed.", "year": 2017, "status": "superseded", "citation_name": "SYN M100"}])


def guideline_message(prefix="", zh=False):
    """(content, structured_payload, lead) exactly as the orchestrator stores a guideline turn."""
    out = _kb_outcome()
    lead, card = lk.render(out, zh)
    lead = (prefix + "\n\n" + lead) if prefix else lead
    g = {"status": "ok", "query": out.query, "query_status": "ok", "count": len(out.items), "items": out.public_items(), "superseded": out.superseded,
         "editions": [{k: e.get(k) for k in ("doc_id", "edition", "year", "status")} for e in out.editions_used], "trust": "untrusted_local_guideline",
         "lead_chars": len(lead)}
    sp = {"analytics": None, "pending_action": None, "form_fill_plan": None, "links": [], "refused_auto_submit": False, "guideline": g}
    return lead + "\n\n" + card, sp, lead


TERMINOLOGY = {"status": "ok", "query": "synthetic organism alpha", "query_status": "ok", "count": 1, "release": "SYN-20260901",
               "items": [{"sctid": "900000000000001", "fsn": "Synthetic organism alpha (organism)", "term_en": "Synthetic organism alpha", "term_zh": "合成菌甲",
                          "related": [{"sctid": "900000000000002", "term": "Synthetic parent"}]}], "trust": "untrusted_local_terminology"}


@pytest.fixture()
def eng(tmp_path):
    # a FILE database: the purger thread opens its own connection (an in-memory SQLite DB would be a different, empty DB per thread)
    e = create_engine(f"sqlite:///{tmp_path}/ret_v1.db", connect_args={"check_same_thread": False},
                      execution_options={"schema_translate_map": {"agent_meta": None}})
    Base.metadata.create_all(e)
    yield e
    e.dispose()


@pytest.fixture()
def Sess(eng):
    return sessionmaker(bind=eng, autoflush=False, expire_on_commit=False)


@pytest.fixture()
def db(Sess):
    s = Sess()
    yield s
    s.close()


def conv(db, user="u-ret-1"):
    c = Conversation(id=new_uuid(), user_id=user, locale="en", title="synthetic", created_at=NOW - timedelta(days=60), updated_at=NOW)
    db.add(c)
    db.flush()
    return c.id


def add(db, conv_id, role, content, sp, age):
    m = Message(id=new_uuid(), conversation_id=conv_id, role=role, content=content, structured_payload=sp, created_at=NOW - age)
    db.add(m)
    db.commit()
    return m.id


def S(**over):
    base = dict(local_kb_content_retention_days=7, local_kb_purge_interval_minutes=60, local_kb_purge_enabled=True, local_kb_enabled=False,
                enable_scheduler=False)
    base.update(over)
    return SimpleNamespace(**base)


def snap(db, table="messages"):
    """Every column of every row, serialised (byte comparison)."""
    db.expire_all()
    rows = db.connection().exec_driver_sql(f"SELECT * FROM {table} ORDER BY id").mappings().all()
    return [json.dumps(dict(r), sort_keys=True, default=str, ensure_ascii=False) for r in rows]


def row(db, mid):
    db.expire_all()
    return db.get(Message, mid)


# ====================================================================================================================== (a) boundary
def test_boundary_strictly_older_than_n_days_is_purged(db):
    c = conv(db)
    content, sp, _ = guideline_message()
    ids = {name: add(db, c, "assistant", content, sp, age) for name, age in (
        ("older_1s", timedelta(days=7, seconds=1)), ("exactly", timedelta(days=7)), ("younger", timedelta(days=6, hours=23, minutes=59)),
        ("old", timedelta(days=30)), ("older_1us", timedelta(days=7, microseconds=1)))}
    res = kr.purge_expired(db, S(), now=NOW)
    assert (res.scanned, res.purged, res.already_purged, res.skipped) == (3, 3, 0, 0) and res.cutoff == NOW - timedelta(days=7)
    for name in ("older_1s", "old", "older_1us"):
        assert MARK not in row(db, ids[name]).content and row(db, ids[name]).structured_payload["guideline"]["purged"] is True, name
    for name in ("exactly", "younger"):
        assert row(db, ids[name]).content == content and row(db, ids[name]).structured_payload == sp, name


def test_retention_days_from_settings_and_override(db):
    c = conv(db)
    content, sp, _ = guideline_message()
    mid = add(db, c, "assistant", content, sp, timedelta(days=10))
    assert kr.purge_expired(db, S(local_kb_content_retention_days=14), now=NOW).purged == 0
    assert kr.purge_expired(db, S(local_kb_content_retention_days=14), now=NOW, days=9).purged == 1
    assert row(db, mid).structured_payload["guideline"]["retention_days"] == 9
    with pytest.raises(ValueError):
        kr.purge_expired(db, S(), now=NOW, days=0)
    with pytest.raises(ValueError):
        kr.purge_expired(db, S(local_kb_content_retention_days=-1), now=NOW)
    with pytest.raises(ValueError):
        kr.purge_expired(db, S(), now=NOW, batch=0)


def test_naive_now_and_naive_stored_datetimes_are_utc(db):
    c = conv(db)
    content, sp, _ = guideline_message()
    mid = add(db, c, "assistant", content, sp, timedelta(days=8))
    assert row(db, mid).created_at.tzinfo is None                      # SQLite gives naive datetimes back
    assert kr.purge_expired(db, S(), now=NOW.replace(tzinfo=None)).purged == 1


# ====================================================================================================================== (b) placeholder + metadata
@pytest.mark.parametrize("zh", [False, True])
def test_placeholder_citations_and_metadata_no_quoted_text_anywhere(db, zh):
    c = conv(db)
    content, sp, lead = guideline_message(zh=zh)
    assert all(q in content + json.dumps(sp, ensure_ascii=False) for q in QUOTED)          # sanity: the fixture really carries every marker
    mid = add(db, c, "assistant", content, sp, timedelta(days=8))
    res = kr.purge_expired(db, S(), now=NOW)
    assert res.purged == 1 and res.by_kind == {"prose": 1, "table_row": 1}
    m = row(db, mid)
    assert m.content.startswith(lead + "\n\n")
    assert kr.PLACEHOLDER_ZH.format(days=7) in m.content and kr.PLACEHOLDER_EN.format(days=7) in m.content
    assert f"- {CIT_ROW}" in m.content and f"- {CIT_PROSE}" in m.content and kr.SOURCES_LABEL in m.content
    g = m.structured_payload["guideline"]
    assert g["purged"] is True and g["retention_days"] == 7 and g["purged_at"] == NOW.isoformat() and g["lead_chars"] == len(lead)
    assert g["status"] == "ok" and g["count"] == 2 and g["superseded"] is True and g["trust"] == "untrusted_local_guideline" and g["query"] == sp["guideline"]["query"]
    assert g["editions"] == sp["guideline"]["editions"]
    assert [set(it) for it in g["items"]] == [set(kr.KEPT_ITEM_KEYS)] * 2
    assert [it["citation"] for it in g["items"]] == [CIT_ROW, CIT_PROSE] and g["items"][0]["table_id"] == "2B-1" and g["items"][1]["page_end"] == 3
    dump = "\n".join(snap(db))
    for q in QUOTED + ("SYNTHETIC TEST GUIDELINE - FAKE VALUES", ">=22", "18-21", "Synthetic section"):
        assert q not in dump, q
    # the other payload keys are kept as they were
    assert {k: v for k, v in m.structured_payload.items() if k != "guideline"} == {k: v for k, v in sp.items() if k != "guideline"}


def test_quoted_passage_copied_into_another_payload_key_is_scrubbed(db):
    c = conv(db)
    content, sp, _ = guideline_message()
    passage = sp["guideline"]["items"][1]["snippet"]
    sp["links"] = [{"title": "copy: " + passage, "url": "https://example.invalid/x"}]
    sp["form_fill_plan"] = {"items": [{"proposedValue": sp["guideline"]["items"][0]["comments"][0]["text"]}]}
    mid = add(db, c, "assistant", content, sp, timedelta(days=8))
    kr.purge_expired(db, S(), now=NOW)
    p = row(db, mid).structured_payload
    assert MARK not in json.dumps(p) and p["links"][0]["title"] == "copy: " + kr.REMOVED and p["links"][0]["url"] == "https://example.invalid/x"


def test_lit_and_snomed_cards_before_the_guideline_card_are_kept(db):
    c = conv(db)
    content, sp, lead = guideline_message(prefix="Terminology lead.\n\nSCTID 900000000000001 合成菌甲 (synthetic card)")
    sp["terminology"] = TERMINOLOGY
    mid = add(db, c, "assistant", content, sp, timedelta(days=8))
    kr.purge_expired(db, S(), now=NOW)
    m = row(db, mid)
    assert m.content.startswith(lead) and "合成菌甲 (synthetic card)" in m.content and m.structured_payload["terminology"] == TERMINOLOGY
    assert snomed_lookup.history_codes([m]) == ["900000000000001", "900000000000002"]


# ====================================================================================================================== (c) idempotent + dry run
def test_second_run_changes_nothing_and_dry_run_reports_without_writing(db):
    c = conv(db)
    content, sp, _ = guideline_message()
    for age in (8, 9, 10, 2):
        add(db, c, "assistant", content, sp, timedelta(days=age))
    before = snap(db)
    dry = kr.purge_expired(db, S(), now=NOW, dry_run=True, batch=2)
    assert snap(db) == before and (dry.dry_run, dry.scanned, dry.purged, dry.already_purged, dry.skipped) == (True, 3, 3, 0, 0)
    assert dry.batches == 2 and dry.audit_written is False and not db.execute(select(AuditLog)).scalars().all()
    real = kr.purge_expired(db, S(), now=NOW, batch=2)
    assert (real.scanned, real.purged) == (dry.scanned, dry.purged) and real.by_kind == dry.by_kind
    after = snap(db)
    again = kr.purge_expired(db, S(), now=NOW + timedelta(hours=1))
    assert (again.purged, again.already_purged, again.audit_written) == (0, 3, False) and snap(db) == after
    assert kr.plan_purge(row(db, db.execute(select(Message.id).limit(1)).scalar()).content, json.loads(json.dumps(sp)) | {"guideline": {"purged": True}}, 7, NOW) is None
    assert len(db.execute(select(AuditLog)).scalars().all()) == 1                   # only the first real run appended a row


def test_batches_keyset_pagination_with_identical_timestamps(db):
    c = conv(db)
    content, sp, _ = guideline_message()
    ts = NOW - timedelta(days=9)
    for _ in range(7):
        db.add(Message(id=new_uuid(), conversation_id=c, role="assistant", content=content, structured_payload=sp, created_at=ts))
    db.commit()
    res = kr.purge_expired(db, S(), now=NOW, batch=3)
    assert res.purged == 7 and res.batches == 3
    assert all(m.structured_payload["guideline"]["purged"] for m in db.execute(select(Message)).scalars())


def test_failed_batch_rolls_back_alone(db, monkeypatch):
    c = conv(db)
    content, sp, _ = guideline_message()
    for age in (8, 9, 10, 11):
        add(db, c, "assistant", content, sp, timedelta(days=age))
    real, calls = kr.plan_purge, []

    def flaky(*a, **kw):
        calls.append(1)
        if len(calls) == 3:
            raise RuntimeError("synthetic failure")
        return real(*a, **kw)
    monkeypatch.setattr(kr, "plan_purge", flaky)
    with pytest.raises(RuntimeError):
        kr.purge_expired(db, S(), now=NOW, batch=2)
    purged = [m for m in db.execute(select(Message)).scalars() if m.structured_payload["guideline"].get("purged")]
    assert len(purged) == 2                                            # batch 1 committed, batch 2 rolled back completely
    monkeypatch.setattr(kr, "plan_purge", real)
    assert kr.purge_expired(db, S(), now=NOW).purged == 2


# ====================================================================================================================== (i) what is never touched
def test_only_expired_guideline_rows_change(db):
    c1, c2 = conv(db, "u-ret-1"), conv(db, "u-ret-2")
    content, sp, _ = guideline_message()
    target = add(db, c1, "assistant", content, sp, timedelta(days=8))
    other_user_old = add(db, c2, "assistant", content, sp, timedelta(days=20))
    other_user_young = add(db, c2, "assistant", content, sp, timedelta(days=1))
    keep = [
        add(db, c1, "user", f"What does the guideline say? {MARK}", None, timedelta(days=8)),                     # user text is the user's, not the document's
        add(db, c1, "assistant", "plain answer", {"analytics": None, "links": []}, timedelta(days=30)),
        add(db, c1, "assistant", "Terminology card", {"terminology": TERMINOLOGY}, timedelta(days=30)),             # SNOMED is not purged
        add(db, c1, "assistant", "Literature card", {"literature": {"status": "ok", "items": [{"pmid": "1"}]}}, timedelta(days=30)),
        add(db, c1, "assistant", "blocked", {"guideline": {"blocked": True}}, timedelta(days=30)),                   # no quoted text: skipped
        add(db, c1, "assistant", "Nothing found", {"guideline": {"status": "empty", "query": "x", "count": 0, "items": []}}, timedelta(days=30)),
        add(db, c1, "assistant", "refused", {"guard": "refuse_disclosure"}, timedelta(days=30)),
        add(db, c1, "assistant", "", None, timedelta(days=30)),
        other_user_young,
    ]
    before = {mid: (row(db, mid).content, json.dumps(row(db, mid).structured_payload, sort_keys=True)) for mid in keep}
    res = kr.purge_expired(db, S(), now=NOW)
    assert (res.purged, res.skipped) == (2, 2)
    assert {mid: (row(db, mid).content, json.dumps(row(db, mid).structured_payload, sort_keys=True)) for mid in keep} == before
    assert row(db, target).structured_payload["guideline"]["purged"] and row(db, other_user_old).structured_payload["guideline"]["purged"]
    assert db.get(Conversation, c1).title == "synthetic"


def test_snomed_retention_is_a_setting_since_v2_and_purge_expired_stays_guideline_only(db):
    """v1 asserted that the SNOMED setting did NOT exist (recommendation: not purged).  retention v2 1214 (owner decision 2026-12-14) reversed that:
    SNOMED CT text is purged after SNOMED_CONTENT_RETENTION_DAYS (default 30) by the separate SNOMED purge (test_snomed_retention_1214.py).
    purge_expired (the v1 entry point) still never touches a terminology result."""
    f = Settings.model_fields["snomed_content_retention_days"]
    assert f.default == 30 and f.alias == "SNOMED_CONTENT_RETENTION_DAYS"
    c = conv(db)
    mid = add(db, c, "assistant", "Terminology card", {"terminology": TERMINOLOGY}, timedelta(days=400))
    assert kr.purge_expired(db, S(), now=NOW).scanned == 0
    assert row(db, mid).structured_payload == {"terminology": TERMINOLOGY}


# ====================================================================================================================== (d) audit tables untouched
def _audit_chain(rows):
    """Reference SHA-256 chain over the serialised rows (same construction as the oe_audit DB chain: hash = sha256(prev || canonical(row)))."""
    prev, out = GENESIS_HASH, []
    for r in rows:
        prev = hashlib.sha256((prev + r).encode("utf-8")).hexdigest()
        out.append(prev)
    return out


def _seed_audit(db, n=4):
    for i in range(n):
        record_audit_log(db, user_id="7", login_name="syn_user", user_roles=["Results"], action_type="LOCAL_KB_SEARCH", tier=0, tool_name=LOCAL_KB_TOOL_NAME,
                         input_summary={"conversation_id": "c", "query": "Fakecillin", "result_count": i}, outcome="SUCCESS", commit=True)


def test_audit_rows_identical_only_one_appended_and_no_update_or_delete(db, eng):
    c = conv(db)
    content, sp, _ = guideline_message()
    for age in (8, 9):
        add(db, c, "assistant", content, sp, timedelta(days=age))
    _seed_audit(db)
    gs = GuardStore(SimpleNamespace(demo_logins=[]), clock=lambda: NOW)
    for k in ("strike", "lifted"):
        gs._event(db, k, "syn_user", "admin", {"n": 1})
    db.commit()
    before, guard_before = snap(db, "audit_logs"), snap(db, "guard_event")
    head_before = gs.verify_chain(db)

    def order():                                                      # insertion order (what an append-only chain covers)
        return [json.dumps(dict(r), sort_keys=True, default=str) for r in db.connection().exec_driver_sql(
            "SELECT * FROM audit_logs ORDER BY rowid").mappings().all()]
    ordered_before = order()
    chain_before = _audit_chain(ordered_before)
    stmts = []
    event.listen(eng, "before_cursor_execute", lambda conn, cur, stmt, params, ctx, many: stmts.append(stmt))
    res = kr.purge_expired(db, S(), now=NOW)
    assert res.purged == 2 and res.audit_written
    after = snap(db, "audit_logs")
    assert len(after) == len(before) + 1 and set(before) <= set(after)
    new = [json.loads(r) for r in after if r not in before][0]
    assert new["action_type"] == kr.ACTION_TYPE and new["user_id"] == "system" and new["tier"] == 0 and new["outcome"] == "SUCCESS"
    summ = json.loads(new["input_summary"])
    assert summ == {"retention_days": 7, "cutoff_epoch": int((NOW - timedelta(days=7)).timestamp()), "scanned": 2, "purged": 2, "already_purged": 0,
                    "skipped": 0, "by_kind": {"prose": 2, "table_row": 2}, "batches": 1}
    assert not any(re.match(r"\s*(UPDATE|DELETE)\b[^;]*\b(audit_logs|guard_event)\b", s, re.I | re.S) for s in stmts)
    assert sum(1 for s in stmts if re.match(r"\s*INSERT\s+INTO\s+(?:\w+\.)?audit_logs\b", s, re.I)) == 1
    assert any(re.match(r"\s*UPDATE\s+(?:\w+\.)?messages\b", s, re.I) for s in stmts)
    # chains: the hash-chained guard_event log and a reference chain over audit_logs (insertion order) verify before and after
    assert snap(db, "guard_event") == guard_before and gs.verify_chain(db) == head_before and head_before["ok"]
    ordered_after = order()
    chain_after = _audit_chain(ordered_after)
    assert ordered_after[:len(ordered_before)] == ordered_before and chain_after[:len(chain_before)] == chain_before
    assert len(chain_after) == len(chain_before) + 1 and chain_before[-1] != GENESIS_HASH
    src = (SERVICE / "app" / "maintenance" / "kb_retention.py").read_text(encoding="utf-8")
    assert "AuditLog" not in src and "GuardEvent" not in src and not re.search(r"\b(delete|update)\s*\(", src, re.I)


def test_purge_audit_row_passes_every_audit_view(db):
    c = conv(db)
    content, sp, _ = guideline_message()
    add(db, c, "assistant", content, sp, timedelta(days=8))
    kr.purge_expired(db, S(), now=NOW)
    admin = AgentUserContext(user_id="1", login_name="syn_admin", roles=["Global Administrator"], lab_units=[])
    rows = query_audit_logs(db, admin, action_type=kr.ACTION_TYPE, settings=SimpleNamespace(llm_model="", local_llm_model=MODEL, guard_llm_judge_model="",
                                                                                            llm_base_url="", local_llm_base_url="", bridge_shared_secret=SECRET))
    assert len(rows) == 1 and rows[0]["input_summary"]["purged"] == 1 and rows[0]["tool_name"] == kr.TOOL_NAME
    user = AgentUserContext(user_id="7", login_name="syn_user", roles=["Results"], lab_units=["U1"])
    assert query_audit_logs(db, user, action_type=kr.ACTION_TYPE) == []          # a system row: not in any user's SELF view
    assert MARK not in json.dumps(rows) and MODEL not in json.dumps(rows)


def test_kb_audit_summary_never_carries_remote_free_text():
    out = lk.KbOutcome(status="empty", query="Fakecillin", reason=f"no match in {MARK} passage text", mode="remote",
                       retrieval={"lexical": 3, "vector": "unavailable:timeout", "rerank": f"{MARK} quoted words here", "other": MARK})
    s = out.audit_summary()
    assert MARK not in json.dumps(s) and s["reason"].startswith("other:") and len(s["reason"]) == len("other:") + 12
    assert s["retrieval"] == {"lexical": 3, "vector": "unavailable:timeout", "rerank": s["retrieval"]["rerank"]} and s["retrieval"]["rerank"].startswith("other:")
    ok = lk.KbOutcome(status="empty", reason="no_match", retrieval={"lexical": 0, "structured": 0, "vector": "no_vectors"}).audit_summary()
    assert ok["reason"] == "no_match" and ok["retrieval"] == {"lexical": 0, "structured": 0, "vector": "no_vectors"}


# ====================================================================================================================== (e) settings
@pytest.mark.parametrize("bad", [0, -1, "0", "-3", "abc", "", 3651, "7.5", 7.5, True])
def test_retention_days_validation(bad):
    with pytest.raises(ValidationError):
        Settings(BRIDGE_SHARED_SECRET=SECRET, LOCAL_KB_CONTENT_RETENTION_DAYS=bad)


def test_retention_defaults_and_env_override(monkeypatch):
    d = Settings.model_fields
    assert d["local_kb_content_retention_days"].default == 7 and d["local_kb_purge_interval_minutes"].default == 60
    assert d["local_kb_purge_enabled"].default is True
    assert {d[k].alias for k in ("local_kb_content_retention_days", "local_kb_purge_interval_minutes", "local_kb_purge_enabled")} == {
        "LOCAL_KB_CONTENT_RETENTION_DAYS", "LOCAL_KB_PURGE_INTERVAL_MINUTES", "LOCAL_KB_PURGE_ENABLED"}
    monkeypatch.setenv("LOCAL_KB_CONTENT_RETENTION_DAYS", "14")
    monkeypatch.setenv("LOCAL_KB_PURGE_INTERVAL_MINUTES", "5")
    monkeypatch.setenv("LOCAL_KB_PURGE_ENABLED", "false")
    s = Settings(BRIDGE_SHARED_SECRET=SECRET)
    assert (s.local_kb_content_retention_days, s.local_kb_purge_interval_minutes, s.local_kb_purge_enabled) == (14, 5, False)
    assert Settings(BRIDGE_SHARED_SECRET=SECRET, LOCAL_KB_CONTENT_RETENTION_DAYS=" 3650 ").local_kb_content_retention_days == 3650
    for bad in (4, 0, "x"):
        with pytest.raises(ValidationError):
            Settings(BRIDGE_SHARED_SECRET=SECRET, LOCAL_KB_PURGE_INTERVAL_MINUTES=bad)


def test_audit_retention_floor_still_enforced():
    from app.core.config import AUDIT_RETENTION_MIN_YEARS, audit_retention_check
    assert AUDIT_RETENTION_MIN_YEARS == 6
    for bad in (5, 0, -1):
        with pytest.raises(ValidationError):
            Settings(BRIDGE_SHARED_SECRET=SECRET, AUDIT_RETENTION_YEARS=bad)
    assert audit_retention_check(Settings(BRIDGE_SHARED_SECRET=SECRET))["ok"] is True


# ====================================================================================================================== (f) the conversation keeps working
S_ORCH = dict(bridge_shared_secret=SECRET, llm_model="mock-v1", guard_llm_judge_model="", llm_base_url="", llm_provider="local_openai", local_llm_model=MODEL,
              local_llm_base_url="http://100.80.13.64:11712/v1", deployment_privacy_mode="dev_hybrid", guard_enabled=False, default_timezone="UTC",
              min_schedule_interval_minutes=5, de_output_guard="enforce", de_disclosure_input="on", de_disclosure_guard="enforce", lit_search_enabled=False,
              snomed_lookup_enabled=False, snomed_db_path="", local_kb_enabled=True, local_kb_mode="local", local_kb_db_path="unused", local_kb_top_k=4,
              local_kb_timeout_seconds=20.0, local_kb_superseded="", local_kb_embed_url="", local_kb_embed_model="", local_kb_rerank_model="", local_kb_url="",
              local_kb_key_file="", local_llm_api_key_file="", local_kb_content_retention_days=7)


def raw_results():
    """What a KB service answers (synthetic, marker in every quoted field)."""
    return {"status": "ok", "superseded": False, "retrieval": {"lexical": 2, "structured": 1},
            "editions_used": [{"doc_id": "SYN-M100", "edition": "Synthetic 30th ed.", "year": 2020, "status": "current", "citation_name": "SYN M100"}],
            "results": [
                {"doc_id": "SYN-M100", "edition": "Synthetic 30th ed.", "year": 2020, "status": "current", "kind": "table_row", "table_id": "2B-1",
                 "organism_group": "Synthetic group MKOG1214", "drug_class": "Synthetic class MKDC1214", "agent": "Fakecillin MKAG1214", "page_start": 4,
                 "page_end": 4, "disk_content": "100 MKDK1214", "zone": {"S": ">=22 MZS1214", "I": "18-21 MZI1214", "R": "<=17 MZR1214"},
                 "mic": {"S": "<=8 MMS1214", "I": "16 MMI1214", "R": ">=32 MMR1214"}, "citation_name": "SYN M100",
                 "comments": [{"ref": 11, "text": f"Synthetic comment {MARK} eleven, fake value for tests."}]},
                {"doc_id": "SYN-M100", "edition": "Synthetic 30th ed.", "year": 2020, "status": "current", "kind": "prose", "table_id": "2A",
                 "page_start": 2, "page_end": 3, "section": "Synthetic section", "citation_name": "SYN M100",
                 "text": f"SYNTHETIC TEST GUIDELINE - FAKE VALUES prose passage {MARK} about a fake organism."}]}


class StubLLM:
    provider_name = "local_openai"

    def __init__(self, content="", calls=None):
        self.content, self.tool_calls, self.seen = content, list(calls or []), []

    async def generate(self, **kw):
        self.seen.append(kw.get("messages"))
        return LLMResponse(content=self.content, tool_calls=list(self.tool_calls), provider="local_openai", model=MODEL)


def _orch(llm, **over):
    o = AgentOrchestrator.__new__(AgentOrchestrator)
    o.settings = SimpleNamespace(**{**S_ORCH, **over})
    o.llm_provider, o.analytics, o.hitl = llm, SimpleNamespace(), None
    return o


def chat(o, db, text, conv=None):
    u = AgentUserContext(user_id="7", login_name="syn_user", roles=["Results"], lab_units=["Hematology"])
    return asyncio.run(o.handle_chat(db, user_ctx=u, message_text=text, locale="en", conversation_id=conv))


@pytest.fixture()
def fake_kb(monkeypatch):
    monkeypatch.setattr(lk, "_local", lambda settings, body: raw_results())
    from app.privacy import disclosure_guard
    disclosure_guard._FP_CACHE.clear()
    yield


def _backdate(db, conv_id, days):
    for m in db.execute(select(Message).where(Message.conversation_id == conv_id)).scalars():
        m.created_at = m.created_at - timedelta(days=days)
    db.commit()


def test_conversation_continues_after_purge(db, fake_kb):
    o = _orch(StubLLM("", [LLMToolCall(name=LOCAL_KB_TOOL_NAME, arguments={"query": "Fakecillin synthetic organism"})]))
    first = chat(o, db, "What does the local guideline say about Fakecillin for the synthetic organism?")
    assert first.get("guard") is None and MARK in first["content"], first["content"]
    cit = first["guideline"]["items"][0]["citation"]
    _backdate(db, first["conversation_id"], 8)
    res = kr.purge_expired(db, S(), now=datetime.now(timezone.utc))
    assert res.purged == 1
    stored = db.get(Message, first["message_id"])
    db.refresh(stored)
    lead = stored.content[:stored.structured_payload["guideline"]["lead_chars"]]
    assert lead.startswith("Results from the locally stored reference documents") and MARK not in stored.content
    assert _history_text(stored) == lead.rstrip() + "\n" + KB_HISTORY_OMITTED
    cits, items = lk.history_citations([stored])
    assert cit in cits and {(i["table_id"], i["page_start"], i["page_end"]) for i in items} == {("2B-1", 4, 4), ("2A", 2, 3)}
    # next turn: the model gets the lead + the omitted marker only; a citation of the purged card is still verified, an invented one is removed
    o.llm_provider = StubLLM(f"As shown before ({cit}); see also Table 2B-1, p. 77.")
    second = chat(o, db, "Summarise that", conv=first["conversation_id"])
    sent = json.dumps(o.llm_provider.seen[0], ensure_ascii=False)
    assert KB_HISTORY_OMITTED in sent and MARK not in sent and kr.PLACEHOLDER_EN.format(days=7) not in sent and "Results from the locally stored" in sent
    assert cit in second["content"] and "p. 77" not in second["content"] and "[unverified guideline citation removed]" in second["content"]
    assert second.get("guard") is None
    # the conversation read / export path renders the purged message (placeholder, metadata-only card, no runtime fields)
    listed = o.list_conversations(db, AgentUserContext(user_id="7", login_name="syn_user", roles=["Results"], lab_units=["Hematology"]),
                                  conversation_id=first["conversation_id"])
    msgs = listed["conversations"][0]["messages"]
    purged = [m for m in msgs if m["id"] == first["message_id"]][0]
    assert kr.PLACEHOLDER_EN.format(days=7) in purged["content"] and purged["structured_payload"]["guideline"]["purged"] is True
    assert all("snippet" not in it for it in purged["structured_payload"]["guideline"]["items"])
    assert MARK not in json.dumps(msgs, ensure_ascii=False) and LOCAL_KB_TOOL_NAME not in json.dumps(listed)


def test_full_turn_writes_no_quoted_text_to_any_audit_or_guard_table(db, fake_kb):
    o = _orch(StubLLM("", [LLMToolCall(name=LOCAL_KB_TOOL_NAME, arguments={"query": "Fakecillin synthetic organism"})]), guard_enabled=False)
    r = chat(o, db, "What does the local guideline say about Fakecillin for the synthetic organism?")
    assert MARK in r["content"]
    for table in ("audit_logs", "guard_event", "pending_actions", "notifications", "schedule_runs"):
        dump = "\n".join(snap(db, table))
        for q in QUOTED + ("Synthetic comment", "SYNTHETIC TEST GUIDELINE", "prose passage"):
            assert q not in dump, (table, q)
    kb_rows = db.execute(select(AuditLog).where(AuditLog.action_type == "LOCAL_KB_SEARCH")).scalars().all()
    assert len(kb_rows) == 1 and kb_rows[0].input_summary["result_count"] == 2


# ====================================================================================================================== (j) guardrail surfaces
def test_purged_content_passes_both_output_guards_and_names_no_tool():
    from app.privacy import output_guard as og
    st = SimpleNamespace(**S_ORCH)
    dg._FP_CACHE.clear()
    content, sp, lead = guideline_message()
    new_content, new_sp, _ = kr.plan_purge(content, sp, 7, NOW)
    for zh in (False, True):
        c2, _sp2, _ = kr.plan_purge(guideline_message(zh=zh)[0], guideline_message(zh=zh)[1], 7, NOW)
        v = dg.check_output({"content": c2}, st)                          # the strictest surface (free text: lexicon rules too)
        assert not v.findings, v.summary()
    assert not dg.check_output({"content": lead, "guideline": new_content[len(lead):]}, st).findings
    reg = og.Registry(scope_all=False)
    reg.allowed_text = [lead]
    assert not og.check({"content": new_content}, reg, "enforce").findings
    for txt in (kr.PLACEHOLDER_ZH, kr.PLACEHOLDER_EN, kr.SOURCES_LABEL, KB_HISTORY_OMITTED):
        assert LOCAL_KB_TOOL_NAME not in txt and SNOMED_TOOL_NAME not in txt and "search" not in txt.lower()
        assert not dg.check_output({"content": txt.format(days=7)}, st).findings
    assert MARK not in json.dumps(new_sp) + new_content


# ====================================================================================================================== (g) scheduling
def test_purge_runs_with_local_kb_disabled_and_scheduler_disabled(db):
    c = conv(db)
    content, sp, _ = guideline_message()
    add(db, c, "assistant", content, sp, timedelta(days=8))
    assert kr.purge_expired(db, S(local_kb_enabled=False, enable_scheduler=False), now=NOW).purged == 1


def _wait(cond, timeout=5.0):
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        if cond():
            return True
        time.sleep(0.01)
    return cond()


def test_purger_thread_start_stop_with_tiny_interval_and_injected_clock(db, Sess):
    c = conv(db)
    content, sp, _ = guideline_message()
    mid = add(db, c, "assistant", content, sp, timedelta(days=8))
    p = kr.RetentionPurger(S(local_kb_enabled=False, enable_scheduler=False), Sess, None, initial_delay_s=0.0, interval_s=0.02, clock=lambda: NOW)
    assert p.start() is True and p.running and p.start() is True
    try:
        assert _wait(lambda: p.runs >= 3), p.runs
    finally:
        p.stop()
    assert not p.running and p.errors == 0 and p.last_result.purged == 0 and p.last_result.already_purged == 1
    assert row(db, mid).structured_payload["guideline"]["purged"] is True
    assert len(db.execute(select(AuditLog).where(AuditLog.action_type == kr.ACTION_TYPE)).scalars().all()) == 1
    off = kr.RetentionPurger(S(local_kb_purge_enabled=False), Sess, None, initial_delay_s=0.0, interval_s=0.02)
    assert off.start() is False and not off.running
    slow = kr.RetentionPurger(S(), Sess, None, initial_delay_s=30.0)
    assert slow.interval_s == 3600.0 and slow.start()
    t0 = time.monotonic()
    slow.stop()
    assert time.monotonic() - t0 < 2.0 and slow.runs == 0             # stop does not wait for the start-up delay


def test_purger_errors_are_logged_without_content_and_the_thread_survives(Sess, caplog):
    calls = []

    def broken():
        calls.append(1)
        raise RuntimeError(f"connection failed while reading {MARK}")
    p = kr.RetentionPurger(S(), broken, None, initial_delay_s=0.0, interval_s=0.01, clock=lambda: NOW)
    with caplog.at_level(logging.DEBUG, logger="app.maintenance.kb_retention"):
        p.start()
        try:
            assert _wait(lambda: p.errors >= 2)
        finally:
            p.stop()
    assert MARK not in caplog.text and "RuntimeError" in caplog.text


def test_run_guard_allows_one_run_per_process(Sess):
    with kr.run_guard(None) as first:
        assert first is True
        with kr.run_guard(None) as second:
            assert second is False
        assert kr.run_once(Sess, S(), None, now=NOW) is None
    with kr.run_guard(None) as again:
        assert again is True


# ====================================================================================================================== (h) CLI
@pytest.fixture()
def cli_db(tmp_path, monkeypatch):
    p = tmp_path / "de_cli_v1.db"
    url = f"sqlite:///{p}"
    e = create_engine(url, execution_options={"schema_translate_map": {"agent_meta": None}})
    Base.metadata.create_all(e)
    s = sessionmaker(bind=e, expire_on_commit=False)()
    c = conv(s)
    content, sp, _ = guideline_message()
    for age in (8, 9, 3):
        add(s, c, "assistant", content, sp, timedelta(days=age) - (datetime.now(timezone.utc) - NOW))      # created_at = real now - age (the CLI uses the real clock)
    s.close()
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.delenv("LOCAL_KB_CONTENT_RETENTION_DAYS", raising=False)
    yield SimpleNamespace(url=url, engine=e, path=p)
    e.dispose()


def _cli(argv, capsys):
    rc = kr.main(argv)
    out = capsys.readouterr()
    return rc, out.out, out.err


def _purged_count(e):
    with sessionmaker(bind=e)() as s:
        return sum(1 for m in s.execute(select(Message)).scalars() if (m.structured_payload or {}).get("guideline", {}).get("purged"))


def test_cli_dry_run_real_run_and_rerun(cli_db, capsys):
    rc, out, err = _cli(["--dry-run", "--json"], capsys)
    d = json.loads(out)
    assert rc == 0 and d["dry_run"] is True and (d["scanned"], d["purged"]) == (2, 2) and _purged_count(cli_db.engine) == 0
    rc, out, _ = _cli([], capsys)
    assert rc == 0 and out.startswith("kb-retention: ") and "purged=2" in out and "audit_written=True" in out and _purged_count(cli_db.engine) == 2
    rc, out, _ = _cli(["--json", "--batch", "1"], capsys)
    d = json.loads(out)
    assert rc == 0 and (d["purged"], d["already_purged"], d["batches"]) == (0, 2, 2)
    rc, out, _ = _cli(["--days", "1", "--json"], capsys)
    assert rc == 0 and json.loads(out)["purged"] == 1 and _purged_count(cli_db.engine) == 3
    with sessionmaker(bind=cli_db.engine)() as s:
        assert MARK not in "\n".join(snap(s))


@pytest.mark.parametrize("argv", [["--days", "0"], ["--days", "-2"], ["--days", "abc"], ["--days", "3651"], ["--batch", "0"], ["--bogus"],
                                  ["--days"], ["--batch", "x"]])
def test_cli_bad_arguments_exit_2(cli_db, capsys, argv):
    rc, out, err = _cli(argv, capsys)
    assert rc == 2 and _purged_count(cli_db.engine) == 0 and MARK not in out + err


def test_cli_errors_exit_1_without_content(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/missing_dir/none_v1.db")
    rc, out, err = _cli(["--dry-run"], capsys)
    assert rc == 1 and "error (OperationalError)" in err and out == ""
    monkeypatch.setenv("LOCAL_KB_CONTENT_RETENTION_DAYS", "0")
    rc, out, err = _cli(["--dry-run"], capsys)
    assert rc == 1 and "configuration error (LOCAL_KB_CONTENT_RETENTION_DAYS)" in err


def test_cli_as_a_module_in_a_subprocess(cli_db):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("LOCAL_KB_", "HTTP", "HTTPS"))}
    env.update(DATABASE_URL=cli_db.url, PYTHONPATH=str(SERVICE))
    cwd = str(cli_db.path.parent)                                     # not the service dir: no .env file is picked up
    r = subprocess.run([sys.executable, "-m", "app.maintenance.kb_retention", "--dry-run", "--json"], cwd=cwd, env=env, capture_output=True,
                       text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout.strip().splitlines()[-1])["purged"] == 2 and MARK not in r.stdout + r.stderr
    r = subprocess.run([sys.executable, "-m", "app.maintenance.kb_retention", "--days", "0"], cwd=cwd, env=env, capture_output=True, text=True,
                       timeout=120)
    assert r.returncode == 2
