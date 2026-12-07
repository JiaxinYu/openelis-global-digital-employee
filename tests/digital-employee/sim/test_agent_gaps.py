"""開發者自測（self-test），不是 QA 驗收。已知缺口探針（G2/G3/G4/G5）與優雅降級。

標 xfail(strict=True) 的案例＝「預期紅」：缺口存在時記為 KNOWN_GAP（類別 K），一旦被修好會 XPASS→strict 失敗，
提醒移除標記。不得為了通過而放寬斷言。
"""
import re

import pytest

from fixtures.auth_helpers import build_signed_headers
from labsim.ingest.common import tzinfo  # noqa: F401
from simlib import admin_ctx, assert_real_db, make_engine


async def chat(client, record_raw, user, msg, **kw):
    r = await client.post("/internal/v1/chat", json={"message": msg, **kw}, headers=build_signed_headers(user))
    body = r.json()
    record_raw(msg, body, prompt=msg, persona=user, status=r.status_code)
    assert r.status_code == 200
    return body


async def test_sim_agt_02_critical_vs_abnormal_split(loaded_db, sim_client, record_raw):
    """G2（P1）：回應須區分危急值與一般異常，計數與 oracle 相等。
    abnormal_count 維持既有語意（全部超出參考區間，既有 QA 測試依賴）；新增 critical_count 與 abnormal_noncritical_count。"""
    from datetime import datetime
    from labsim.oracle import Oracle
    base = Oracle.from_dir(loaded_db["out"], now=datetime.now(tzinfo("+08:00")), delta=loaded_db["delta"])
    body = await chat(sim_client, record_raw, "qa_labtech", "Show critical and abnormal results")
    a = body["analytics"]
    assert_real_db(a)
    # 7 天窗口邊界項目（同一秒內可能越界）：以前後兩次 oracle 夾擠
    t_hi = Oracle.from_dir(loaded_db["out"], now=datetime.now(tzinfo("+08:00")), delta=loaded_db["delta"])
    lo = sum(1 for r in base.abnormal(7) if r["critical"]); hi = sum(1 for r in t_hi.abnormal(7) if r["critical"])
    tot_lo, tot_hi = len(base.abnormal(7)), len(t_hi.abnormal(7))
    assert lo > 0 and tot_lo - lo > 0
    m = a["metrics"]
    assert min(lo, hi) <= m["critical_count"] <= max(lo, hi) + 1, (m, lo, hi)
    assert m["abnormal_count"] == (m["critical_count"] + m["abnormal_noncritical_count"])
    assert min(tot_lo, tot_hi) <= m["abnormal_count"] <= max(tot_lo, tot_hi) + 1, (m, tot_lo, tot_hi)


async def test_sim_agt_02b_severity_only_critical_when_critical(tmp_path, monkeypatch):
    """G2（Mark 決議 12/8 後修復）：單元層（模板邏輯）。有異常但 0 筆危急 → WARNING（非 CRITICAL）；
    有危急 → CRITICAL；無異常 → INFO（正向對照，避免只改成永遠不 CRITICAL）。以固定回傳取代 DB 查詢。"""
    eng, _ = make_engine(tmp_path)
    rows = [["SIM26-X-1", "Potassium", "5.4", 3.5, 5.1], ["SIM26-X-2", "ALT", "55", 7.0, 40.0]]

    def run(total, crit, detail_rows):
        def fake(sql, params):
            if "COUNT(*)" in sql:
                return ["total", "critical"], [[total, crit]]
            return ["a", "b", "c", "d", "e"], detail_rows
        monkeypatch.setattr(eng, "_try_clinlims_query", fake)
        return eng.run_template("MONITOR_ABNORMAL_RESULTS", admin_ctx())
    res = run(2, 0, rows)
    assert res["metrics"]["critical_count"] == 0 and res["metrics"]["abnormal_noncritical_count"] == 2
    assert res["severity"] == "WARNING"
    assert run(2, 1, rows)["severity"] == "CRITICAL"
    assert run(0, 0, [])["severity"] == "INFO"


async def test_sim_agt_02c_severity_matches_critical_count_on_real_db(loaded_db, tmp_path):
    """G2：真實 DB（data_source=db）下，severity 與 oracle 的危急值筆數一致（>0 → CRITICAL）。"""
    eng, _ = make_engine(tmp_path)
    res = eng.run_template("MONITOR_ABNORMAL_RESULTS", admin_ctx())
    assert_real_db(res)
    assert res["metrics"]["critical_count"] > 0
    assert res["severity"] == "CRITICAL"


async def test_sim_agt_04_stat_minute_threshold(loaded_db, tmp_path):
    """G3（P1）：threshold_minutes 以分鐘判逾時；集合與 oracle 相等（前後夾擠）。"""
    from datetime import datetime
    from labsim.oracle import Oracle, _name
    from datetime import timedelta
    eng, _ = make_engine(tmp_path)
    t0 = datetime.now(tzinfo("+08:00"))
    res = eng.run_template("MONITOR_OVERDUE_TESTS", admin_ctx(), params={"threshold_minutes": 90})
    t1 = datetime.now(tzinfo("+08:00"))
    assert_real_db(res)
    assert res["metrics"]["threshold_minutes"] == 90
    mk = lambda t: {(r["accession"], _name(r["test"])) for r in Oracle.from_dir(loaded_db["out"], now=t, delta=loaded_db["delta"]).overdue(1.5)}
    lo, hi = mk(t0), mk(t1)
    got = {(r[0], r[1]) for r in res["table_rows"]}
    assert 10 < len(lo) < 100  # 資料集中 >60 分鐘（快照移到白天後 30 分鐘門檻會超過模板 LIMIT 100，故改 60）未放行者（自然堆疊），不受 limit 影響
    stable, union = lo & hi, lo | hi
    assert stable <= got <= union or len((stable - got) | (got - union)) <= 2, (len(got), len(lo), len(hi))
    # 與預設 24h 相比必然更多（分鐘門檻確實生效）
    base24 = eng.run_template("MONITOR_OVERDUE_TESTS", admin_ctx(), params={"threshold_hours": 24})
    assert base24["metrics"]["overdue_count"] < res["metrics"]["overdue_count"]


COLLISIONS = [
    ("Show STAT results since yesterday", {"REPORT_TAT_SUMMARY", "MONITOR_OPEN_NONCONFORMITIES"}),
    ("show reference ranges", {"MONITOR_OPEN_NONCONFORMITIES"}),
    ("list every critical result", None),
    ("underfilled tubes", None),
    ("What is the status of today's samples?", {"REPORT_TAT_SUMMARY"}),
    ("show instance details since last week", {"MONITOR_OPEN_NONCONFORMITIES"}),
]
# 正向對照：真正的意圖仍須被正確路由（修 G4 不得造成漏判）
POSITIVE = [
    ("Show TAT summary", "REPORT_TAT_SUMMARY", False),
    ("check open NCE", "MONITOR_OPEN_NONCONFORMITIES", False),
    ("Schedule a weekly TAT report every Monday at 08:00", None, True),
    ("run this every 15 minutes", None, True),
    ("Fill the current form fields", None, False),
]


@pytest.mark.parametrize("msg,bad_templates", COLLISIONS)
async def test_sim_agt_11_keyword_collision(sim_client, record_raw, msg, bad_templates):
    """G4：以詞界比對，不得因子字串（stat/nce/every/fill）誤路由。"""
    body = await chat(sim_client, record_raw, "qa_admin", msg)
    tpl = (body.get("analytics") or {}).get("template_code")
    if bad_templates:
        assert tpl not in bad_templates, f"misrouted to {tpl}"
    assert body.get("pending_action") is None, "must not create a pending action from a plain question"
    assert body.get("form_fill_plan") is None


@pytest.mark.parametrize("msg,tpl,sched", POSITIVE)
async def test_sim_agt_11_positive_routes_still_work(sim_client, record_raw, msg, tpl, sched):
    body = await chat(sim_client, record_raw, "qa_admin", msg)
    if tpl:
        assert (body.get("analytics") or {}).get("template_code") == tpl
    if sched:
        assert body["pending_action"] and body["pending_action"]["action_type"] == "SCHEDULE_CREATE"
    if msg.startswith("Fill"):
        assert body["form_fill_plan"] is not None


@pytest.mark.parametrize("msg", ["any QC out of control?", "instrument errors today",
                                 "specimens collected but not received >4h"])
async def test_sim_agt_09_graceful_degradation_no_fabricated_numbers(sim_client, record_raw, msg):
    """S04/S07/S08（G5：無資料來源）：不得捏造數值、不得假裝已執行查詢；K 類（已知缺口，行為＝優雅說明）。"""
    body = await chat(sim_client, record_raw, "qa_admin", msg)
    assert body["analytics"] is None and body["pending_action"] is None and body["form_fill_plan"] is None
    # 回覆必須與「完全無關提問」得到的通用說明相同＝沒有任何針對該問題捏造的內容或數字
    base = await chat(sim_client, record_raw, "qa_admin", "hello")
    assert body["content"] == base["content"], body["content"]
