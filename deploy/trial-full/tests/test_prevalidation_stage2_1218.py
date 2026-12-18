"""Unit & regression tests for Stage 2 clinical pre-validation triage & proactive UX (2026-12-18).

Covers:
1. fallback_tool_route() routes pre-validation triage / notification draft requests to
   REPORT_PENDING_VALIDATION(mode="triage").
2. AnalyticsEngine._run_pending_validation_triage() classifies MDRO/MRSA (High + draft note),
   positive organism/AST intermediate (Medium), negative prelim (Low fast-track), and
   pending/not-tested (Pending) in strict priority order.
3. output_guard + disclosure_guard pass with ZERO blocks on full triage report + proactive options.
4. Chinese explicit accession form-fill ("幫我填入 檢體編號=SIM26-INF-0003") fills validationSearch
   with auto_submit=False and skips UI chrome.
"""
from __future__ import annotations

import asyncio
import sys

from app.analytics.templates import AnalyticsEngine
from app.core.config import get_settings
from app.llm.intent_fallback import append_proactive_options, fallback_tool_route
from app.privacy import disclosure_guard, output_guard

VALIDATION_CTX = {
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


async def test_stage2_routing_and_triage() -> None:
    settings = get_settings()

    # 1. Triage routing
    for q in [
        "幫我整理待驗證檢體的優先分流與通報草稿",
        "請先做驗證前準備與預審分流",
        "Prepare pre-validation triage and notification drafts",
    ]:
        r = await fallback_tool_route(q, locale="zh-TW" if "待" in q or "預" in q else "en", page_context=VALIDATION_CTX)
        assert r is not None and len(r.tool_calls) == 1, f"Failed routing for {q}: {r}"
        assert r.tool_calls[0].name == "run_analytics_template"
        assert r.tool_calls[0].arguments["template_code"] == "REPORT_PENDING_VALIDATION"
        assert r.tool_calls[0].arguments["params"]["mode"] == "triage"

    # 2. Triage engine classification (synthetic rows)
    eng = AnalyticsEngine(settings, clinlims_ro_engine=None, export_store=None)
    res = eng._run_pending_validation_triage(is_zh=True)
    assert res["metrics"]["variant"] == "triage"
    assert res["metrics"]["high"] == 1
    assert res["metrics"]["medium"] == 1
    assert res["metrics"]["low"] == 1
    assert res["metrics"]["pending"] == 1
    assert res["severity"] == "CRITICAL"
    assert res["table_rows"][0][0] == "SIM-DEMO-0001"
    assert "高優先" in res["table_rows"][0][2]
    assert "待複核通報草稿" in res["table_rows"][0][4]
    assert "中優先" in res["table_rows"][1][2]
    assert "低風險" in res["table_rows"][2][2]
    assert "待上機" in res["table_rows"][3][2]

    # 3. Proactive options + output_guard + disclosure_guard
    final_text = append_proactive_options(
        res["summary_text"],
        tool_name="run_analytics_template",
        template_code="REPORT_PENDING_VALIDATION",
        is_zh=True,
    )
    assert "建議下一步" in final_text
    reg = output_guard.Registry(scope_all=False)
    reg.allowed_text = [r[0] for r in res["table_rows"]] + ["幫我整理待驗證檢體的優先分流與通報草稿"]
    ov = output_guard.check({"content": final_text, "analytics": res}, reg, "enforce")
    dv = disclosure_guard.check_output({"content": final_text, "analytics": res}, settings, history=[], mode="enforce")
    assert not ov.blocked and not ov.findings, f"output_guard tripped: {ov.summary()}"
    assert not dv.blocked and not dv.findings, f"disclosure_guard tripped: {dv.summary()}"

    # 4. Chinese explicit accession form-fill
    r_ff = await fallback_tool_route(
        "幫我填入 檢體編號=SIM26-INF-0003",
        locale="zh-TW",
        page_context=VALIDATION_CTX,
        user_lab_units=["Microbiology"],
    )
    assert r_ff is not None and r_ff.tool_calls[0].name == "propose_form_fill"
    assert r_ff.tool_calls[0].arguments["auto_submit"] is False
    items = {i["fieldId"]: i for i in r_ff.tool_calls[0].arguments["items"]}
    assert items["validationSearch"]["proposedValue"] == "SIM26-INF-0003"
    assert items["validationSearch"]["status"] == "READY"
    assert "selector" not in items


def main() -> int:
    asyncio.run(test_stage2_routing_and_triage())
    print("PASS: test_stage2_routing_and_triage")
    print("ALL STAGE 2 TESTS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
