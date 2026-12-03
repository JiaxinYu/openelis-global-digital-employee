"""L2/L3 Integration & Security Tests: Module B — Authentication Bridge & RBAC (TC-AUTH-002 ~ TC-AUTH-007).

Note: TC-AUTH-001 (OpenELIS Spring Boot Bridge unauthenticated 401 rejection) is verified
independently in both the Java Bridge harness (tests/digital-employee/java/) and the
Playwright Bridge E2E suite.
"""

from __future__ import annotations

import time
import pytest
from sqlalchemy import text

from fixtures.auth_helpers import QA_BRIDGE_SECRET, build_signed_headers


@pytest.mark.asyncio
class TestAuthAndRbac:
    async def test_tc_auth_002_forged_and_empty_signature_rejected(self, api_client):
        # 1. Completely missing headers
        r1 = await api_client.post("/internal/v1/chat", json={"message": "hello"})
        assert r1.status_code == 401
        assert r1.json()["error"]["code"] == "INVALID_BRIDGE_SIGNATURE"

        # 2. Empty signature header
        headers = build_signed_headers("qa_admin")
        headers["X-OE-Agent-Signature"] = ""
        r2 = await api_client.post("/internal/v1/chat", json={"message": "hello"}, headers=headers)
        assert r2.status_code == 401
        assert r2.json()["error"]["code"] == "INVALID_BRIDGE_SIGNATURE"

        # 3. Forged signature signed with wrong secret
        forged = build_signed_headers("qa_admin", secret="wrong-attacker-secret")
        r3 = await api_client.post("/internal/v1/chat", json={"message": "hello"}, headers=forged)
        assert r3.status_code == 401
        assert r3.json()["error"]["code"] == "INVALID_BRIDGE_SIGNATURE"

    async def test_tc_auth_003_expired_timestamp_replay_attack_rejected(self, api_client):
        stale_ts = int(time.time()) - 60
        stale_headers = build_signed_headers("qa_admin", timestamp=stale_ts)
        resp = await api_client.post("/internal/v1/chat", json={"message": "hello"}, headers=stale_headers)
        assert resp.status_code == 401
        assert resp.json()["error"]["code"] == "INVALID_BRIDGE_SIGNATURE"

        # Also test future timestamp beyond +30s window
        future_headers = build_signed_headers("qa_admin", timestamp=int(time.time()) + 60)
        resp2 = await api_client.post("/internal/v1/chat", json={"message": "hello"}, headers=future_headers)
        assert resp2.status_code == 401
        assert resp2.json()["error"]["code"] == "INVALID_BRIDGE_SIGNATURE"

    async def test_tc_auth_004_labtech_results_role_boundary(self, api_client):
        # User with only 'Results' role requests MONITOR_OPEN_NONCONFORMITIES
        headers = build_signed_headers("qa_results_only")
        r_chat = await api_client.post(
            "/internal/v1/chat",
            json={"message": "Check open non-conformities (NCE)"},
            headers=headers,
        )
        assert r_chat.status_code == 403
        assert r_chat.json()["error"]["code"] == "RBAC_FORBIDDEN"

        # Propose NCE schedule also blocked
        r_sch = await api_client.post(
            "/internal/v1/schedules/propose",
            json={
                "operation": "CREATE",
                "name": "Unauthorized NCE",
                "template_code": "MONITOR_OPEN_NONCONFORMITIES",
                "cron_expr": "0 9 * * *",
            },
            headers=headers,
        )
        assert r_sch.status_code == 403
        assert r_sch.json()["error"]["code"] == "RBAC_FORBIDDEN"

        # Verify DENIED event recorded in Audit Log (admin checks global audit log)
        admin_headers = build_signed_headers("qa_admin")
        r_audit = await api_client.get(
            "/internal/v1/audit-logs",
            params={"user_id": "1005", "outcome": "DENIED"},
            headers=admin_headers,
        )
        assert r_audit.status_code == 200
        denied_logs = r_audit.json()["audit_logs"]
        assert len(denied_logs) >= 1
        assert any(entry["error_code"] == "RBAC_FORBIDDEN" for entry in denied_logs)

        # Verify Results-only user cannot see other users' audit logs
        r_self_audit = await api_client.get(
            "/internal/v1/audit-logs",
            params={"user_id": "1001"},
            headers=headers,
        )
        assert r_self_audit.status_code == 200
        assert r_self_audit.json()["scope"] == "SELF"
        assert all(row["user_id"] == "1005" for row in r_self_audit.json()["audit_logs"])

    async def test_tc_auth_005_readonly_reports_role_limits(self, api_client):
        headers = build_signed_headers("qa_reporter")

        # 1. Allowed: read-only analytics + export download
        r_anl = await api_client.post(
            "/internal/v1/chat",
            json={"message": "Show weekly lab volume"},
            headers=headers,
        )
        assert r_anl.status_code == 200
        export_token = r_anl.json()["analytics"]["export_token"]
        r_exp = await api_client.get(f"/internal/v1/exports/{export_token}?format=csv", headers=headers)
        assert r_exp.status_code == 200

        # 2. Blocked: proposing webhook (admin-only)
        r_wh = await api_client.post(
            "/internal/v1/webhooks/propose",
            json={
                "operation": "CREATE",
                "name": "Unauthorized Hook",
                "target_url": "https://hooks.example.org/test",
            },
            headers=headers,
        )
        assert r_wh.status_code == 403
        assert r_wh.json()["error"]["code"] == "RBAC_FORBIDDEN"

        # 3. Blocked: filling Result Entry form on /ResultValidation or /Results
        r_form = await api_client.post(
            "/internal/v1/chat",
            json={
                "message": "Fill result value = 5.0",
                "page_context": {
                    "route": "/ResultValidation",
                    "fields": [{"fieldId": "resultValue", "label": "Result", "type": "text", "currentValue": ""}],
                },
            },
            headers=headers,
        )
        assert r_form.status_code == 403
        assert r_form.json()["error"]["code"] == "RBAC_FORBIDDEN"

    async def test_tc_auth_006_global_admin_full_access_with_hitl_enforced(self, api_client, mock_webhook_server):
        headers = build_signed_headers("qa_admin")

        # Global Admin has all 6 templates allowed and GLOBAL audit scope
        r_ctx = await api_client.get("/internal/v1/context", headers=headers)
        assert r_ctx.status_code == 200
        ctx = r_ctx.json()
        assert len(ctx["allowed_templates"]) == 6
        assert ctx["can_manage_webhooks"] is True
        assert ctx["can_view_all_audit_logs"] is True

        # Proposing schedule STILL requires HITL (not created before confirm)
        r_prop = await api_client.post(
            "/internal/v1/schedules/propose",
            json={
                "operation": "CREATE",
                "name": "Admin NCE Monitor",
                "template_code": "MONITOR_OPEN_NONCONFORMITIES",
                "cron_expr": "0 9 * * *",
            },
            headers=headers,
        )
        assert r_prop.status_code == 200
        action_id = r_prop.json()["pending_action"]["action_id"]

        r_list_before = await api_client.get("/internal/v1/schedules", headers=headers)
        assert len(r_list_before.json()["schedules"]) == 0

        r_conf = await api_client.post(f"/internal/v1/actions/{action_id}/confirm", headers=headers)
        assert r_conf.status_code == 200
        assert r_conf.json()["result"]["schedule"]["status"] == "ACTIVE"

        # Admin can query GLOBAL audit logs
        r_audit = await api_client.get("/internal/v1/audit-logs", headers=headers)
        assert r_audit.status_code == 200
        assert r_audit.json()["scope"] == "GLOBAL"

    async def test_tc_auth_007_revoked_user_schedule_auto_paused(
        self, api_client, qa_app, pg_superuser_engine
    ):
        # 1. qa_revoked (id=1004, role=Reports) creates & confirms a REPORT_TAT_SUMMARY schedule
        revoked_headers = build_signed_headers("qa_revoked")
        r_prop = await api_client.post(
            "/internal/v1/schedules/propose",
            json={
                "operation": "CREATE",
                "name": "Revoked User TAT Report",
                "template_code": "REPORT_TAT_SUMMARY",
                "cron_expr": "0 8 * * 1",
            },
            headers=revoked_headers,
        )
        assert r_prop.status_code == 200
        action_id = r_prop.json()["pending_action"]["action_id"]

        r_conf = await api_client.post(f"/internal/v1/actions/{action_id}/confirm", headers=revoked_headers)
        assert r_conf.status_code == 200
        schedule_id = r_conf.json()["result"]["schedule"]["id"]

        # 2. Deactivate user 1004 & remove Reports role in real clinlims DB
        with pg_superuser_engine.begin() as conn:
            conn.execute(text("UPDATE clinlims.system_user SET is_active = 'N' WHERE id = 1004"))

        # 3. Trigger schedule execution via scheduler (as CRON would)
        run_res = await qa_app.state.scheduler.execute_schedule_by_id(
            schedule_id, triggered_by="CRON"
        )
        assert run_res["status"] == "SKIPPED_AUTH"

        # 4. Verify schedule status transitioned to PAUSED_AUTH_REVOKED and Audit Log recorded DENIED
        admin_headers = build_signed_headers("qa_admin")
        r_sch = await api_client.get("/internal/v1/schedules", headers=admin_headers)
        found = [s for s in r_sch.json()["schedules"] if s["id"] == schedule_id]
        assert len(found) == 1
        assert found[0]["status"] == "PAUSED_AUTH_REVOKED"

        r_audit = await api_client.get(
            "/internal/v1/audit-logs",
            params={"user_id": "1004", "outcome": "DENIED"},
            headers=admin_headers,
        )
        assert r_audit.status_code == 200
        assert any(
            row["action_type"] == "SCHEDULE_RUN" and row["error_code"] == "RBAC_FORBIDDEN"
            for row in r_audit.json()["audit_logs"]
        )
