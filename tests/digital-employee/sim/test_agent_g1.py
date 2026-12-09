"""開發者自測（self-test），不是 QA 驗收。G1：模板查詢失敗時不得靜默回傳寫死 demo 資料（SIM-AGT-08）。

這些測試走「真實 DB」：RO 連線指向 clinlims_sim（空庫）時必須標 data_source=db；
RO 連線指向沒有 clinlims schema 的庫（postgres）或無引擎時，必須標 data_source=demo_fallback 並在摘要中明示。
任何其他測試不得在 data_source != "db" 的情況下通過（見 simlib.assert_real_db）。
"""
import pytest

from simlib import SIM_PG_HOST, SIM_PG_PORT, admin_ctx, make_engine

TEMPLATES = ["REPORT_LAB_VOLUME", "REPORT_TAT_SUMMARY", "REPORT_PENDING_VALIDATION", "MONITOR_OVERDUE_TESTS",
             "MONITOR_ABNORMAL_RESULTS", "MONITOR_OPEN_NONCONFORMITIES"]
DEMO_MARKERS = ["OE-2026-00412", "OE-2026-00501", "NCE-2026-014", "HIV Viral Load", "Hematology"]


@pytest.mark.parametrize("tpl", TEMPLATES)
def test_sim_agt_08_broken_ro_is_flagged_not_silent(tmp_path, tpl):
    broken = f"postgresql+psycopg://oe_agent_ro:oe_agent_ro_change_me@{SIM_PG_HOST}:{SIM_PG_PORT}/postgres"
    eng, _ = make_engine(tmp_path, ro_dsn=broken, demo_fallback=True)
    res = eng.run_template(tpl, admin_ctx())
    assert res["data_source"] == "demo_fallback", "silent demo fallback must be explicitly marked"
    assert res["metrics"]["data_source"] == "demo_fallback"
    assert "DEMO" in res["summary_text"].upper()  # 使用者可見的明確警示


@pytest.mark.parametrize("tpl", TEMPLATES)
def test_sim_agt_08_no_engine_is_flagged(tmp_path, tpl):
    eng, _ = make_engine(tmp_path)
    eng.clinlims_ro_engine = None
    res = eng.run_template(tpl, admin_ctx())
    assert res["data_source"] == "demo_fallback"


@pytest.mark.parametrize("tpl", TEMPLATES)
def test_sim_agt_08_real_db_is_marked_db_and_has_no_demo_rows(tmp_path, tpl):
    eng, _ = make_engine(tmp_path)  # clinlims_sim（本檔不載入資料）
    res = eng.run_template(tpl, admin_ctx())
    assert res["data_source"] == "db"
    assert res["metrics"]["data_source"] == "db"
    assert "DEMO" not in res["summary_text"].upper()
    flat = str(res["table_rows"])
    for m in DEMO_MARKERS[:4]:
        assert m not in flat


@pytest.mark.parametrize("tpl", TEMPLATES)
def test_m3_broken_ro_fails_closed_by_default(tmp_path, tpl):
    """M3: a failing scoped query on a real engine must NOT fabricate demo rows unless DE_DEMO_FALLBACK=true."""
    from app.core.errors import AgentError
    broken = f"postgresql+psycopg://oe_agent_ro:oe_agent_ro_change_me@{SIM_PG_HOST}:{SIM_PG_PORT}/postgres"
    eng, _ = make_engine(tmp_path, ro_dsn=broken)
    with pytest.raises(AgentError) as ei:
        eng.run_template(tpl, admin_ctx())
    assert ei.value.code == "DATA_UNAVAILABLE"
