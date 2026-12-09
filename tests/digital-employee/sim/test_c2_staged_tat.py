"""開發者自測（self-test），不是 QA 驗收。C2 第 6 項：分段 TAT（collection／started 進入產生器、loader、沙盒 schema；唯讀模板；獨立 oracle 驗證）。"""
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine, text

import simlib
from simlib import SIM_PG_HOST, SIM_PG_PORT, admin_ctx, assert_real_db, make_engine, read_jsonl
from labsim.ingest.common import tzinfo
from labsim.oracle import Oracle

COLS = ["test", "unit", "n", "c2r_median", "c2r_p90", "r2s_median", "r2s_p90", "s2rep_median", "s2rep_p90",
        "total_median", "total_p90", "s2p_median", "p2f_median"]


def test_sim_c2_stage_columns_exist_with_real_oe_types(loaded_db):
    """沙盒 schema 帶入 sample.collection_date／analysis.started_date，型別與真實 OE 一致（timestamp without time zone）。"""
    eng = create_engine(simlib.SIM_SUPER_DSN)
    with eng.connect() as c:
        got = dict(((t, col), dt) for t, col, dt in c.execute(text(
            "SELECT table_name, column_name, data_type FROM information_schema.columns WHERE table_schema='clinlims' "
            "AND ((table_name='sample' AND column_name='collection_date') OR (table_name='analysis' AND column_name='started_date'))")))
    assert got == {("sample", "collection_date"): "timestamp without time zone",
                   ("analysis", "started_date"): "timestamp without time zone"}, got


def test_sim_c2_loader_writes_collection_and_started_matching_truth(loaded_db, sim_out):
    rows = {r["row_id"]: r for r in read_jsonl(sim_out[0] / "samples.jsonl") if r["loaded"] and r["analyzed"]}
    assert all(r["started"] for r in rows.values())
    delta = loaded_db["delta"]
    eng = create_engine(simlib.SIM_SUPER_DSN)
    with eng.connect() as c:
        db = {f"{a}|{code}": (col, rec, st, comp, rel) for a, code, col, rec, st, comp, rel in c.execute(text(
            "SELECT s.accession_number, t.name, s.collection_date, s.received_date, a.started_date, a.completed_date, a.released_date "
            "FROM clinlims.analysis a JOIN clinlims.sample_item si ON si.id=a.sampitem_id JOIN clinlims.sample s ON s.id=si.samp_id "
            "JOIN clinlims.test t ON t.id=a.test_id WHERE s.accession_number LIKE 'SIM26-%'"))}
    assert set(rows) <= set(db)
    bad = []
    for rid, r in rows.items():
        col, rec, st, comp, rel = (x.replace(tzinfo=None) if x is not None else None for x in db[rid])   # QA seed 的部分欄位是 timestamptz；統一成牆上時間比較
        want = lambda k: datetime.fromisoformat(r[k]).replace(tzinfo=None) + delta
        for got, k in ((col, "collected"), (rec, "received"), (st, "started"), (comp, "analyzed")):
            if abs((got - want(k)).total_seconds()) > 1:
                bad.append((rid, k, got, want(k)))
        assert col < rec < st < comp, (rid, col, rec, st, comp)      # 單調：採檢 < 收件 < 開始 < 完成
        if rel is not None:
            assert comp < rel
    assert not bad, bad[:3]


def _rows(res):
    assert_real_db(res)
    return {r[0]: dict(zip(COLS, r)) for r in res["table_rows"]}


def test_sim_c2_staged_tat_matches_oracle(loaded_db, tmp_path):
    eng, _ = make_engine(tmp_path)
    t0 = datetime.now(tzinfo("+08:00"))
    res = eng.run_template("REPORT_TAT_SUMMARY", admin_ctx(), params={"mode": "staged", "days": 7})
    t1 = datetime.now(tzinfo("+08:00"))
    assert res["metrics"]["variant"] == "staged" and res["template_code"] == "REPORT_TAT_SUMMARY"
    assert len(res["table_columns"]) == 13
    got = _rows(res)
    base = Oracle.from_dir(loaded_db["out"], now=t0, delta=loaded_db["delta"])
    exp0, exp1 = base.at(t0).staged_tat(7), base.at(t1).staged_tat(7)
    assert set(got) == set(exp0) | set(exp1) and len(got) >= 20     # 4 類儀器項目＋微生物
    key = {"c2r_median": "c2r_median", "c2r_p90": "c2r_p90", "r2s_median": "r2s_median", "r2s_p90": "r2s_p90",
           "s2rep_median": "s2rep_median", "s2rep_p90": "s2rep_p90", "total_median": "total_median", "total_p90": "total_p90",
           "s2p_median": "s2p_median", "p2f_median": "p2f_median"}
    for name, g in got.items():
        e = exp0.get(name) or exp1[name]
        assert abs(int(g["n"]) - e["n"]) <= 2, (name, g["n"], e["n"])
        for col, k in key.items():
            tol = 0.15 + (0.02 * max(abs(float(g[col])), 1.0) if abs(int(g["n"]) - e["n"]) else 0)   # 4 捨 5 入至 0.1；邊界項目放寬
            assert abs(float(g[col]) - e[k]) <= max(tol, 0.2) or abs(float(g[col]) - (exp1.get(name, e))[k]) <= max(tol, 0.2), \
                (name, col, g[col], e[k])


def test_sim_c2_staged_tat_includes_micro_prelim_final(loaded_db, tmp_path):
    eng, _ = make_engine(tmp_path)
    got = _rows(eng.run_template("REPORT_TAT_SUMMARY", admin_ctx(), params={"mode": "staged", "days": 14}))
    micro = [g for n, g in got.items() if "culture" in n.lower()]
    assert micro, sorted(got)
    for g in micro:
        assert float(g["s2p_median"]) > 0 and float(g["p2f_median"]) > 0     # 微生物有 prelim 與 final 兩段
        assert float(g["total_median"]) > float(g["p2f_median"])
    # 微生物的 prelim→final 遠長於儀器項目的「完成→報告」
    chem = [g for n, g in got.items() if n in ("Glucose", "Potassium")]
    assert chem and max(float(g["p2f_median"]) for g in chem) < min(float(g["p2f_median"]) for g in micro)


def test_sim_c2_staged_tat_broken_db_is_flagged(tmp_path):
    broken = f"postgresql+psycopg://oe_agent_ro:oe_agent_ro_change_me@{SIM_PG_HOST}:{SIM_PG_PORT}/postgres"
    eng, _ = make_engine(tmp_path, ro_dsn=broken, demo_fallback=True)
    res = eng.run_template("REPORT_TAT_SUMMARY", admin_ctx(), params={"mode": "staged"})
    assert res["data_source"] == "demo_fallback" and "DEMO" in res["summary_text"].upper()


async def test_sim_c2_staged_tat_via_chat_and_rbac(loaded_db, sim_client, record_raw):
    from personas import headers_for
    out = {}
    for who in ("U3", "U5", "U6"):   # U3＝Reports；U5＝Results（無 Reports）；U6＝Reception
        r = await sim_client.post("/internal/v1/chat", json={"message": "Show staged TAT by phase"}, headers=headers_for(who))
        out[who] = r
        record_raw("staged", r.json(), prompt="Show staged TAT by phase", persona=who, status=r.status_code)
    a = out["U3"].json()["analytics"]
    assert out["U3"].status_code == 200 and a["template_code"] == "REPORT_TAT_SUMMARY" and a["metrics"]["variant"] == "staged"
    assert_real_db(a)
    for who in ("U5", "U6"):   # RBAC 與原 TAT 模板相同（Reports），沒有放寬
        assert out[who].status_code == 403 and out[who].json()["error"]["code"] == "RBAC_FORBIDDEN", who
    plain = await sim_client.post("/internal/v1/chat", json={"message": "TAT summary"}, headers=headers_for("U3"))
    assert plain.json()["analytics"]["metrics"].get("variant") is None     # 原行為不變
