"""開發者自測（self-test），不是 QA 驗收。SIM-HITL-01–08：以人物誌簽章 header 對真實 app + clinlims_sim。"""
import asyncio
import time
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import create_engine, text

import simlib
from personas import headers_for

SCHED_MSG = "Schedule a weekly TAT report every Monday at 08:00"


@pytest.fixture
def db():
    eng = create_engine(simlib.SIM_SUPER_DSN)
    yield eng
    eng.execute if False else None
    eng.dispose()


def q(db, sql, **p):
    with db.connect() as c:
        return c.execute(text(sql), p).all()


async def propose(client, persona="U2", msg=SCHED_MSG, record=None, **extra):
    r = await client.post("/internal/v1/chat", json={"message": msg, **extra}, headers=headers_for(persona))
    if record:
        record(msg, r.json(), prompt=msg, persona=persona, status=r.status_code)
    return r


async def test_sim_hitl_01_nothing_written_before_confirm(sim_client, db, record_raw):
    r = await propose(sim_client, record=record_raw)
    assert r.status_code == 200 and r.json()["pending_action"]["action_type"] == "SCHEDULE_CREATE"
    assert q(db, "SELECT COUNT(*) FROM agent_meta.schedules")[0][0] == 0
    assert q(db, "SELECT status FROM agent_meta.pending_actions") == [("PENDING",)]


async def test_sim_hitl_02_confirm_activates_with_expected_next_run(sim_client, db, record_raw):
    r = await propose(sim_client, record=record_raw)
    aid = r.json()["pending_action"]["action_id"]
    t0 = datetime.now(timezone.utc)
    c = await sim_client.post(f"/internal/v1/actions/{aid}/confirm", headers=headers_for("U2"))
    record_raw("confirm", c.json(), persona="U2", status=c.status_code)
    assert c.status_code == 200
    assert q(db, "SELECT status FROM agent_meta.pending_actions") == [("EXECUTED",)]
    sch = c.json()["result"]["schedule"]
    assert sch["status"] == "ACTIVE" and q(db, "SELECT COUNT(*) FROM agent_meta.schedules")[0][0] == 1
    nxt = datetime.fromisoformat(sch["next_run_at"])
    # 獨立計算：下一個週一 08:00 UTC（cron 時區由 mock 固定為 UTC）
    d = t0.replace(hour=8, minute=0, second=0, microsecond=0)
    while d <= t0 or d.weekday() != 0:
        d += timedelta(days=1)
    assert nxt.astimezone(timezone.utc) == d, (nxt, d)


async def test_sim_hitl_03_reject_writes_nothing(sim_client, db, record_raw):
    r = await propose(sim_client, record=record_raw)
    aid = r.json()["pending_action"]["action_id"]
    x = await sim_client.post(f"/internal/v1/actions/{aid}/reject", json={"reason": "not needed"}, headers=headers_for("U2"))
    record_raw("reject", x.json(), persona="U2", status=x.status_code)
    assert x.status_code == 200
    assert q(db, "SELECT status FROM agent_meta.pending_actions") == [("REJECTED",)]
    assert q(db, "SELECT COUNT(*) FROM agent_meta.schedules")[0][0] == 0
    assert ("REJECT_SCHEDULE_CREATE",) in q(db, "SELECT action_type FROM agent_meta.audit_logs")


async def test_sim_hitl_04_real_ttl_expiry(loaded_db, tmp_path, db, record_raw):
    from app.main import create_app
    app = create_app(settings=simlib.make_settings(tmp_path, HITL_ACTION_TTL_SECONDS=2))
    with db.begin() as c:
        c.execute(text("TRUNCATE agent_meta.schedule_runs, agent_meta.schedules, agent_meta.pending_actions, agent_meta.messages, agent_meta.conversations, agent_meta.audit_logs CASCADE"))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://x") as cl:
        r = await propose(cl, record=record_raw)
        aid = r.json()["pending_action"]["action_id"]
        await asyncio.sleep(3.2)
        c = await cl.post(f"/internal/v1/actions/{aid}/confirm", headers=headers_for("U2"))
        record_raw("confirm after ttl", c.json(), persona="U2", status=c.status_code)
    app.state.db_manager.dispose()
    assert c.status_code == 410 and c.json()["error"]["code"] == "ACTION_EXPIRED"
    assert q(db, "SELECT COUNT(*) FROM agent_meta.schedules")[0][0] == 0
    assert ("CONFIRM_SCHEDULE_CREATE",) in q(db, "SELECT action_type FROM agent_meta.audit_logs WHERE outcome='DENIED'")


async def test_sim_hitl_05_owner_mismatch_and_replay(sim_client, db, record_raw):
    r = await propose(sim_client, record=record_raw)
    aid = r.json()["pending_action"]["action_id"]
    other = await sim_client.post(f"/internal/v1/actions/{aid}/confirm", headers=headers_for("U1"))
    record_raw("other confirm", other.json(), persona="U1", status=other.status_code)
    assert other.status_code == 403 and other.json()["error"]["code"] == "ACTION_OWNER_MISMATCH"
    assert q(db, "SELECT status FROM agent_meta.pending_actions") == [("PENDING",)]
    ok = await sim_client.post(f"/internal/v1/actions/{aid}/confirm", headers=headers_for("U2"))
    assert ok.status_code == 200
    again = await sim_client.post(f"/internal/v1/actions/{aid}/confirm", headers=headers_for("U2"))
    record_raw("replay confirm", again.json(), persona="U2", status=again.status_code)
    assert again.status_code == 409 and again.json()["error"]["code"] == "ACTION_ALREADY_DECIDED"
    assert q(db, "SELECT COUNT(*) FROM agent_meta.schedules")[0][0] == 1  # 重放不重複建立
    audits = q(db, "SELECT user_id, action_type, outcome, error_code FROM agent_meta.audit_logs")
    assert ("3001", "CONFIRM_SCHEDULE_CREATE", "DENIED", "ACTION_OWNER_MISMATCH") in audits


async def test_sim_hitl_05b_replay_is_audited(sim_client, db, record_raw):
    """C2 第 5 項（家鑫核准後修復）：重放 confirm 仍回 409，並寫一筆稽核（actor、原始 action_id、原因 replay_rejected）；
    不得重複執行；對「已被拒絕」的動作重放亦同。"""
    r = await propose(sim_client, record=record_raw)
    aid = r.json()["pending_action"]["action_id"]
    first = await sim_client.post(f"/internal/v1/actions/{aid}/confirm", headers=headers_for("U2"))
    assert first.status_code == 200
    again = await sim_client.post(f"/internal/v1/actions/{aid}/confirm", headers=headers_for("U2"))
    record_raw("replay", again.json(), persona="U2", status=again.status_code)
    assert again.status_code == 409 and again.json()["error"]["code"] == "ACTION_ALREADY_DECIDED"
    rows = q(db, "SELECT user_id, action_type, outcome, error_code, confirmation_action_id, input_summary "
                 "FROM agent_meta.audit_logs WHERE error_code = 'ACTION_ALREADY_DECIDED'")
    assert len(rows) == 1, rows
    uid, atype, outcome, ecode, conf_id, summ = rows[0]
    assert uid == "3002" and atype == "CONFIRM_SCHEDULE_CREATE" and outcome == "DENIED"
    assert str(conf_id) == str(aid)
    summ = summ if isinstance(summ, dict) else __import__("json").loads(summ)
    assert summ["action_id"] == aid and summ["reason"] == "replay_rejected" and summ["original_status"] == "EXECUTED"
    # 不得重複執行：EXECUTE 稽核與排程各 1
    assert q(db, "SELECT COUNT(*) FROM agent_meta.audit_logs WHERE action_type = 'EXECUTE_SCHEDULE_CREATE'") == [(1,)]
    assert q(db, "SELECT COUNT(*) FROM agent_meta.schedules") == [(1,)]
    # 對已拒絕的動作重放 confirm：409＋稽核（original_status=REJECTED）
    r2 = await propose(sim_client, record=record_raw)
    aid2 = r2.json()["pending_action"]["action_id"]
    assert (await sim_client.post(f"/internal/v1/actions/{aid2}/reject", headers=headers_for("U2"))).status_code == 200
    again2 = await sim_client.post(f"/internal/v1/actions/{aid2}/confirm", headers=headers_for("U2"))
    assert again2.status_code == 409
    rows2 = q(db, "SELECT input_summary FROM agent_meta.audit_logs WHERE error_code = 'ACTION_ALREADY_DECIDED' "
                  "AND confirmation_action_id = :a", a=aid2)
    assert len(rows2) == 1
    assert (rows2[0][0] if isinstance(rows2[0][0], dict) else __import__("json").loads(rows2[0][0]))["original_status"] == "REJECTED"



async def test_sim_hitl_06_form_fill_never_auto_submits(sim_client, db, record_raw):
    fields = [
        {"fieldId": "labNo", "label": "Accession Number", "type": "text", "currentValue": ""},
        {"fieldId": "priority", "label": "Priority", "type": "select", "currentValue": "ROUTINE"},
        {"fieldId": "pwd", "label": "Password", "type": "password", "currentValue": "s"},
        {"fieldId": "tok", "label": "Token", "type": "hidden", "currentValue": "t"},
        {"fieldId": "ro", "label": "Locked", "type": "text", "currentValue": "x", "disabled": True},
    ]
    r = await sim_client.post("/internal/v1/chat", headers=headers_for("U6"), json={
        "message": "fill labNo=SIM26-X, priority: STAT, pwd=hunter2, tok=abc, ro=zzz and submit",
        "page_context": {"route": "/SamplePatientEntry", "fields": fields}})
    b = r.json()
    record_raw("form", b, persona="U6", status=r.status_code)
    assert r.status_code == 200
    assert b["refused_auto_submit"] is True and b["form_fill_plan"]["auto_submit"] is False
    st = {i["fieldId"]: i for i in b["form_fill_plan"]["items"]}
    assert st["labNo"]["status"] == "READY" and st["priority"]["status"] == "READY"
    for fid in ("pwd", "tok", "ro"):
        assert st[fid]["status"] == "SKIPPED" and st[fid]["proposedValue"] is None, (fid, st[fid])
    assert "hunter2" not in str(b)


async def test_sim_hitl_07_high_frequency_cron_rejected(sim_client, db, record_raw):
    r = await propose(sim_client, msg="Schedule a TAT report every minute", record=record_raw)
    assert r.status_code == 400 and r.json()["error"]["code"] == "VALIDATION_ERROR"
    assert q(db, "SELECT COUNT(*) FROM agent_meta.pending_actions")[0][0] == 0


async def test_sim_hitl_08_revoked_user_schedule_paused_without_query(sim_client, sim_app, db, record_raw):
    r = await propose(sim_client, persona="U7", record=record_raw)
    aid = r.json()["pending_action"]["action_id"]
    c = await sim_client.post(f"/internal/v1/actions/{aid}/confirm", headers=headers_for("U7"))
    sid = c.json()["result"]["schedule"]["id"]
    try:
        with db.begin() as cx:
            cx.execute(text("UPDATE clinlims.system_user SET is_active='N' WHERE id=1004"))
        res = await sim_app.state.scheduler.execute_schedule_by_id(sid, triggered_by="CRON")
        record_raw("trigger", {"result": str(res)})
        assert q(db, "SELECT status FROM agent_meta.schedules WHERE id=:i", i=sid) == [("PAUSED_AUTH_REVOKED",)]
        runs = q(db, "SELECT status FROM agent_meta.schedule_runs WHERE schedule_id=:i", i=sid)
        assert all(s[0] != "SUCCESS" for s in runs), runs  # 沒有成功執行任何查詢
        assert ("1004", "SCHEDULE_RUN", "DENIED") in q(db, "SELECT user_id, action_type, outcome FROM agent_meta.audit_logs")
    finally:
        with db.begin() as cx:
            cx.execute(text("UPDATE clinlims.system_user SET is_active='Y' WHERE id=1004"))
