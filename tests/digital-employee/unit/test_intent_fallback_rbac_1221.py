"""The deterministic router never routes to an analytics template the user's roles cannot run (fix 1221)."""
import asyncio

from app.llm.intent_fallback import fallback_tool_route


def _route(text, allowed):
    return asyncio.run(fallback_tool_route(text, locale="zh-TW", allowed_templates=allowed))


def test_triage_not_routed_without_permission():
    r = _route("幫我整理待驗證檢體的優先分流與通報草稿", allowed=["REPORT_LAB_VOLUME"])
    assert r is None or all((tc.arguments or {}).get("template_code") != "REPORT_PENDING_VALIDATION" for tc in r.tool_calls)


def test_triage_routed_with_permission():
    r = _route("幫我整理待驗證檢體的優先分流與通報草稿", allowed=["REPORT_PENDING_VALIDATION"])
    assert r is not None and r.tool_calls[0].arguments["template_code"] == "REPORT_PENDING_VALIDATION"


def test_no_template_routed_when_nothing_allowed():
    for text in ("統計近 7 天檢體量", "分析 TAT 週轉時間", "檢查逾期檢驗"):
        r = _route(text, allowed=[])
        assert r is None or all(tc.name != "run_analytics_template" for tc in r.tool_calls), text
