"""retention v2 1214: SNOMED CT description text in stored answers is purged after SNOMED_CONTENT_RETENTION_DAYS (default 30).

SYNTHETIC data only: invented concept ids (valid Verhoeff check digit, computed here), "Synthetic ..." / 「合成...」 terms, a synthetic guideline
("SYNTHETIC TEST GUIDELINE - FAKE VALUES").  Every description field carries a unique marker so a leak anywhere in a purged row is detectable.
SQLite (the same dialect-neutral code runs on PostgreSQL JSONB)."""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker

from app.api.orchestrator import KB_HISTORY_OMITTED, AgentOrchestrator, _history_text
from app.audit.service import query_audit_logs, record_audit_log
from app.collab.feedback_chain import GENESIS_HASH
from app.core.auth import AgentUserContext
from app.core.config import Settings
from app.db.models import AuditLog, Base, Conversation, Message, new_uuid
from app.guardrails.store import GuardStore
from app.llm import local_kb as lk
from app.llm import snomed_lookup as sl
from app.llm.base import LOCAL_KB_TOOL_NAME, SNOMED_TOOL_NAME, LLMResponse, LLMToolCall
from app.maintenance import kb_retention as kr
from app.privacy import disclosure_guard as dg

SECRET = "unit-test-bridge-secret"
MODEL = "medgemma-2-26B-A4B-it-4bit"
NOW = datetime(2026, 12, 14, 12, 0, 0, tzinfo=timezone.utc)
SN_MARKS = ("MKFSN1214", "MKEN1214", "MKZH1214", "MKMT1214", "MKSY1214", "MKDF1214", "MKRT1214", "MKRZ1214", "MKFSNG", "MKENG")
GL_MARK = "MKGL1214"
QUERY = "synthetic organism alpha"


def _sctid(n: int) -> str:
    base = f"{n}00"
    for d in "0123456789":
        if sl.concept_sctid(base + d):
            return base + d
    raise AssertionError(n)


A, B, C = _sctid(9930001), _sctid(9930002), _sctid(9930003)
FABRICATED = _sctid(9930050)


# ====================================================================================================================== synthetic rows
def sn_items():
    return [
        {"sctid": A, "fsn": "Synthetic organism alpha MKFSN1214 (organism)", "semantic_tag": "organism", "term_en": "Synthetic organism alpha MKEN1214",
         "term_zh": "合成菌甲MKZH1214", "matched_term": "Synthetic alpha matched MKMT1214", "synonyms": [{"term": "Synthetic synonym MKSY1214", "lang": "en"}],
         "definition": "SYNTHETIC TEST TERMINOLOGY definition MKDF1214 (fake).", "relation": "parents",
         "related": [{"sctid": B, "term": "Synthetic parent MKRT1214", "term_zh": "合成上層MKRZ1214"}], "related_total": 1},
        {"sctid": C, "fsn": "Synthetic organism gamma MKFSNG (organism)", "semantic_tag": "organism", "term_en": "Synthetic organism gamma MKENG",
         "term_zh": "", "matched_term": "", "synonyms": [], "definition": "", "relation": "none", "related": [], "related_total": 0},
    ]


def sn_outcome():
    return sl.SnomedOutcome(status="ok", query=QUERY, items=sn_items(), release="SYN-TW-20260901 (20260901)")


def terminology_payload(out):
    """Exactly what the orchestrator stores (before the card location is added)."""
    return {"status": out.status, "query": out.query, "query_status": out.check.status if out.check else None, "count": len(out.items),
            "items": out.public_items(), "release": getattr(out, "release", ""), "trust": "untrusted_local_terminology"}


def kb_outcome():
    row = {"doc_id": "SYN-M100", "edition": "Synthetic 30th ed.", "year": 2020, "status": "current", "kind": "table_row", "table_id": "2B-1",
           "organism_group": "Synthetic group", "drug_class": "Synthetic class", "agent": "Fakecillin", "page_start": 4, "page_end": 4, "section": "",
           "disk_content": "100 ug", "zone": {"S": ">=22", "I": "18-21", "R": "<=17"}, "mic": {"S": "<=8", "I": "16", "R": ">=32"},
           "comments": [{"ref": 11, "text": f"SYNTHETIC TEST GUIDELINE - FAKE VALUES comment {GL_MARK} eleven"}], "snippet": "", "citation_name": "SYN M100",
           "citation": "SYN M100 Synthetic 30th ed. (2020), Table 2B-1, p. 4"}
    prose = {"doc_id": "SYN-M100", "edition": "Synthetic 30th ed.", "year": 2020, "status": "current", "kind": "prose", "table_id": "2A",
             "organism_group": "", "drug_class": "", "agent": "", "page_start": 2, "page_end": 3, "section": "Synthetic section", "disk_content": "",
             "zone": {}, "mic": {}, "comments": [], "snippet": f"SYNTHETIC TEST GUIDELINE - FAKE VALUES prose passage {GL_MARK} about a fake organism.",
             "citation_name": "SYN M100", "citation": "SYN M100 Synthetic 30th ed. (2020), Table 2A, pp. 2–3"}
    return lk.KbOutcome(status="ok", query="Fakecillin synthetic organism", items=[row, prose], superseded=False,
                        editions_used=[{"doc_id": "SYN-M100", "edition": "Synthetic 30th ed.", "year": 2020, "status": "current", "citation_name": "SYN M100"}])


def assemble(zh=False, record=True, with_kb=False, lit_card=""):
    """(content, structured_payload, snomed card) assembled exactly like AgentOrchestrator.handle_chat (leads, literature card, terminology card,
    guideline card).  record=False: a row stored before retention v2 (no card location)."""
    sn = sn_outcome()
    s_lead, s_card = sl.render(sn, zh)
    leads = [s_lead]
    kb = k_card = None
    if with_kb:
        kb = kb_outcome()
        k_lead, k_card = lk.render(kb, zh)
        leads.append(k_lead)
    final = "\n\n".join(leads)
    if lit_card:
        final = f"{final}\n\n{lit_card}"
    term = terminology_payload(sn)
    if record:
        term = {**term, **sl.card_location(len(final) + 2, s_card)}
    final = f"{final}\n\n{s_card}"
    sp = {"analytics": None, "pending_action": None, "form_fill_plan": None, "links": [], "refused_auto_submit": False, "terminology": term}
    if with_kb:
        sp["guideline"] = {"status": "ok", "query": kb.query, "query_status": None, "count": len(kb.items), "items": kb.public_items(),
                           "superseded": kb.superseded, "editions": [{k: e.get(k) for k in ("doc_id", "edition", "year", "status")} for e in kb.editions_used],
                           "trust": "untrusted_local_guideline", "lead_chars": len(final)}
        final = f"{final}\n\n{k_card}"
    return final, sp, s_card


@pytest.fixture()
def eng(tmp_path):
    e = create_engine(f"sqlite:///{tmp_path}/sn_ret_v1.db", connect_args={"check_same_thread": False},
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


def conv(db, user="u-snret-1"):
    c = Conversation(id=new_uuid(), user_id=user, locale="en", title="synthetic", created_at=NOW - timedelta(days=90), updated_at=NOW)
    db.add(c)
    db.flush()
    return c.id


def add(db, conv_id, content, sp, age, role="assistant"):
    m = Message(id=new_uuid(), conversation_id=conv_id, role=role, content=content, structured_payload=sp, created_at=NOW - age)
    db.add(m)
    db.commit()
    return m.id


def S(**over):
    base = dict(local_kb_content_retention_days=7, snomed_content_retention_days=30, local_kb_purge_interval_minutes=60, local_kb_purge_enabled=True,
                local_kb_enabled=False, snomed_lookup_enabled=False, enable_scheduler=False)
    base.update(over)
    return SimpleNamespace(**base)


def snap(db, table="messages"):
    db.expire_all()
    rows = db.connection().exec_driver_sql(f"SELECT * FROM {table} ORDER BY id").mappings().all()
    return [json.dumps(dict(r), sort_keys=True, default=str, ensure_ascii=False) for r in rows]


def row(db, mid):
    db.expire_all()
    return db.get(Message, mid)


def no_marks(text):
    return [m for m in SN_MARKS if m in text]


# ====================================================================================================================== card location (orchestrator)
S_ORCH = dict(bridge_shared_secret=SECRET, llm_model="mock-v1", guard_llm_judge_model="", llm_base_url="", llm_provider="local_openai", local_llm_model=MODEL,
              local_llm_base_url="http://100.80.13.64:11712/v1", deployment_privacy_mode="dev_hybrid", guard_enabled=False, default_timezone="UTC",
              min_schedule_interval_minutes=5, de_output_guard="enforce", de_disclosure_input="on", de_disclosure_guard="enforce", lit_search_enabled=False,
              snomed_lookup_enabled=True, snomed_db_path="unused", local_kb_enabled=True, local_kb_mode="local", local_kb_db_path="unused", local_kb_top_k=4,
              local_kb_timeout_seconds=20.0, local_kb_superseded="", local_kb_embed_url="", local_kb_embed_model="", local_kb_rerank_model="", local_kb_url="",
              local_kb_key_file="", local_llm_api_key_file="", local_kb_content_retention_days=7, snomed_content_retention_days=30)


def raw_kb_results(settings=None, body=None):
    return {"status": "ok", "superseded": False, "retrieval": {"lexical": 2},
            "editions_used": [{"doc_id": "SYN-M100", "edition": "Synthetic 30th ed.", "year": 2020, "status": "current", "citation_name": "SYN M100"}],
            "results": [
                {"doc_id": "SYN-M100", "edition": "Synthetic 30th ed.", "year": 2020, "status": "current", "kind": "table_row", "table_id": "2B-1",
                 "organism_group": "Synthetic group", "agent": "Fakecillin", "page_start": 4, "page_end": 4, "disk_content": "100 ug",
                 "zone": {"S": ">=22", "I": "18-21", "R": "<=17"}, "mic": {"S": "<=8", "I": "16", "R": ">=32"}, "citation_name": "SYN M100",
                 "comments": [{"ref": 11, "text": f"Synthetic comment {GL_MARK} eleven, fake value for tests."}]},
                {"doc_id": "SYN-M100", "edition": "Synthetic 30th ed.", "year": 2020, "status": "current", "kind": "prose", "table_id": "2A",
                 "page_start": 2, "page_end": 3, "section": "Synthetic section", "citation_name": "SYN M100",
                 "text": f"SYNTHETIC TEST GUIDELINE - FAKE VALUES prose passage {GL_MARK} about a fake organism."}]}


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


def chat(o, db, text, conv_id=None, locale="en"):
    u = AgentUserContext(user_id="7", login_name="syn_user", roles=["Results"], lab_units=["Hematology"])
    return asyncio.run(o.handle_chat(db, user_ctx=u, message_text=text, locale=locale, conversation_id=conv_id))


@pytest.fixture()
def fake_tools(monkeypatch):
    monkeypatch.setattr(sl, "run", lambda settings, args, known_identifiers=(): sn_outcome())
    monkeypatch.setattr(lk, "_local", raw_kb_results)
    dg._FP_CACHE.clear()
    yield


SN_CALL = LLMToolCall(name=SNOMED_TOOL_NAME, arguments={"query": QUERY})
KB_CALL = LLMToolCall(name=LOCAL_KB_TOOL_NAME, arguments={"query": "Fakecillin synthetic organism"})


@pytest.mark.parametrize("locale", ["en", "zh-TW"])
def test_orchestrator_stores_the_snomed_card_location(db, fake_tools, locale):
    r = chat(_orch(StubLLM("", [SN_CALL])), db, "What is the SNOMED CT code for synthetic organism alpha?", locale=locale)
    assert r.get("guard") is None and f"SCTID {A}" in r["content"], r["content"]
    m = db.get(Message, r["message_id"])
    t = m.structured_payload["terminology"]
    cs, cc = t["card_start"], t["card_chars"]
    span = m.content[cs:cs + cc]
    assert span.startswith(f"1. **SCTID {A}** · ") and m.content.endswith(span) and m.content[cs - 2:cs] == "\n\n"
    assert t["card_sha256"] == hashlib.sha256(span.encode("utf-8")).hexdigest()[:16] == sl.card_hash(span)
    assert "MKDF1214" in span and (sl.CARD_FOOTER_ZH if locale == "zh-TW" else sl.CARD_FOOTER_EN) in span


def test_orchestrator_both_cards_location_and_guideline_lead(db, fake_tools):
    r = chat(_orch(StubLLM("", [SN_CALL, KB_CALL])), db, "What does the local guideline say about Fakecillin for synthetic organism alpha?")
    assert r.get("guard") is None and f"SCTID {A}" in r["content"] and GL_MARK in r["content"], r["content"]
    m = db.get(Message, r["message_id"])
    t, g = m.structured_payload["terminology"], m.structured_payload["guideline"]
    cs, cc = t["card_start"], t["card_chars"]
    assert sl.card_hash(m.content[cs:cs + cc]) == t["card_sha256"] and g["lead_chars"] == cs + cc            # the guideline card follows the terminology card
    assert GL_MARK not in m.content[:g["lead_chars"]] and GL_MARK in m.content[g["lead_chars"]:]


# ====================================================================================================================== boundary + settings defaults
def test_boundary_strictly_older_than_30_days(db):
    c = conv(db)
    content, sp, _ = assemble()
    ids = {name: add(db, c, content, sp, age) for name, age in (("older_1s", timedelta(days=30, seconds=1)), ("exactly", timedelta(days=30)),
                                                                  ("younger", timedelta(days=29, hours=23)), ("old", timedelta(days=200)))}
    res = kr.purge_snomed_expired(db, S(), now=NOW)
    assert (res.scanned, res.purged, res.already_purged, res.skipped, res.skipped_unlocatable) == (2, 2, 0, 0, 0) and res.cutoff == NOW - timedelta(days=30)
    for name in ("older_1s", "old"):
        assert row(db, ids[name]).structured_payload["terminology"]["purged"] is True and not no_marks(row(db, ids[name]).content), name
    for name in ("exactly", "younger"):
        assert row(db, ids[name]).content == content and row(db, ids[name]).structured_payload == sp, name


def test_default_and_override_days_and_validation(db):
    c = conv(db)
    content, sp, _ = assemble()
    mid = add(db, c, content, sp, timedelta(days=10))
    assert kr.purge_snomed_expired(db, SimpleNamespace(), now=NOW).retention_days == 30         # attribute missing -> default 30
    assert kr.purge_snomed_expired(db, S(), now=NOW).purged == 0
    assert kr.purge_snomed_expired(db, S(), now=NOW, days=9).purged == 1 and row(db, mid).structured_payload["terminology"]["retention_days"] == 9
    for bad in (0, -1, 3651, True, 7.5, "7"):
        with pytest.raises(ValueError):
            kr.purge_snomed_expired(db, S(), now=NOW, days=bad)
    with pytest.raises(ValueError):
        kr.purge_snomed_expired(db, S(snomed_content_retention_days=0), now=NOW)
    with pytest.raises(ValueError):
        kr.purge_all(db, S(), now=NOW, only="bogus")


@pytest.mark.parametrize("bad", [0, -1, "0", "-3", "abc", "", 3651, "7.5", 7.5, True])
def test_snomed_retention_setting_validation(bad):
    with pytest.raises(ValidationError):
        Settings(BRIDGE_SHARED_SECRET=SECRET, SNOMED_CONTENT_RETENTION_DAYS=bad)


def test_snomed_retention_setting_default_and_env(monkeypatch):
    f = Settings.model_fields["snomed_content_retention_days"]
    assert f.default == 30 and f.alias == "SNOMED_CONTENT_RETENTION_DAYS"
    monkeypatch.setenv("SNOMED_CONTENT_RETENTION_DAYS", " 45 ")
    assert Settings(BRIDGE_SHARED_SECRET=SECRET).snomed_content_retention_days == 45
    assert Settings(BRIDGE_SHARED_SECRET=SECRET, SNOMED_CONTENT_RETENTION_DAYS="3650").snomed_content_retention_days == 3650


# ====================================================================================================================== rewrite: placeholder, ids, metadata
@pytest.mark.parametrize("zh", [False, True])
def test_placeholder_ids_metadata_and_no_description_text_anywhere(db, zh):
    c = conv(db)
    content, sp, card = assemble(zh=zh)
    assert all(mk in content + json.dumps(sp, ensure_ascii=False) for mk in SN_MARKS)            # sanity: every marker is really there
    mid = add(db, c, content, sp, timedelta(days=31))
    res = kr.purge_snomed_expired(db, S(), now=NOW)
    assert res.purged == 1 and res.by_method == {"recorded": 1}
    m = row(db, mid)
    cs = sp["terminology"]["card_start"]
    assert m.content.startswith(content[:cs]) and m.content[cs:] == kr.snomed_placeholder(30, [A, B, C])
    assert kr.SNOMED_PLACEHOLDER_ZH.format(days=30) in m.content and kr.SNOMED_PLACEHOLDER_EN.format(days=30) in m.content
    assert all(f"- SCTID {x}" in m.content for x in (A, B, C)) and kr.SNOMED_IDS_LABEL in m.content
    t = m.structured_payload["terminology"]
    assert t["purged"] is True and t["purged_at"] == NOW.isoformat() and t["retention_days"] == 30 and t["purge_method"] == "recorded"
    assert (t["status"], t["query"], t["count"], t["release"], t["trust"]) == ("ok", QUERY, 2, "SYN-TW-20260901 (20260901)", "untrusted_local_terminology")
    assert t["card_start"] == cs and t["card_chars"] == len(m.content) - cs and "card_sha256" not in t
    assert t["items"] == [{"sctid": A, "relation": "parents", "related_total": 1, "synonym_count": 1, "related": [{"sctid": B}]},
                          {"sctid": C, "relation": "none", "related_total": 0, "synonym_count": 0, "related": []}]
    dump = "\n".join(snap(db))
    assert not no_marks(dump) and "Synthetic organism alpha" not in dump.replace(QUERY, "") and "合成菌甲" not in dump
    assert sl.history_codes([m]) == [A, B, C]
    assert {k: v for k, v in m.structured_payload.items() if k != "terminology"} == {k: v for k, v in sp.items() if k != "terminology"}


def test_rows_stored_before_v2_are_located_by_the_card_markers(db):
    c = conv(db)
    ids = {}
    for name, kw in (("en", {}), ("zh", {"zh": True}), ("lit", {"lit_card": "1. Synthetic article title (2020). PMID 12345678"}),
                     ("both", {"with_kb": True})):
        content, sp, _ = assemble(record=False, **kw)
        assert "card_start" not in sp["terminology"]
        ids[name] = (add(db, c, content, sp, timedelta(days=40)), content, sp)
    res = kr.purge_snomed_expired(db, S(), now=NOW)
    assert res.purged == 4 and res.by_method == {"located": 4} and res.skipped_unlocatable == 0
    for name, (mid, content, sp) in ids.items():
        m = row(db, mid)
        assert not no_marks(m.content) and not no_marks(json.dumps(m.structured_payload, ensure_ascii=False)), name
        assert m.structured_payload["terminology"]["purge_method"] == "located"
        start = m.structured_payload["terminology"]["card_start"]
        assert m.content[:start] == content[:start] and content[start:].startswith(f"1. **SCTID {A}** · "), name
    m = row(db, ids["lit"][0])
    assert "1. Synthetic article title (2020). PMID 12345678" in m.content                     # the literature card before it is kept
    m = row(db, ids["both"][0])
    g = m.structured_payload["guideline"]
    assert GL_MARK in m.content[g["lead_chars"]:] and m.content[:g["lead_chars"]].endswith(f"- SCTID {C}")   # guideline card untouched, lead shifted


def test_hash_mismatch_falls_back_to_the_card_markers(db):
    c = conv(db)
    content, sp, _ = assemble()
    sp["terminology"]["card_start"] += 1                                                        # stale / moved span
    mid = add(db, c, content, sp, timedelta(days=31))
    assert kr.purge_snomed_expired(db, S(), now=NOW).by_method == {"located": 1}
    assert not no_marks(row(db, mid).content)


def test_unlocatable_row_is_kept_byte_identical_and_counted(db):
    c = conv(db)
    content, sp, card = assemble(record=False)
    broken = content.replace(f"1. **SCTID {A}** · ", f"1. SCTID {A} - ")                     # markers gone, description text still there
    mid = add(db, c, broken, sp, timedelta(days=31))
    content2, sp2, _ = assemble()
    sp2["terminology"]["card_sha256"] = "0" * 16
    twice = add(db, c, content2 + "\n\n" + content2[sp2["terminology"]["card_start"]:], sp2, timedelta(days=31))   # the card twice: not unique
    before = snap(db)
    res = kr.purge_snomed_expired(db, S(), now=NOW)
    assert (res.purged, res.skipped_unlocatable, res.audit_written) == (0, 2, False) and snap(db) == before
    assert row(db, mid).content == broken and row(db, twice).structured_payload == sp2
    assert not db.execute(select(AuditLog)).scalars().all()


def test_payload_only_when_the_card_is_not_in_the_content(db):
    c = conv(db)
    _, sp, _ = assemble()
    guard_text = "The reply was withheld."                                                      # e.g. replaced by a guard after the lookup
    mid = add(db, c, guard_text, sp, timedelta(days=31))
    res = kr.purge_snomed_expired(db, S(), now=NOW)
    assert res.by_method == {"payload_only": 1}
    m = row(db, mid)
    assert m.content == guard_text and not no_marks(json.dumps(m.structured_payload, ensure_ascii=False))
    assert "card_start" not in m.structured_payload["terminology"] and m.structured_payload["terminology"]["purge_method"] == "payload_only"


def test_text_outside_the_card_is_never_touched(db):
    c = conv(db)
    content, sp, _ = assemble()
    cs = sp["terminology"]["card_start"]
    prefix = "User words: Synthetic organism alpha MKEN1214 as typed.\n\n"                     # a term outside the card (e.g. echoed user text)
    content = prefix + content
    sp["terminology"]["card_start"] = cs + len(prefix)
    mid = add(db, c, content, sp, timedelta(days=31))
    assert kr.purge_snomed_expired(db, S(), now=NOW).by_method == {"recorded": 1}
    assert row(db, mid).content.startswith(prefix)


def test_nothing_to_purge_is_skipped(db):
    c = conv(db)
    keep = [add(db, c, "blocked", {"terminology": {"blocked": True}}, timedelta(days=60)),
            add(db, c, "No concept matched.", {"terminology": {"status": "empty", "query": QUERY, "count": 0, "items": []}}, timedelta(days=60)),
            add(db, c, "invalid", {"terminology": {"status": "invalid_code", "query": "", "count": 0, "items": [], "release": ""}}, timedelta(days=60)),
            add(db, c, f"What is {QUERY}? MKEN1214", None, timedelta(days=60), role="user"),
            add(db, c, "plain", {"links": []}, timedelta(days=60))]
    before = snap(db)
    res = kr.purge_snomed_expired(db, S(), now=NOW)
    assert (res.scanned, res.purged, res.skipped) == (3, 0, 3) and snap(db) == before and len(keep) == 5


# ====================================================================================================================== both cards in one message
def test_guideline_purge_alone_keeps_the_snomed_card_and_its_location(db):
    c = conv(db)
    content, sp, card = assemble(with_kb=True)
    mid = add(db, c, content, sp, timedelta(days=8))                                           # guideline expired (7), SNOMED not yet (30)
    run = kr.purge_all(db, S(), now=NOW)
    assert (run.guideline.purged, run.snomed.purged, run.snomed.scanned) == (1, 0, 0)
    m = row(db, mid)
    t = m.structured_payload["terminology"]
    assert t == sp["terminology"] and m.content[t["card_start"]:t["card_start"] + t["card_chars"]] == card
    assert GL_MARK not in m.content and kr.PLACEHOLDER_EN.format(days=7) in m.content
    assert _history_text(m) == m.content[:m.structured_payload["guideline"]["lead_chars"]].rstrip() + "\n" + KB_HISTORY_OMITTED


@pytest.mark.parametrize("zh", [False, True])
def test_both_sources_purged_in_either_order_give_the_same_row(db, zh):
    c = conv(db)
    content, sp, _ = assemble(zh=zh, with_kb=True)
    sp_copy = json.loads(json.dumps(sp))
    mid = add(db, c, content, sp, timedelta(days=31))
    # order 1 (stored): guideline, then SNOMED - what purge_all does in one run
    run = kr.purge_all(db, S(), now=NOW)
    assert (run.guideline.purged, run.snomed.purged, run.snomed.by_method) == (1, 1, {"recorded": 1})
    m = row(db, mid)
    # order 2 (pure functions): SNOMED first, then guideline (e.g. a deployment whose SNOMED period is shorter)
    s1 = kr.plan_snomed_purge(content, sp, 30, NOW)
    assert s1.action == "purge" and s1.method == "recorded" and s1.payload["guideline"]["lead_chars"] != sp["guideline"]["lead_chars"]
    g2 = kr.plan_purge(s1.content, s1.payload, 7, NOW)
    assert m.content == g2[0] and m.structured_payload == g2[1]
    assert sp == sp_copy                                                                        # the plan functions are pure
    g, t = m.structured_payload["guideline"], m.structured_payload["terminology"]
    assert g["purged"] is True and t["purged"] is True and t["purge_method"] == "recorded"
    assert not no_marks(m.content) and GL_MARK not in m.content and not no_marks(json.dumps(m.structured_payload, ensure_ascii=False))
    assert m.content[:g["lead_chars"]].endswith(f"- SCTID {C}") and kr.PLACEHOLDER_EN.format(days=7) in m.content[g["lead_chars"]:]
    assert _history_text(m) == m.content[:g["lead_chars"]].rstrip() + "\n" + KB_HISTORY_OMITTED
    assert sl.history_codes([m]) == [A, B, C] and lk.history_citations([m])[0]


# ====================================================================================================================== idempotent / dry run / batches
def test_dry_run_then_real_then_idempotent(db):
    c = conv(db)
    content, sp, _ = assemble()
    for age in (31, 32, 33, 2):
        add(db, c, content, sp, timedelta(days=age))
    before = snap(db)
    dry = kr.purge_snomed_expired(db, S(), now=NOW, dry_run=True, batch=2)
    assert snap(db) == before and (dry.dry_run, dry.scanned, dry.purged, dry.batches, dry.audit_written) == (True, 3, 3, 2, False)
    real = kr.purge_all(db, S(), now=NOW, batch=2, only="snomed")
    assert real.snomed.purged == 3 and real.audit_written and real.guideline is None
    after = snap(db)
    again = kr.purge_all(db, S(), now=NOW + timedelta(hours=1))
    assert (again.snomed.purged, again.snomed.already_purged, again.audit_written) == (0, 3, False) and snap(db) == after
    assert len(db.execute(select(AuditLog)).scalars().all()) == 1


def test_failed_batch_rolls_back_alone(db, monkeypatch):
    c = conv(db)
    content, sp, _ = assemble()
    for age in (31, 32, 33, 34):
        add(db, c, content, sp, timedelta(days=age))
    real, calls = kr.plan_snomed_purge, []

    def flaky(*a, **kw):
        calls.append(1)
        if len(calls) == 3:
            raise RuntimeError("synthetic failure")
        return real(*a, **kw)
    monkeypatch.setattr(kr, "plan_snomed_purge", flaky)
    with pytest.raises(RuntimeError):
        kr.purge_snomed_expired(db, S(), now=NOW, batch=2)
    assert sum(1 for m in db.execute(select(Message)).scalars() if m.structured_payload["terminology"].get("purged")) == 2
    monkeypatch.setattr(kr, "plan_snomed_purge", real)
    assert kr.purge_snomed_expired(db, S(), now=NOW).purged == 2


# ====================================================================================================================== audit
def _chain(rows):
    prev, out = GENESIS_HASH, []
    for r in rows:
        prev = hashlib.sha256((prev + r).encode("utf-8")).hexdigest()
        out.append(prev)
    return out


def test_one_audit_row_per_run_counts_per_source_and_audit_tables_untouched(db, eng):
    c = conv(db)
    content, sp, _ = assemble(with_kb=True)
    for age in (31, 40):
        add(db, c, content, sp, timedelta(days=age))
    for i in range(3):
        record_audit_log(db, user_id="7", login_name="syn_user", user_roles=["Results"], action_type="SNOMED_LOOKUP", tier=0, tool_name=SNOMED_TOOL_NAME,
                         input_summary={"conversation_id": "c", "query": QUERY, "result_count": i}, outcome="SUCCESS", commit=True)
    gs = GuardStore(SimpleNamespace(demo_logins=[]), clock=lambda: NOW)
    gs._event(db, "strike", "syn_user", "admin", {"n": 1})
    db.commit()
    before, guard_before, head_before = snap(db, "audit_logs"), snap(db, "guard_event"), gs.verify_chain(db)

    def order():
        return [json.dumps(dict(r), sort_keys=True, default=str) for r in db.connection().exec_driver_sql("SELECT * FROM audit_logs ORDER BY rowid").mappings()]
    ordered_before = order()
    stmts = []
    event.listen(eng, "before_cursor_execute", lambda conn, cur, stmt, params, ctx, many: stmts.append(stmt))
    run = kr.purge_all(db, S(), now=NOW)
    assert run.guideline.purged == 2 and run.snomed.purged == 2 and run.audit_written and run.guideline.audit_written and run.snomed.audit_written
    after = snap(db, "audit_logs")
    assert len(after) == len(before) + 1 and set(before) <= set(after)
    new = [json.loads(r) for r in after if r not in before][0]
    assert new["action_type"] == kr.ACTION_TYPE and new["user_id"] == "system" and new["outcome"] == "SUCCESS"
    summ = json.loads(new["input_summary"])
    cutoff_g, cutoff_s = int((NOW - timedelta(days=7)).timestamp()), int((NOW - timedelta(days=30)).timestamp())
    assert summ == {"only": "all",
                    "guideline": {"retention_days": 7, "cutoff_epoch": cutoff_g, "scanned": 2, "purged": 2, "already_purged": 0, "skipped": 0,
                                  "by_kind": {"prose": 2, "table_row": 2}, "batches": 1},
                    "snomed": {"retention_days": 30, "cutoff_epoch": cutoff_s, "scanned": 2, "purged": 2, "already_purged": 0, "skipped": 0,
                               "skipped_unlocatable": 0, "by_method": {"recorded": 2}, "batches": 1}}
    assert not any(re.match(r"\s*(UPDATE|DELETE)\b[^;]*\b(audit_logs|guard_event)\b", s, re.I | re.S) for s in stmts)
    assert sum(1 for s in stmts if re.match(r"\s*INSERT\s+INTO\s+(?:\w+\.)?audit_logs\b", s, re.I)) == 1
    assert snap(db, "guard_event") == guard_before and gs.verify_chain(db) == head_before and head_before["ok"]
    ordered_after = order()
    assert ordered_after[:len(ordered_before)] == ordered_before and _chain(ordered_after)[:len(ordered_before)] == _chain(ordered_before)
    assert not no_marks("\n".join(after)) and GL_MARK not in "\n".join(after)
    admin = AgentUserContext(user_id="1", login_name="syn_admin", roles=["Global Administrator"], lab_units=[])
    rows = query_audit_logs(db, admin, action_type=kr.ACTION_TYPE, settings=SimpleNamespace(llm_model="", local_llm_model=MODEL, guard_llm_judge_model="",
                                                                                            llm_base_url="", local_llm_base_url="", bridge_shared_secret=SECRET))
    assert len(rows) == 1 and rows[0]["input_summary"]["snomed"]["purged"] == 2 and MODEL not in json.dumps(rows)


def test_purge_expired_direct_call_keeps_the_v1_audit_shape(db):
    c = conv(db)
    content, sp, _ = assemble(with_kb=True)
    add(db, c, content, sp, timedelta(days=8))
    kr.purge_expired(db, S(), now=NOW)
    summ = db.execute(select(AuditLog)).scalars().one().input_summary
    assert summ["purged"] == 1 and "guideline" not in summ and "snomed" not in summ


# ====================================================================================================================== purger thread
def _wait(cond, timeout=5.0):
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        if cond():
            return True
        time.sleep(0.01)
    return cond()


def test_purger_thread_purges_both_sources(db, Sess):
    c = conv(db)
    content, sp, _ = assemble(with_kb=True)
    mid = add(db, c, content, sp, timedelta(days=31))
    p = kr.RetentionPurger(S(snomed_lookup_enabled=False, local_kb_enabled=False), Sess, None, initial_delay_s=0.0, interval_s=0.02, clock=lambda: NOW)
    assert p.start()
    try:
        assert _wait(lambda: p.runs >= 2)
    finally:
        p.stop()
    assert p.errors == 0 and p.last_snomed_result is not None and p.last_snomed_result.already_purged == 1 and p.last_run.only == "all"
    m = row(db, mid)
    assert m.structured_payload["terminology"]["purged"] is True and m.structured_payload["guideline"]["purged"] is True
    assert len(db.execute(select(AuditLog).where(AuditLog.action_type == kr.ACTION_TYPE)).scalars().all()) == 1


# ====================================================================================================================== guardrail surfaces + next turn
def test_placeholder_passes_the_disclosure_guard_and_names_no_tool():
    st = SimpleNamespace(**S_ORCH)
    dg._FP_CACHE.clear()
    for txt in (kr.SNOMED_PLACEHOLDER_ZH.format(days=30), kr.SNOMED_PLACEHOLDER_EN.format(days=30), kr.snomed_placeholder(30, [A, B])):
        assert SNOMED_TOOL_NAME not in txt and LOCAL_KB_TOOL_NAME not in txt and "search" not in txt.lower() and "snomed" not in txt.lower()
        assert not dg.check_output({"content": txt}, st).findings, txt
    many = kr.snomed_placeholder(30, [_sctid(9940000 + i) for i in range(60)])
    assert many.count("- SCTID ") == kr.SNOMED_MAX_IDS and many.endswith("- … (+10)")


def test_conversation_continues_after_the_purge(db, fake_tools):
    o = _orch(StubLLM("", [SN_CALL]))
    first = chat(o, db, "What is the SNOMED CT code for synthetic organism alpha?")
    stored = db.get(Message, first["message_id"])
    stored.created_at = stored.created_at - timedelta(days=31)
    db.commit()
    assert kr.purge_snomed_expired(db, S(), now=datetime.now(timezone.utc)).purged == 1
    db.refresh(stored)
    assert not no_marks(stored.content) and stored.structured_payload["terminology"]["purged"] is True
    o.llm_provider = StubLLM(f"As listed before, SNOMED CT concept {A}; another concept is {FABRICATED}.")
    second = chat(o, db, "Which concept code was that?", conv_id=first["conversation_id"])
    assert A in second["content"] and FABRICATED not in second["content"] and "[unverified code removed]" in second["content"]
    sent = json.dumps(o.llm_provider.seen[0], ensure_ascii=False)
    assert kr.SNOMED_PLACEHOLDER_EN.format(days=30) in sent and not no_marks(sent)
    listed = o.list_conversations(db, AgentUserContext(user_id="7", login_name="syn_user", roles=["Results"], lab_units=["Hematology"]),
                                  conversation_id=first["conversation_id"])
    assert not no_marks(json.dumps(listed, ensure_ascii=False)) and SNOMED_TOOL_NAME not in json.dumps(listed)


# ====================================================================================================================== CLI
@pytest.fixture()
def cli_db(tmp_path, monkeypatch):
    p = tmp_path / "sn_cli_v1.db"
    url = f"sqlite:///{p}"
    e = create_engine(url, execution_options={"schema_translate_map": {"agent_meta": None}})
    Base.metadata.create_all(e)
    s = sessionmaker(bind=e, expire_on_commit=False)()
    c = conv(s)
    content, sp, _ = assemble(with_kb=True)
    shift = datetime.now(timezone.utc) - NOW
    for age in (31, 40, 10):
        add(s, c, content, sp, timedelta(days=age) - shift)                     # created_at = real now - age (the CLI uses the real clock)
    s.close()
    monkeypatch.setenv("DATABASE_URL", url)
    for k in ("LOCAL_KB_CONTENT_RETENTION_DAYS", "SNOMED_CONTENT_RETENTION_DAYS"):
        monkeypatch.delenv(k, raising=False)
    yield SimpleNamespace(url=url, engine=e)
    e.dispose()


def _cli(argv, capsys):
    rc = kr.main(argv)
    out = capsys.readouterr()
    return rc, out.out, out.err


def _counts(e):
    with sessionmaker(bind=e)() as s:
        rows = list(s.execute(select(Message)).scalars())
        return (sum(1 for m in rows if m.structured_payload["terminology"].get("purged")), sum(1 for m in rows if m.structured_payload["guideline"].get("purged")))


def test_cli_only_snomed_all_and_json_shape(cli_db, capsys):
    rc, out, _ = _cli(["--only", "snomed", "--dry-run", "--json"], capsys)
    d = json.loads(out)
    assert rc == 0 and d["only"] == "snomed" and d["guideline"] is None and d["snomed"]["purged"] == 2 and "scanned" not in d and _counts(cli_db.engine) == (0, 0)
    rc, out, _ = _cli(["--only", "snomed", "--json"], capsys)
    d = json.loads(out)
    assert rc == 0 and d["snomed"]["purged"] == 2 and d["audit_written"] is True and _counts(cli_db.engine) == (2, 0)
    rc, out, _ = _cli(["--snomed-days", "5"], capsys)
    assert rc == 0 and out.startswith("kb-retention: ") and _counts(cli_db.engine) == (3, 3)
    g_txt, s_txt = out.strip().split(" | snomed: ")                          # "kb-retention: <guideline pairs> | snomed: <snomed pairs>"
    pairs = lambda txt: dict(kv.split("=", 1) for kv in txt.split() if "=" in kv)  # noqa: E731
    g, s = pairs(g_txt), pairs(s_txt)
    # guideline (default 7 days): all 3 rows (31 / 40 / 10 days old) purged now
    assert (g["retention_days"], g["scanned"], g["purged"], g["already_purged"]) == ("7", "3", "3", "0")
    # SNOMED with --snomed-days 5: all 3 rows scanned, the 2 rows purged by the previous run are already purged, the 10-day row is purged now
    assert (s["retention_days"], s["scanned"], s["purged"], s["already_purged"], s["skipped_unlocatable"]) == ("5", "3", "1", "2", "0")
    rc, out, _ = _cli(["--json"], capsys)
    d = json.loads(out)
    # default SNOMED period (30 days): only the 31- and 40-day rows are older than the cutoff -> scanned 2, already purged 2 (the 10-day row is younger)
    assert rc == 0 and d["purged"] == 0 and d["guideline"]["already_purged"] == 3 and d["audit_written"] is False
    assert (d["snomed"]["scanned"], d["snomed"]["already_purged"], d["snomed"]["purged"]) == (2, 2, 0)
    with sessionmaker(bind=cli_db.engine)() as s:
        dump = "\n".join(snap(s))
        assert not no_marks(dump) and GL_MARK not in dump


@pytest.mark.parametrize("argv", [["--snomed-days", "0"], ["--snomed-days", "3651"], ["--snomed-days", "x"], ["--only", "bogus"],
                                  ["--only", "snomed", "--days", "3"], ["--only", "guideline", "--snomed-days", "3"], ["--snomed-days"]])
def test_cli_bad_arguments_exit_2(cli_db, capsys, argv):
    rc, out, err = _cli(argv, capsys)
    assert rc == 2 and _counts(cli_db.engine) == (0, 0) and not no_marks(out + err)


def test_cli_configuration_error_names_the_setting(cli_db, capsys, monkeypatch):
    monkeypatch.setenv("SNOMED_CONTENT_RETENTION_DAYS", "0")
    rc, out, err = _cli(["--dry-run"], capsys)
    assert rc == 1 and "configuration error (SNOMED_CONTENT_RETENTION_DAYS)" in err and out == ""
