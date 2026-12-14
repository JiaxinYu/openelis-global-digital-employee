"""retention v2 1214 through the real FastAPI app (SQLite, synthetic data, guardrails ON, LLM_PROVIDER=local_openai against the localhost mock oMLX server).

The SNOMED DB is built from the invented RF2 fixture, the guideline KB from the SYNTHETIC (fake values) guideline fixture; LOCAL_KB_MODE=local.
Covers:
  * one turn that calls BOTH knowledge tools stores the terminology card location (card_start / card_chars / card_sha256) and the guideline lead;
  * the app's own purger (injected clock): +8 days purges the guideline card only, +31 days the SNOMED card too; the audit rows written before are
    byte-identical, exactly one row is appended per non-empty run, the guard_event hash chain still verifies; the read endpoint shows both
    placeholders and the concept ids; the next turn may still cite a purged concept id;
  * GET /admin/retention + PUT /admin/retention/db-backup: administrator ok, non-administrator 403 (also for an invalid body), bad values 422, a change
    is audited (key / old / new only, no model name), an override beats the env value, an invalid override row falls back, nothing is deleted."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import admin_headers, chat, headers
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.llm import snomed_lookup as sl
from app.llm.base import LOCAL_KB_TOOL_NAME, SNOMED_TOOL_NAME
from app.maintenance import backup_retention as br
from app.maintenance import kb_retention as kr
from app.privacy import disclosure_guard as dg

REPO = Path(__file__).resolve().parents[2]
_MOCK = REPO / "tests" / "digital-employee" / "fixtures" / "mock_omlx_1214.py"
_spec = importlib.util.spec_from_file_location("mock_omlx_1214_ret2", _MOCK)
mock_omlx = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mock_omlx)

MODEL = "medgemma-2-26B-A4B-it-4bit"
KB_QUESTION = "What are the antimicrobial susceptibility breakpoints for Fakecillin in the synthetic Pseudomonas-like organism according to our local guideline?"


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, REPO / rel)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def dbs(tmp_path_factory):
    gen = _load("_ret2_make_synthetic_m100_v1", "tests/fixtures/local_kb/make_synthetic_m100_v1.py")
    ing = _load("_ret2_ingest_pdf_v1", "tools/guideline_kb/ingest_pdf_v1.py")
    sn = _load("_ret2_ingest_rf2_v1", "tools/snomed/ingest_rf2_v1.py")
    d = tmp_path_factory.mktemp("ret2")
    kb = str(d / "guideline_kb_ret2_v1.sqlite")
    for i, (key, status) in enumerate((("27", "superseded"), ("30", "current"))):
        e = gen.EDITIONS[key]
        args = ["--pdf", e["file"], "--doc-id", "SYN-M100", "--title", "Synthetic guideline", "--edition", e["edition"], "--year", str(e["year"]),
                "--status", status, "--out", kb] + (["--append"] if i else [])
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            assert ing.main(args, pages=["\n".join(p) for p in gen.pages_for(key)]) == 0
    snomed = str(d / "snomed_ret2_v1.sqlite")
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        assert sn.main(["--rf2", str(REPO / "tests" / "fixtures" / "snomed" / "synthetic_rf2_v1"), "--out", snomed, "--quiet"]) == 0
    return {"kb": kb, "snomed": snomed}


@pytest.fixture(autouse=True)
def _iso(monkeypatch):
    for var in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(var, raising=False)
    from app.llm.local_openai import LocalOpenAIProvider
    LocalOpenAIProvider._prompt_mode_endpoints.clear()
    dg._FP_CACHE.clear()
    yield


@pytest.fixture()
def omlx():
    srv = mock_omlx.MockOMLX(model_id=MODEL).start()
    yield srv
    srv.stop()


def _app(settings, omlx, dbs, **extra):
    from app.main import create_app
    s = settings.model_copy(update={"llm_provider": "local_openai", "local_llm_base_url": omlx.base_url, "local_llm_model": MODEL,
                                    "local_llm_ready_cache_seconds": 0.0, "local_llm_tools": "native", "local_kb_enabled": True, "local_kb_mode": "local",
                                    "local_kb_db_path": dbs["kb"], "snomed_lookup_enabled": True, "snomed_db_path": dbs["snomed"], **extra})
    return create_app(s), s


def _eng(settings):
    return create_engine(settings.database_url, execution_options={"schema_translate_map": {"agent_meta": None}})


def _rows(eng, table):
    with eng.connect() as c:
        return [json.dumps(dict(r), sort_keys=True, default=str, ensure_ascii=False) for r in c.execute(text(f"SELECT * FROM {table}")).mappings()]


def _message(eng, mid):
    """Through the ORM: Message.id is Uuid(as_uuid=False) - SQLite stores 32 hex digits WITHOUT hyphens, so a raw `WHERE id = :i` with the API's
    hyphenated id finds nothing; the ORM's bind processor converts it on every dialect."""
    from app.db.models import Message
    with sessionmaker(bind=eng)() as s:
        m = s.get(Message, mid)
        assert m is not None, "stored message not found"
        sp = m.structured_payload
        return m.content, (json.loads(sp) if isinstance(sp, str) else sp)


def _both_tools_reply():
    return {"status": 200, "json": mock_omlx.chat_reply(None, [mock_omlx.native_call(SNOMED_TOOL_NAME, {"query": "synthetic organism alpha"}),
                                                                mock_omlx.native_call(LOCAL_KB_TOOL_NAME, {"query": "Fakecillin Pseudomonas-like organism"})])}


def test_both_cards_turn_location_purge_in_two_steps_audit_and_next_turn(settings, omlx, dbs):
    from fastapi.testclient import TestClient
    from app.guardrails.store import GuardStore
    omlx.script = [_both_tools_reply()]
    app, s = _app(settings, omlx, dbs)
    eng = _eng(s)
    with TestClient(app) as c:
        j = chat(c, KB_QUESTION).json()
        assert j.get("guard") is None and "SCTID " in j["content"] and "合成菌甲" in j["content"] and j["guideline"]["status"] == "ok", j
        code = j["terminology"]["items"][0]["sctid"]
        content, sp = _message(eng, j["message_id"])
        t, g = sp["terminology"], sp["guideline"]
        span = content[t["card_start"]:t["card_start"] + t["card_chars"]]
        assert span.startswith(f"1. **SCTID {code}** · ") and sl.card_hash(span) == t["card_sha256"] and g["lead_chars"] == t["card_start"] + t["card_chars"]
        guideline_text = content[g["lead_chars"]:]
        assert "| 100 ug |" in guideline_text
        sess = sessionmaker(bind=eng)()
        gs = GuardStore(SimpleNamespace(demo_logins=[]))
        for k in ("strike", "lifted"):                                   # a non-empty hash chain to verify before / after
            gs._event(sess, k, "syn_user", "admin", {"n": 1})
        sess.commit()
        audit_before, guard_before = _rows(eng, "audit_logs"), _rows(eng, "guard_event")
        head_before = gs.verify_chain(sess)
        assert head_before["ok"] and head_before["checked"] >= 2
        p = app.state.kb_purger
        # +8 days: the guideline card only
        p.clock = lambda: datetime.now(timezone.utc) + timedelta(days=8)
        res = p.run_once()
        assert res is not None and res.purged == 1 and res.audit_written and p.last_snomed_result.purged == 0
        content8, sp8 = _message(eng, j["message_id"])
        assert "| 100 ug |" not in content8 and span in content8 and sp8["terminology"] == t
        assert content8[t["card_start"]:t["card_start"] + t["card_chars"]] == span
        # +31 days: the SNOMED card too
        p.clock = lambda: datetime.now(timezone.utc) + timedelta(days=31)
        res = p.run_once()
        assert res is not None and res.purged == 0 and res.already_purged == 1 and p.last_snomed_result.purged == 1
        assert p.last_snomed_result.by_method == {"recorded": 1} and p.last_run.audit_written
        content31, sp31 = _message(eng, j["message_id"])
        assert "合成菌甲" not in content31 and f"1. **SCTID {code}**" not in content31 and f"- SCTID {code}" in content31
        assert kr.SNOMED_PLACEHOLDER_EN.format(days=30) in content31 and kr.PLACEHOLDER_EN.format(days=7) in content31
        assert "合成菌甲" not in json.dumps(sp31, ensure_ascii=False) and sp31["terminology"]["items"][0]["sctid"] == code
        lead31 = content31[:sp31["guideline"]["lead_chars"]]
        assert lead31.endswith(content31[sp31["terminology"]["card_start"]:sp31["terminology"]["card_start"] + sp31["terminology"]["card_chars"]])
        assert kr.SNOMED_PLACEHOLDER_EN.format(days=30) in lead31 and kr.PLACEHOLDER_EN.format(days=7) in content31[len(lead31):]
        # audit: everything written before is byte-identical, exactly one row per non-empty run, the guard_event chain still verifies
        audit_after = _rows(eng, "audit_logs")
        assert set(audit_before) <= set(audit_after) and len(audit_after) == len(audit_before) + 2
        new = [json.loads(r) for r in audit_after if r not in audit_before]
        summaries = sorted((json.loads(r["input_summary"]) for r in new), key=lambda d: d["snomed"]["purged"])
        assert all(r["action_type"] == kr.ACTION_TYPE for r in new)
        assert summaries[0]["guideline"]["purged"] == 1 and summaries[0]["snomed"]["purged"] == 0
        assert summaries[1]["guideline"]["purged"] == 0 and summaries[1]["snomed"]["purged"] == 1
        assert _rows(eng, "guard_event") == guard_before and gs.verify_chain(sess) == head_before and head_before["ok"]
        sess.close()
        new_text = json.dumps(new, ensure_ascii=False)
        assert "合成菌甲" not in new_text and MODEL not in new_text and "| 100 ug |" not in new_text
        # read endpoint + next turn (the purged concept id is still a known code)
        r = c.get("/internal/v1/conversations", headers=headers())
        assert r.status_code == 200 and "合成菌甲" not in r.text and SNOMED_TOOL_NAME not in r.text and MODEL not in r.text
        omlx.script = [{"status": 200, "json": mock_omlx.chat_reply(f"As listed before, the SNOMED CT concept is {code}.")}]
        j2 = chat(c, "What was the SNOMED CT code for synthetic organism alpha again?", conv=j["conversation_id"]).json()
        assert j2.get("guard") is None and code in j2["content"], j2
    eng.dispose()


# ====================================================================================================================== admin endpoints
def test_admin_view_and_change_of_the_backup_retention(settings, omlx, dbs):
    from fastapi.testclient import TestClient
    app, s = _app(settings, omlx, dbs, db_backup_retention_days=12)
    eng = _eng(s)
    with TestClient(app) as c:
        r = c.get("/internal/v1/admin/retention", headers=admin_headers())
        assert r.status_code == 200, r.text
        v = r.json()
        assert (v["db_backup"]["days"], v["db_backup"]["source"], v["db_backup"]["min"], v["db_backup"]["max"], v["db_backup"]["writable"]) == (12, "env", 1, 365, True)
        assert v["guideline_text"]["days"] == 7 and v["snomed_text"]["days"] == 30 and not v["guideline_text"]["writable"] and not v["snomed_text"]["writable"]
        assert any("host" in n for n in v["notes"]) and MODEL not in r.text
        # non-administrators: 403, generic message, no value - also for an invalid body (the admin check runs first)
        for method, body in (("get", None), ("put", {"days": 30}), ("put", {"days": 0}), ("put", {"days": "x"})):
            rr = c.request(method.upper(), "/internal/v1/admin/retention" + ("/db-backup" if method == "put" else ""), headers=headers(), json=body)
            assert rr.status_code == 403 and rr.json()["error"]["code"] == "RBAC_FORBIDDEN", (method, body, rr.text)
            assert "db_backup" not in rr.text and "env_days" not in rr.text and "override" not in rr.text
        demo = c.get("/internal/v1/admin/retention", headers=headers("astai2026", roles=("Global Administrator",), lab_units=()))
        assert demo.status_code == 403
        # bad values: 422, nothing stored, nothing audited
        for bad in ({"days": 0}, {"days": 366}, {"days": -1}, {"days": True}, {"days": 7.5}, {"days": "7"}, {"days": None}, {}, {"days": 7, "extra": 1},
                    {"value": 7}):
            rr = c.put("/internal/v1/admin/retention/db-backup", headers=admin_headers(), json=bad)
            assert rr.status_code in (400, 422) and rr.json()["error"]["code"] == "VALIDATION_ERROR", (bad, rr.text)
        with eng.connect() as conn:
            assert conn.execute(text("SELECT count(*) FROM retention_override")).scalar() == 0
            assert conn.execute(text("SELECT count(*) FROM audit_logs WHERE action_type = :a"), {"a": br.ACTION_TYPE}).scalar() == 0
        messages_before = _rows(eng, "messages")
        # a valid change: override beats env, audited (key / old / new only), nothing deleted
        rr = c.put("/internal/v1/admin/retention/db-backup", headers=admin_headers(), json={"days": 30})
        assert rr.status_code == 200, rr.text
        body = rr.json()
        assert body["updated"] == {"key": br.KEY, "old": 12, "new": 30, "changed": True}
        assert (body["db_backup"]["days"], body["db_backup"]["source"], body["db_backup"]["env_days"], body["db_backup"]["last_changed_by"]) == (30, "override", 12, "acl_admin_m")
        v2 = c.get("/internal/v1/admin/retention", headers=admin_headers()).json()
        assert (v2["db_backup"]["days"], v2["db_backup"]["source"]) == (30, "override")
        rr = c.put("/internal/v1/admin/retention/db-backup", headers=admin_headers(), json={"days": 1})          # lowering deletes nothing here
        assert rr.status_code == 200 and rr.json()["updated"]["old"] == 30 and _rows(eng, "messages") == messages_before
        with eng.connect() as conn:
            rows = conn.execute(text("SELECT user_id, login_name, tool_name, input_summary, outcome FROM audit_logs WHERE action_type = :a"),
                                {"a": br.ACTION_TYPE}).mappings().all()
        summaries = sorted((json.loads(r["input_summary"]) if isinstance(r["input_summary"], str) else r["input_summary"] for r in rows), key=lambda d: d["new"])
        assert summaries == [{"key": br.KEY, "old": 30, "new": 1}, {"key": br.KEY, "old": 12, "new": 30}]
        assert all(r["login_name"] == "acl_admin_m" and r["outcome"] == "SUCCESS" for r in rows)
        admin_view = c.get(f"/internal/v1/audit-logs?action_type={br.ACTION_TYPE}", headers=admin_headers())
        assert admin_view.status_code == 200 and '"new": 30' in json.dumps(admin_view.json()) and MODEL not in admin_view.text
        mine = c.get(f"/internal/v1/audit-logs?action_type={br.ACTION_TYPE}", headers=headers())
        assert mine.status_code == 200 and br.ACTION_TYPE not in mine.text
        # an invalid override row (written around the API) falls back to the env value
        with eng.begin() as conn:
            conn.execute(text("UPDATE retention_override SET value = 999"))
        v3 = c.get("/internal/v1/admin/retention", headers=admin_headers()).json()
        assert (v3["db_backup"]["days"], v3["db_backup"]["source"], v3["db_backup"]["override_valid"]) == (12, "env", False)
        # the runtime endpoint is unchanged (no retention keys added)
        rt = c.get("/internal/v1/admin/assistant/runtime", headers=admin_headers()).json()
        assert "db_backup" not in rt and "retention" not in json.dumps(rt)
    eng.dispose()
