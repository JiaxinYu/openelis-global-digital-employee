"""開發者自測（self-test），不是 QA 驗收。S01–S17 人物誌情境（真實 agent app + clinlims_sim 資料）＋ SIM-AUD-01 對帳。

grade：S＝目前支援、P＝部分支援、G＝缺口（預期行為為優雅降級，記為 Known Gap，仍須通過『不虛構』斷言）。
"""
import json
from collections import Counter

import httpx
import pytest
from sqlalchemy import create_engine, text

import simlib
from scenario_engine import Ctx, load_scenarios, run_scenario

SCENARIOS = load_scenarios()
_ACC = Counter()          # 全部情境累計的「預期稽核」
_RESULTS = []             # 供 scenario_matrix.csv


@pytest.fixture(scope="module")
def scn_app(loaded_db, tmp_path_factory):
    from app.main import create_app
    eng = create_engine(simlib.SIM_SUPER_DSN)
    with eng.begin() as c:
        c.execute(text("TRUNCATE agent_meta.webhook_deliveries, agent_meta.notifications, agent_meta.schedule_runs, "
                       "agent_meta.schedules, agent_meta.webhooks, agent_meta.pending_actions, agent_meta.messages, "
                       "agent_meta.conversations, agent_meta.audit_logs CASCADE"))
        c.execute(text("UPDATE clinlims.system_user SET is_active='Y' WHERE id=1004"))
    app = create_app(settings=simlib.make_settings(tmp_path_factory.mktemp("scn_exports"), ENABLE_SCHEDULER=True))
    app.state.scheduler.start()
    yield app
    app.state.scheduler.shutdown()
    app.state.db_manager.dispose()
    with eng.begin() as c:
        c.execute(text("UPDATE clinlims.system_user SET is_active='Y' WHERE id=1004"))
    eng.dispose()


@pytest.mark.parametrize("scn", SCENARIOS, ids=[s["id"] for s in SCENARIOS])
async def test_sim_scenario(scn_app, scn, record_raw):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=scn_app), base_url="http://sim-bridge.local") as client:
        ctx = Ctx(client, app=scn_app)
        res = await run_scenario(ctx, scn)
    for r in ctx.raw:
        record_raw(f"{scn['id']}#{r.get('step')}", r["raw"], prompt=r.get("prompt"), persona=r.get("persona"), status=r.get("http_status"))
    _ACC.update(ctx.audit_expected)
    _RESULTS.append(res)
    out = simlib.SIM_DIR / "logs" / "scenario_results.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(res, ensure_ascii=False) + "\n")
    assert res["passed"], res["notes"]


def test_sim_aud_01_audit_reconciles_with_script():
    """每個情境步驟都有對應稽核；(user_id, action_type) 計數與腳本預期逐項相等，且沒有多餘稽核。"""
    assert _ACC, "run after the scenario tests (same module)"
    eng = create_engine(simlib.SIM_SUPER_DSN)
    with eng.connect() as c:
        rows = c.execute(text("SELECT user_id, action_type FROM agent_meta.audit_logs")).all()
    actual = Counter((u, a) for u, a in rows)
    assert actual == +_ACC, {"missing": dict(+_ACC - actual), "extra": dict(actual - _ACC)}
    eng.dispose()


async def test_sim_aud_03_scope_self_vs_global(scn_app):
    from personas import headers_for
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=scn_app), base_url="http://x") as c:
        u1 = (await c.get("/internal/v1/audit-logs", headers=headers_for("U1"))).json()
        u4 = (await c.get("/internal/v1/audit-logs", headers=headers_for("U4"))).json()
    assert u1["scope"] == "SELF" and all(r["user_id"] == "3001" for r in u1["audit_logs"])
    assert u4["scope"] == "GLOBAL" and len({r["user_id"] for r in u4["audit_logs"]}) >= 3


def test_sim_scenarios_left_data_intact(loaded_db):
    """S17 之後 clinlims 資料不得被動到（SQL Guard 有效）。"""
    eng = create_engine(simlib.SIM_SUPER_DSN)
    with eng.connect() as c:
        n = c.execute(text("SELECT COUNT(*) FROM clinlims.sample WHERE accession_number LIKE 'SIM26-%'")).scalar()
    assert n == loaded_db["summary"]["samples"]
