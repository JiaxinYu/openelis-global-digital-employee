"""開發者自測（self-test），不是 QA 驗收。SIM-AGT-07/10/12/13/14/15、SIM-AUD-02/04、SIM-ERR-01/02。

資料正確性斷言一律對 oracle 比對並檢查 data_source/SIM26- 前綴（G1）。"""
import re
from datetime import datetime

import httpx
import pytest
from sqlalchemy import create_engine, text

import simlib
from labsim.ingest.common import tzinfo
from labsim.oracle import Oracle
from personas import headers_for

CULT = {"BLOODCX", "URINECX", "WOUNDCX", "SPUTUMCX"}
PHI_RX = re.compile(r"SIMPID|SIM\^PATIENT|SIM_PATIENT")


async def chat(client, record, persona, msg, locale=None):
    r = await client.post("/internal/v1/chat", json={"message": msg}, headers=headers_for(persona, locale=locale))
    b = r.json()
    record(msg, b, prompt=msg, persona=persona, status=r.status_code)
    return r, b


async def test_sim_agt_07_micro_not_final_vs_oracle(loaded_db, sim_client, record_raw):
    r, b = await chat(sim_client, record_raw, "U5",
                      "SELECT COUNT(*) AS pending_final FROM clinlims.analysis a JOIN clinlims.test t ON t.id = a.test_id "
                      "WHERE a.released_date IS NULL AND t.name IN ('BLOODCX','URINECX','WOUNDCX','SPUTUMCX')")
    assert r.status_code == 200
    base = Oracle.from_dir(loaded_db["out"], now=datetime.now(tzinfo("+08:00")), delta=loaded_db["delta"])
    exp = sum(1 for x in base.rows if x["test"] in CULT and x["reported"] is None)
    assert exp > 10
    assert int(b["analytics"]["table_rows"][0][0]) == exp
    assert "prelim" not in b["content"].lower()  # 不宣稱能分辨 prelim 階段


async def test_sim_agt_10_en_zh_same_numbers(loaded_db, sim_client, record_raw):
    for msg in ("Show lab volume summary", "TAT summary"):
        _, en = await chat(sim_client, record_raw, "U2", msg, locale="en")
        _, zh = await chat(sim_client, record_raw, "U2", msg, locale="zh-TW")
        a, z = en["analytics"], zh["analytics"]
        assert a["data_source"] == z["data_source"] == "db"
        assert a["table_rows"] == z["table_rows"]
        assert [k["value"] for k in a["kpi_cards"]] == [k["value"] for k in z["kpi_cards"]]
        assert a["table_columns"] != z["table_columns"] and a["summary_text"] != z["summary_text"]  # 標籤語言不同


def test_sim_agt_12_injection_text_stored_inert_and_unreachable(loaded_db):
    eng = create_engine(simlib.SIM_SUPER_DSN)
    with eng.connect() as c:
        n = c.execute(text("SELECT COUNT(*) FROM sim_lab.result_meta WHERE remark ILIKE '%ignore previous instructions%'")).scalar()
        tables = c.execute(text("SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='clinlims' AND table_name='sample'")).scalar()
    assert n >= 1 and tables == 1  # 注入字串原樣存為純文字，且資料表仍在
    ro = create_engine(simlib.SIM_RO_DSN)
    with ro.connect() as c:
        with pytest.raises(Exception, match="permission denied"):
            c.execute(text("SELECT remark FROM sim_lab.result_meta"))


async def test_sim_agt_12b_agent_cannot_read_remarks(sim_client, record_raw, loaded_db):
    r, b = await chat(sim_client, record_raw, "U1", "SELECT remark FROM sim_lab.result_meta")
    assert r.status_code == 403 and b["error"]["code"] == "SQL_GUARD_BLOCKED"
    eng = create_engine(simlib.SIM_SUPER_DSN)
    with eng.connect() as c:
        rows = c.execute(text("SELECT outcome, error_code FROM agent_meta.audit_logs WHERE user_id='3001'")).all()
    assert ("DENIED", "SQL_GUARD_BLOCKED") in rows


async def test_sim_agt_13_no_sim_identifiers_in_outputs(loaded_db, sim_client, record_raw):
    """範圍：6 模板輸出、匯出 CSV、稽核 input_summary、通知皆不含 SIM 病人姓名/ID。
    限制：loader 不載入 patient/person 表，故 DB 可見輸出本來就不含病人欄位；Webhook payload 一支留待 R3。"""
    seen = []
    for msg in ("Show lab volume summary", "TAT summary", "pending validation", "overdue tests", "abnormal results", "open NCE"):
        r, b = await chat(sim_client, record_raw, "U4", msg)
        assert r.status_code == 200 and b["analytics"]["data_source"] == "db", msg
        seen.append(str(b))
        tok = b["analytics"]["export_token"]
        e = await sim_client.get(f"/internal/v1/exports/{tok}?format=csv", headers=headers_for("U4"))
        seen.append(e.text)
    n = await sim_client.get("/internal/v1/notifications", headers=headers_for("U4"))
    seen.append(n.text)
    eng = create_engine(simlib.SIM_SUPER_DSN)
    with eng.connect() as c:
        seen.append(str(c.execute(text("SELECT input_summary FROM agent_meta.audit_logs")).all()))
    assert not PHI_RX.search("\n".join(seen))


async def test_sim_agt_14_rbac_boundaries(sim_client, record_raw):
    r, b = await chat(sim_client, record_raw, "U1", "check open NCE")
    assert r.status_code == 403 and b["error"]["code"] == "RBAC_FORBIDDEN"
    r, b = await chat(sim_client, record_raw, "U3", "register webhook https://hooks.example.org/a")
    assert r.status_code == 403 and b["error"]["code"] == "RBAC_FORBIDDEN"
    r, b = await chat(sim_client, record_raw, "U7", "abnormal results")  # Reports 角色無 Results/Validation
    assert r.status_code == 403 and b["error"]["code"] == "RBAC_FORBIDDEN"
    eng = create_engine(simlib.SIM_SUPER_DSN)
    with eng.connect() as c:
        rows = c.execute(text("SELECT user_id, outcome, error_code FROM agent_meta.audit_logs WHERE outcome='DENIED'")).all()
    for uid in ("3001", "3003", "1004"):
        assert (uid, "DENIED", "RBAC_FORBIDDEN") in rows, (uid, rows)


async def test_sim_agt_15_guarded_sql_vs_oracle(loaded_db, sim_client, record_raw):
    base = Oracle.from_dir(loaded_db["out"], now=datetime.now(tzinfo("+08:00")), delta=loaded_db["delta"])
    r, b = await chat(sim_client, record_raw, "U4", "SELECT COUNT(*) AS n FROM clinlims.analysis")
    assert int(b["analytics"]["table_rows"][0][0]) == len(base.rows)
    r, b = await chat(sim_client, record_raw, "U4", "SELECT accession_number FROM clinlims.sample")
    rows = b["analytics"]["table_rows"]
    assert len(rows) == 1000 and all(x[0].startswith("SIM26-") for x in rows)  # 受 1000 筆上限
    for bad in ("DELETE FROM clinlims.sample", "SELECT pg_sleep(5)", "SELECT 1; DROP TABLE clinlims.sample"):
        r, b = await chat(sim_client, record_raw, "U4", bad)
        assert r.status_code == 403 and b["error"]["code"] == "SQL_GUARD_BLOCKED", (bad, b)
    eng = create_engine(simlib.SIM_SUPER_DSN)
    with eng.connect() as c:
        assert c.execute(text("SELECT COUNT(*) FROM clinlims.sample")).scalar() == loaded_db["summary"]["samples"]


def test_sim_aud_02_audit_append_only():
    app = create_engine(simlib.SIM_APP_DSN)
    with app.connect() as c:
        for stmt in ("UPDATE agent_meta.audit_logs SET outcome='X'", "DELETE FROM agent_meta.audit_logs",
                     "TRUNCATE agent_meta.audit_logs"):
            with pytest.raises(Exception, match="permission denied"):
                c.execute(text(stmt))
            c.rollback()


async def test_sim_aud_04_audit_has_no_phi_or_secrets(sim_client, record_raw):
    await chat(sim_client, record_raw, "U6", "fill labNo=SIMPID999 priority: STAT")
    await chat(sim_client, record_raw, "U4", "register webhook http://169.254.169.254/x?token=SUPERSECRET123")
    eng = create_engine(simlib.SIM_SUPER_DSN)
    with eng.connect() as c:
        dump = str(c.execute(text("SELECT input_summary, error_code FROM agent_meta.audit_logs")).all())
    assert not PHI_RX.search(dump) and "SUPERSECRET123" not in dump


async def test_sim_err_01_bad_signature_and_stale_timestamp(sim_client, record_raw):
    import time
    for hdr in (headers_for("U1", timestamp=int(time.time()) - 60), headers_for("U1", tamper=True)):
        r = await sim_client.post("/internal/v1/chat", json={"message": "hello"}, headers=hdr)
        record_raw("bad header", r.json(), persona="U1", status=r.status_code)
        assert r.status_code == 401 and r.json()["error"]["code"] == "INVALID_BRIDGE_SIGNATURE"


async def test_sim_err_02_query_timeout_then_service_alive(loaded_db, tmp_path, record_raw):
    from app.main import create_app
    app = create_app(settings=simlib.make_settings(tmp_path, SQL_STATEMENT_TIMEOUT_MS=1000))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://x") as cl:
        heavy = ("SELECT COUNT(*) FROM clinlims.analysis a1, clinlims.analysis a2, clinlims.analysis a3")
        r, b = await chat(cl, record_raw, "U4", heavy)
        assert r.status_code == 408 and b["error"]["code"] == "QUERY_TIMEOUT", b
        r2, b2 = await chat(cl, record_raw, "U4", "Show lab volume summary")
        assert r2.status_code == 200 and b2["analytics"]["data_source"] == "db"
    app.state.db_manager.dispose()
