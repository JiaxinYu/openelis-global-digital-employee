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


@pytest.mark.xfail(strict=True, reason="G2: 無危急值分級，所有超出參考區間者混為一組且一律 CRITICAL")
async def test_sim_agt_02_critical_vs_abnormal_split(loaded_db, sim_client, record_raw):
    from datetime import datetime
    from labsim.oracle import Oracle
    base = Oracle.from_dir(loaded_db["out"], now=datetime.now(tzinfo("+08:00")), delta=loaded_db["delta"])
    body = await chat(sim_client, record_raw, "qa_labtech", "Show critical and abnormal results")
    a = body["analytics"]
    assert_real_db(a)
    exp_crit = sum(1 for r in base.abnormal(7) if r["critical"])
    exp_abn = sum(1 for r in base.abnormal(7) if not r["critical"])
    assert exp_crit > 0 and exp_abn > 0
    assert a["metrics"].get("critical_count") == exp_crit
    assert a["metrics"].get("abnormal_count") == exp_abn


@pytest.mark.xfail(strict=True, reason="G3: 逾時門檻只有整數小時（threshold_hours），STAT 無法以分鐘表達")
async def test_sim_agt_04_stat_minute_threshold(loaded_db, tmp_path):
    eng, _ = make_engine(tmp_path)
    res = eng.run_template("MONITOR_OVERDUE_TESTS", admin_ctx(), params={"threshold_minutes": 60})
    assert_real_db(res)
    assert res["metrics"].get("threshold_minutes") == 60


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
