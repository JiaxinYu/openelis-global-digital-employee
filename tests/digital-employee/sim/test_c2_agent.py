"""開發者自測（self-test），不是 QA 驗收。C2 第 2 項：表單預填 priority 的詞界比對、STAT 結果查詢的明確降級說明。"""
import pytest

from test_agent_more import chat  # 同目錄既有 helper（簽章 header＋記錄原始輸出）

PAGE = {"route": "/SamplePatientEntry", "fields": [
    {"fieldId": "labNo", "label": "Accession Number", "type": "text", "currentValue": ""},
    {"fieldId": "priority", "label": "Priority", "type": "select", "currentValue": "ROUTINE"}]}


async def _priority(sim_client, record_raw, msg):
    from personas import headers_for
    r = await sim_client.post("/internal/v1/chat", json={"message": msg, "page_context": PAGE}, headers=headers_for("U6"))
    b = r.json()
    record_raw(msg, b, prompt=msg, persona="U6", status=r.status_code)
    assert r.status_code == 200, b
    plan = b.get("form_fill_plan") or {}
    items = {i["fieldId"]: i for i in plan.get("items", [])}
    assert "priority" in items, b
    assert plan.get("auto_submit") is False
    return items["priority"].get("proposedValue")


@pytest.mark.parametrize("msg", ["fill the form: update status of this order", "fill the form and show statistics for this patient",
                                 "fill the form, check the status of order"])
async def test_sim_agt_16_priority_not_stat_for_substrings(sim_client, record_raw, msg):
    assert await _priority(sim_client, record_raw, msg) != "STAT", msg


@pytest.mark.parametrize("msg", ["fill the form for a STAT order", "fill the form, stat please", "fill the form: urgent order"])
async def test_sim_agt_16_priority_stat_for_real_stat(sim_client, record_raw, msg):
    assert await _priority(sim_client, record_raw, msg) == "STAT", msg


async def test_sim_agt_17_stat_results_query_is_clearly_unsupported(sim_client, record_raw):
    """'Show STAT results since yesterday'：不誤路由、不虛構；回覆明確說明不支援 STAT 篩選並列出可用選項。"""
    b = (await chat(sim_client, record_raw, "U1", "Show STAT results since yesterday"))[1]
    assert not b.get("analytics") and not b.get("pending_action") and not b.get("form_fill_plan")
    c = b["content"]
    assert "not supported" in c and "STAT" in c
    assert all(x in c for x in ("TAT", "overdue", "abnormal"))   # 可用選項
