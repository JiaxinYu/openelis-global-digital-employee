"""Extended L2 Integration Tests covering remaining public API contracts and lifecycle paths:
  - /internal/v1/health, /health, /metrics
  - POST /internal/v1/chat with stream=True (SSE delta/message/done)
  - GET /internal/v1/conversations (list + filtered by conversation_id)
  - POST /internal/v1/notifications/{id}/read (success + 404/cross-user)
  - SCHEDULE_UPDATE via HITL (name, cron, timezone, params)
  - WEBHOOK_UPDATE & WEBHOOK_DELETE via HITL + chat propose_webhook
  - Chat guidance/help, zh-TW responses, and form fill blacklist skip
  - app.db.migrate.run_migrations idempotency & validation
  - HITL & route validation/404/403 edge cases
"""

from __future__ import annotations

import json
import pytest
from sqlalchemy import text

from app.db.migrate import run_migrations
from conftest import SUPERUSER_DB_URL
from fixtures.auth_helpers import build_signed_headers


@pytest.mark.asyncio
class TestExtendedPublicApiAndLifecycle:
    async def test_health_metrics_and_internal_health(self, api_client):
        r_pub = await api_client.get("/health")
        assert r_pub.status_code == 200
        assert r_pub.json()["status"] == "ok"
        assert r_pub.json()["database_ok"] is True

        r_met = await api_client.get("/metrics")
        assert r_met.status_code == 200
        assert "openelis_de_http_requests_total" in r_met.text

        headers = build_signed_headers("qa_admin")
        r_int = await api_client.get("/internal/v1/health", headers=headers)
        assert r_int.status_code == 200
        assert "llm_provider" not in r_int.json() and r_int.json()["assistant_ready"] is True      # hide-model 1212
        assert r_int.json()["database_ok"] is True

    async def test_chat_sse_stream_conversations_guidance_and_zh_tw(self, api_client):
        headers_en = build_signed_headers("qa_admin", locale="en")
        headers_zh = build_signed_headers("qa_admin", locale="zh-TW")

        # 1. SSE streaming chat
        r_sse = await api_client.post(
            "/internal/v1/chat",
            json={"message": "How to navigate sample entry?", "stream": True},
            headers=headers_en,
        )
        assert r_sse.status_code == 200
        assert "text/event-stream" in r_sse.headers["content-type"]
        assert "event: delta" in r_sse.text
        assert "event: message" in r_sse.text
        assert "event: done" in r_sse.text

        # 2. zh-TW guidance, to-do summary, and default help
        r_zh_todo = await api_client.post(
            "/internal/v1/chat",
            json={"message": "顯示我的今日待辦摘要", "locale": "zh-TW"},
            headers=headers_zh,
        )
        assert r_zh_todo.status_code == 200
        b_todo = r_zh_todo.json()
        assert len(b_todo["links"]) >= 1
        assert b_todo["analytics"]["metrics"]["pending_count"] == 6
        conv_id = b_todo["conversation_id"]

        r_zh_help = await api_client.post(
            "/internal/v1/chat",
            json={"message": "你好，請介紹你能做什麼", "conversation_id": conv_id, "locale": "zh-TW"},
            headers=headers_zh,
        )
        assert r_zh_help.status_code == 200
        assert "數位醫檢師" in r_zh_help.json()["content"]

        # 3. GET /conversations (all + filtered by conversation_id)
        r_convs = await api_client.get("/internal/v1/conversations", headers=headers_en)
        assert r_convs.status_code == 200
        assert len(r_convs.json()["conversations"]) >= 2

        r_conv_one = await api_client.get(
            "/internal/v1/conversations", params={"conversation_id": conv_id}, headers=headers_en
        )
        assert r_conv_one.status_code == 200
        assert len(r_conv_one.json()["conversations"]) == 1
        assert len(r_conv_one.json()["conversations"][0]["messages"]) == 4

    async def test_chat_propose_webhook_and_form_fill_blacklist_skip(self, api_client, mock_webhook_server):
        headers = build_signed_headers("qa_admin")

        # Chat webhook proposal
        r_wh = await api_client.post(
            "/internal/v1/chat",
            json={"message": f"Register a webhook to {mock_webhook_server.url}"},
            headers=headers,
        )
        assert r_wh.status_code == 200
        assert r_wh.json()["pending_action"]["action_type"] == "WEBHOOK_CREATE"

        # Chat form fill with blacklisted password + valid field + explicit kv
        r_ff = await api_client.post(
            "/internal/v1/chat",
            json={
                "message": "Fill labNo=OE-QA-555, priority=STAT",
                "page_context": {
                    "route": "/SamplePatientEntry",
                    "fields": [
                        {"fieldId": "labNo", "label": "Accession Number", "type": "text", "currentValue": ""},
                        {"fieldId": "priority", "label": "Priority", "type": "select", "currentValue": "ROUTINE"},
                        {"fieldId": "pwd", "label": "Password", "type": "password", "currentValue": "secret"},
                    ],
                },
            },
            headers=headers,
        )
        assert r_ff.status_code == 200
        items = r_ff.json()["form_fill_plan"]["items"]
        by_id = {i["fieldId"]: i for i in items}
        assert by_id["labNo"]["status"] == "READY"
        assert by_id["labNo"]["proposedValue"] == "OE-QA-555"
        assert by_id["priority"]["proposedValue"] == "STAT"
        assert by_id["pwd"]["status"] == "SKIPPED"

    async def test_schedule_update_and_webhook_update_delete_lifecycle(
        self, api_client, mock_webhook_server
    ):
        headers = build_signed_headers("qa_admin")

        # 1. Create + Update Schedule via HITL
        r_sp = await api_client.post(
            "/internal/v1/schedules/propose",
            json={
                "operation": "CREATE",
                "name": "Original Schedule",
                "template_code": "REPORT_LAB_VOLUME",
                "cron_expr": "0 8 * * *",
            },
            headers=headers,
        )
        sid = (
            await api_client.post(
                f"/internal/v1/actions/{r_sp.json()['pending_action']['action_id']}/confirm",
                headers=headers,
            )
        ).json()["result"]["schedule"]["id"]

        r_up = await api_client.post(
            "/internal/v1/schedules/propose",
            json={
                "operation": "UPDATE",
                "schedule_id": sid,
                "name": "Updated TAT Schedule",
                "template_code": "REPORT_TAT_SUMMARY",
                "cron_expr": "0 9 * * 1",
                "timezone": "Asia/Taipei",
                "params": {"days": 14},
            },
            headers=headers,
        )
        assert r_up.status_code == 200
        r_uc = await api_client.post(
            f"/internal/v1/actions/{r_up.json()['pending_action']['action_id']}/confirm",
            headers=headers,
        )
        assert r_uc.status_code == 200
        updated = r_uc.json()["result"]["schedule"]
        assert updated["name"] == "Updated TAT Schedule"
        assert updated["template_code"] == "REPORT_TAT_SUMMARY"
        assert updated["cron_expr"] == "0 9 * * 1"
        assert updated["timezone"] == "Asia/Taipei"

        # 2. Create + Update + Delete Webhook via HITL
        r_wp = await api_client.post(
            "/internal/v1/webhooks/propose",
            json={"operation": "CREATE", "name": "Hook V1", "target_url": mock_webhook_server.url},
            headers=headers,
        )
        wid = (
            await api_client.post(
                f"/internal/v1/actions/{r_wp.json()['pending_action']['action_id']}/confirm",
                headers=headers,
            )
        ).json()["result"]["webhook"]["id"]

        r_wup = await api_client.post(
            "/internal/v1/webhooks/propose",
            json={
                "operation": "UPDATE",
                "webhook_id": wid,
                "name": "Hook V2",
                "target_url": mock_webhook_server.url,
                "enabled": False,
            },
            headers=headers,
        )
        assert r_wup.status_code == 200
        r_wuc = await api_client.post(
            f"/internal/v1/actions/{r_wup.json()['pending_action']['action_id']}/confirm",
            headers=headers,
        )
        assert r_wuc.status_code == 200
        assert r_wuc.json()["result"]["webhook"]["name"] == "Hook V2"
        assert r_wuc.json()["result"]["webhook"]["enabled"] is False

        r_wdel = await api_client.post(
            "/internal/v1/webhooks/propose",
            json={"operation": "DELETE", "webhook_id": wid},
            headers=headers,
        )
        r_wdel_c = await api_client.post(
            f"/internal/v1/actions/{r_wdel.json()['pending_action']['action_id']}/confirm",
            headers=headers,
        )
        assert r_wdel_c.status_code == 200
        assert r_wdel_c.json()["result"]["deleted_webhook_id"] == wid

        r_wlist = await api_client.get("/internal/v1/webhooks", headers=headers)
        assert len(r_wlist.json()["webhooks"]) == 0

    async def test_notifications_mark_read_and_hitl_error_edges(self, api_client):
        admin_h = build_signed_headers("qa_admin")
        tech_h = build_signed_headers("qa_labtech")

        # Trigger a schedule run to generate a notification
        r_sp = await api_client.post(
            "/internal/v1/schedules/propose",
            json={"operation": "CREATE", "name": "Notif Sch", "template_code": "MONITOR_OVERDUE_TESTS", "cron_expr": "0 * * * *"},
            headers=admin_h,
        )
        sid = (
            await api_client.post(
                f"/internal/v1/actions/{r_sp.json()['pending_action']['action_id']}/confirm",
                headers=admin_h,
            )
        ).json()["result"]["schedule"]["id"]
        await api_client.post(f"/internal/v1/schedules/{sid}/run", headers=admin_h)

        r_notifs = await api_client.get("/internal/v1/notifications", params={"unread_only": "true"}, headers=admin_h)
        assert r_notifs.status_code == 200
        assert r_notifs.json()["unread_count"] == 1
        nid = r_notifs.json()["notifications"][0]["id"]

        # Another user cannot mark admin's notification as read
        r_cross = await api_client.post(f"/internal/v1/notifications/{nid}/read", headers=tech_h)
        assert r_cross.status_code == 403

        # Owner marks read -> unread_count becomes 0
        r_read = await api_client.post(f"/internal/v1/notifications/{nid}/read", headers=admin_h)
        assert r_read.status_code == 200
        assert r_read.json()["notification"]["is_read"] is True

        r_after = await api_client.get("/internal/v1/notifications", headers=admin_h)
        assert r_after.json()["unread_count"] == 0

        # Non-existent action confirm/reject/report -> 404
        fake_id = "00000000-0000-0000-0000-000000000001"
        assert (await api_client.post(f"/internal/v1/actions/{fake_id}/confirm", headers=admin_h)).status_code == 404
        assert (await api_client.post(f"/internal/v1/actions/{fake_id}/reject", headers=admin_h)).status_code == 404
        assert (
            await api_client.post(
                f"/internal/v1/form-actions/{fake_id}/report",
                json={"status": "APPLIED", "route": "/", "fields": []},
                headers=admin_h,
            )
        ).status_code == 404

        # Cross-user reject -> 403 ACTION_OWNER_MISMATCH
        r_p = await api_client.post(
            "/internal/v1/schedules/propose",
            json={"operation": "CREATE", "name": "Reject Edge", "template_code": "REPORT_LAB_VOLUME", "cron_expr": "0 8 * * *"},
            headers=admin_h,
        )
        aid = r_p.json()["pending_action"]["action_id"]
        assert (await api_client.post(f"/internal/v1/actions/{aid}/reject", headers=tech_h)).status_code == 403
        # Owner rejects once -> 200, second reject -> 409 ACTION_ALREADY_DECIDED
        assert (await api_client.post(f"/internal/v1/actions/{aid}/reject", headers=admin_h)).status_code == 200
        assert (await api_client.post(f"/internal/v1/actions/{aid}/reject", headers=admin_h)).status_code == 409

        # Non-admin test webhook -> 403
        assert (await api_client.post(f"/internal/v1/webhooks/{fake_id}/test", headers=tech_h)).status_code == 403

    def test_db_migrate_runner_idempotent(self):
        # Empty URL raises ValueError
        with pytest.raises(ValueError):
            run_migrations("")
        # Running against live PG 16 succeeds idempotently
        run_migrations(
            SUPERUSER_DB_URL,
            ro_password="oe_agent_ro_change_me",
            app_password="oe_agent_app_change_me",
        )
