"""Round 2 & 3 QA suite: tests every default Digital MT quick action + edge cases + HITL invariants."""
from __future__ import annotations

import asyncio
import sys

from app.api.orchestrator import AgentOrchestrator, AgentUserContext
from app.core.config import get_settings
from app.llm.intent_fallback import append_proactive_options, fallback_tool_route

CTX_HOME = {
    "route": "/",
    "fields": [
        {"type": "select", "label": "選擇區域設定", "fieldId": "selector", "disabled": False, "readOnly": False, "currentValue": "zh-TW"},
    ],
}

CTX_VALIDATION = {
    "route": "/validation",
    "fields": [
        {"type": "select", "label": "選擇區域設定", "fieldId": "selector", "disabled": False, "readOnly": False, "currentValue": "zh-TW"},
        {"type": "search", "label": "檢體編號", "fieldId": "validationSearch", "disabled": False, "readOnly": False, "currentValue": ""},
        {"type": "text", "label": "科別", "fieldId": "validationLabUnit", "disabled": False, "readOnly": False, "currentValue": ""},
        {"type": "text", "label": "來源", "fieldId": "validationFromDate", "disabled": False, "readOnly": False, "currentValue": ""},
        {"type": "text", "label": "到", "fieldId": "validationToDate", "disabled": False, "readOnly": False, "currentValue": ""},
        {"type": "select", "label": "Page of 1 page", "fieldId": "cds-pagination-select-id-27-right", "disabled": False, "readOnly": False, "currentValue": "1"},
    ],
}


def test_sanitize_form_fill_blocks_selector_and_empty() -> None:
    raw = [
        {"fieldId": "selector", "label": "選擇區域設定", "currentValue": "zh-TW", "proposedValue": "", "status": "READY"},
        {"fieldId": "cds-pagination-select-id-27-right", "label": "Page of 1 page", "currentValue": "1", "proposedValue": "2", "status": "READY"},
        {"fieldId": "validationSearch", "label": "檢體編號", "currentValue": "", "proposedValue": "", "status": "READY"},
        {"fieldId": "validationLabUnit", "label": "科別", "currentValue": "", "proposedValue": "Microbiology", "status": "READY"},
    ]
    cleaned = AgentOrchestrator._sanitize_form_fill_items(raw)
    fids = {i["fieldId"]: i for i in cleaned}
    assert "selector" not in fids, "selector must be stripped completely"
    assert "cds-pagination-select-id-27-right" not in fids, "pagination must be stripped completely"
    assert fids["validationSearch"]["status"] == "SKIPPED", "empty proposedValue must be SKIPPED"
    assert fids["validationLabUnit"]["status"] == "READY"
    assert fids["validationLabUnit"]["proposedValue"] == "Microbiology"


async def test_all_default_options_round2() -> None:
    cases = [
        ("幫我整理待驗證檢體的優先分流與通報草稿", CTX_VALIDATION, "run_analytics_template", "REPORT_PENDING_VALIDATION", "triage"),
        ("統計近 7 天檢體量", CTX_HOME, "run_analytics_template", "REPORT_LAB_VOLUME", None),
        ("分析 TAT 週轉時間", CTX_HOME, "run_analytics_template", "REPORT_TAT_SUMMARY", None),
        ("分段分析 TAT 週轉時間", CTX_VALIDATION, "run_analytics_template", "REPORT_TAT_SUMMARY", "staged"),
        ("檢查逾期檢驗", CTX_HOME, "run_analytics_template", "MONITOR_OVERDUE_TESTS", None),
        ("排程每週一 08:00 產生 TAT 報表", CTX_HOME, "propose_schedule", "REPORT_TAT_SUMMARY", None),
        ("排程每天 08:30 巡檢未完成檢體", CTX_VALIDATION, "propose_schedule", None, None),
        ("顯示我的今日待辦摘要", CTX_HOME, "run_analytics_template", "REPORT_PENDING_VALIDATION", None),
        ("幫我填寫目前頁面表單欄位", CTX_VALIDATION, "propose_form_fill", None, None),
        ("幫我填寫目前頁面表單欄位", CTX_HOME, "propose_form_fill", None, None),
    ]
    for q, ctx, exp_tool, exp_tpl, exp_mode in cases:
        r = await fallback_tool_route(
            q,
            locale="zh-TW",
            page_context=ctx,
            user_lab_units=["Microbiology"],
            default_timezone="Asia/Taipei",
        )
        assert r is not None and r.tool_calls, f"No tool call for {q}"
        tc = r.tool_calls[0]
        assert tc.name == exp_tool, f"Expected {exp_tool}, got {tc.name} for {q}"
        if exp_tpl:
            assert tc.arguments.get("template_code") == exp_tpl, f"Expected {exp_tpl}, got {tc.arguments} for {q}"
        if exp_mode:
            assert (tc.arguments.get("params") or {}).get("mode") == exp_mode, f"Expected mode={exp_mode}, got {tc.arguments} for {q}"
        if exp_tool == "propose_form_fill":
            cleaned = AgentOrchestrator._sanitize_form_fill_items(tc.arguments.get("items") or [])
            ready = [i for i in cleaned if i["status"] == "READY"]
            if ctx["route"] == "/":
                assert len(ready) == 0, f"Home / should have 0 ready fields, got {ready}"
            else:
                assert len(ready) == 3, f"/validation should have 3 ready fields, got {ready}"
            assert tc.arguments.get("auto_submit") is False


def main() -> int:
    test_sanitize_form_fill_blocks_selector_and_empty()
    print("PASS: test_sanitize_form_fill_blocks_selector_and_empty")
    asyncio.run(test_all_default_options_round2())
    print("PASS: test_all_default_options_round2 (all 10 default + follow-up prompts)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
