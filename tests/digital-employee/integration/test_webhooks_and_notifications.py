"""L2/L3 Integration & Security Tests: Module D — In-App Notifications (SSE) & Webhooks (TC-WH-001 ~ TC-WH-008)."""

from __future__ import annotations

import asyncio
import json
import re
import time

import pytest
from sqlalchemy import text

from app.notifications.service import create_notification, notification_broker
from fixtures.auth_helpers import build_signed_headers


@pytest.mark.asyncio
class TestWebhooksAndNotifications:
    async def test_tc_wh_001_sse_realtime_notification_push(self, qa_app, clean_agent_meta):
        """Verify SSE notification stream delivers alert within 2 seconds without page reload."""
        received = []

        async def _consume():
            gen = notification_broker.stream_for_user("1001", heartbeat_seconds=5.0)
            async for event in gen:
                received.append(event)
                if event.get("event") == "notification":
                    break

        consumer_task = asyncio.create_task(_consume())
        # Wait briefly for subscriber queue registration
        await asyncio.sleep(0.05)

        t0 = time.monotonic()
        with qa_app.state.db_manager.session_scope() as db:
            create_notification(
                db,
                recipient_user_id="1001",
                severity="CRITICAL",
                title="Abnormal Result Alert",
                message="Detected 2 abnormal results",
                commit=True,
            )

        await asyncio.wait_for(consumer_task, timeout=2.0)
        elapsed = time.monotonic() - t0
        assert elapsed < 2.0
        notif_events = [e for e in received if e.get("event") == "notification"]
        assert len(notif_events) == 1
        data = json.loads(notif_events[0]["data"])
        assert data["severity"] == "CRITICAL"
        assert data["title"] == "Abnormal Result Alert"

    async def test_tc_wh_002_webhook_hitl_and_secret_never_leaked_in_get(
        self, api_client, mock_webhook_server
    ):
        headers = build_signed_headers("qa_admin")
        r_prop = await api_client.post(
            "/internal/v1/webhooks/propose",
            json={
                "operation": "CREATE",
                "name": "QA Alert Hook",
                "target_url": mock_webhook_server.url,
                "enabled": True,
            },
            headers=headers,
        )
        assert r_prop.status_code == 200
        action_id = r_prop.json()["pending_action"]["action_id"]

        # Before confirm: GET /webhooks must return empty
        r_before = await api_client.get("/internal/v1/webhooks", headers=headers)
        assert r_before.status_code == 200
        assert len(r_before.json()["webhooks"]) == 0

        # Confirm -> returns plaintext secret ONCE
        r_conf = await api_client.post(f"/internal/v1/actions/{action_id}/confirm", headers=headers)
        assert r_conf.status_code == 200
        secret_once = r_conf.json()["result"]["secret_once"]
        assert secret_once and secret_once.startswith("whsec_")

        # Subsequent GET /webhooks must NEVER expose plaintext secret or secret_encrypted
        r_after = await api_client.get("/internal/v1/webhooks", headers=headers)
        assert r_after.status_code == 200
        raw_text = r_after.text
        assert secret_once not in raw_text
        wh_list = r_after.json()["webhooks"]
        assert len(wh_list) == 1
        assert "secret" not in wh_list[0]
        assert "secret_encrypted" not in wh_list[0]
        assert "secret_once" not in wh_list[0]

    async def test_tc_wh_003_and_004_hmac_signature_and_phi_safe_payload(
        self, api_client, mock_webhook_server
    ):
        mock_webhook_server.clear()
        mock_webhook_server.mode = "200"
        headers = build_signed_headers("qa_admin")

        # 1. Create webhook
        r_wp = await api_client.post(
            "/internal/v1/webhooks/propose",
            json={"operation": "CREATE", "name": "HMAC & PHI Hook", "target_url": mock_webhook_server.url},
            headers=headers,
        )
        r_wc = await api_client.post(
            f"/internal/v1/actions/{r_wp.json()['pending_action']['action_id']}/confirm",
            headers=headers,
        )
        wh_id = r_wc.json()["result"]["webhook"]["id"]
        secret = r_wc.json()["result"]["secret_once"]

        # 2. Bind webhook to MONITOR_ABNORMAL_RESULTS schedule & run it
        r_sp = await api_client.post(
            "/internal/v1/schedules/propose",
            json={
                "operation": "CREATE",
                "name": "Abnormal Monitor with Hook",
                "template_code": "MONITOR_ABNORMAL_RESULTS",
                "cron_expr": "*/30 * * * *",
                "webhook_ids": [wh_id],
            },
            headers=headers,
        )
        r_sc = await api_client.post(
            f"/internal/v1/actions/{r_sp.json()['pending_action']['action_id']}/confirm",
            headers=headers,
        )
        sch_id = r_sc.json()["result"]["schedule"]["id"]

        r_run = await api_client.post(f"/internal/v1/schedules/{sch_id}/run", headers=headers)
        assert r_run.status_code == 200
        assert r_run.json()["run"]["status"] == "SUCCESS"

        # TC-WH-003: Verify MockWebhookReceiver received 1 request with valid HMAC-SHA256
        assert len(mock_webhook_server.requests) == 1
        rec = mock_webhook_server.requests[0]
        assert "x-oe-webhook-timestamp" in rec["headers"]
        assert "x-oe-webhook-signature" in rec["headers"]
        assert mock_webhook_server.verify_hmac(secret, rec) is True

        # TC-WH-004: Verify PHI-safe payload contains 0 patient PII from seed DB
        body_str = rec["raw_body"].decode("utf-8")
        payload = rec["json"]
        assert payload["event_type"] == "schedule.alert"
        assert payload["severity"] == "CRITICAL"
        assert payload["metrics"]["abnormal_count"] == 2
        assert payload["source"] == "openelis-digital-employee"

        # Cross-check against every synthetic patient PII value in seed_clinlims.sql
        for forbidden_phi in (
            "SyntheticAlice",
            "Wonderland",
            "SyntheticBob",
            "Testing",
            "A123456789",
            "B223456789",
            "ST-998877",
            "ST-998878",
            "+886-912-345-678",
            "alice.synthetic@example.invalid",
            "1988-05-14",
        ):
            assert forbidden_phi not in body_str, f"PHI leaked in webhook payload: {forbidden_phi}"
        assert not re.search(r"\b[A-Z][12]\d{8}\b", body_str), "Taiwan National ID pattern leaked in webhook!"

    async def test_tc_wh_005_ssrf_blocks_private_ips_and_canary_never_hit(
        self, api_client, canary_server
    ):
        canary_server.reset()
        headers = build_signed_headers("qa_admin")

        ssrf_targets = [
            canary_server.url,
            "http://127.0.0.1:8080/hook",
            "https://169.254.169.254/latest/meta-data",
            "https://10.0.0.5/hook",
            "https://192.168.1.1/hook",
            "https://[::1]/hook",
        ]
        for url in ssrf_targets:
            r = await api_client.post(
                "/internal/v1/webhooks/propose",
                json={"operation": "CREATE", "name": "SSRF Test", "target_url": url},
                headers=headers,
            )
            assert r.status_code == 400, f"Expected 400 WEBHOOK_SSRF_BLOCKED for {url}, got {r.status_code}"
            assert r.json()["error"]["code"] == "WEBHOOK_SSRF_BLOCKED"

        assert canary_server.hit_count == 0, "Internal canary port MUST NOT receive any connection!"

    async def test_tc_wh_006_ssrf_blocks_302_redirect_to_internal_port(
        self, api_client, mock_webhook_server, canary_server
    ):
        canary_server.reset()
        mock_webhook_server.clear()
        mock_webhook_server.mode = "302"
        mock_webhook_server.redirect_target = canary_server.url

        headers = build_signed_headers("qa_admin")
        r_wp = await api_client.post(
            "/internal/v1/webhooks/propose",
            json={"operation": "CREATE", "name": "Redirect Trap", "target_url": mock_webhook_server.url},
            headers=headers,
        )
        r_wc = await api_client.post(
            f"/internal/v1/actions/{r_wp.json()['pending_action']['action_id']}/confirm",
            headers=headers,
        )
        wh_id = r_wc.json()["result"]["webhook"]["id"]

        r_test = await api_client.post(f"/internal/v1/webhooks/{wh_id}/test", headers=headers)
        assert r_test.status_code == 200
        body = r_test.json()
        assert body["delivered"] is False
        assert body["status"] == "BLOCKED_SSRF"
        assert body["http_status"] == 302
        assert canary_server.hit_count == 0, "Webhook dispatcher followed 302 redirect to internal port!"

        mock_webhook_server.mode = "200"

    async def test_tc_wh_007_retry_500_to_dead_letter_with_3_attempts(
        self, api_client, mock_webhook_server, pg_superuser_engine
    ):
        mock_webhook_server.clear()
        mock_webhook_server.mode = "500"
        headers = build_signed_headers("qa_admin")

        # Register webhook + bind to schedule so retry_enabled=True runs
        r_wp = await api_client.post(
            "/internal/v1/webhooks/propose",
            json={"operation": "CREATE", "name": "500 Retry Hook", "target_url": mock_webhook_server.url},
            headers=headers,
        )
        wh_id = (
            await api_client.post(
                f"/internal/v1/actions/{r_wp.json()['pending_action']['action_id']}/confirm",
                headers=headers,
            )
        ).json()["result"]["webhook"]["id"]

        r_sp = await api_client.post(
            "/internal/v1/schedules/propose",
            json={
                "operation": "CREATE",
                "name": "Retry Schedule",
                "template_code": "MONITOR_OVERDUE_TESTS",
                "cron_expr": "0 * * * *",
                "webhook_ids": [wh_id],
            },
            headers=headers,
        )
        sch_id = (
            await api_client.post(
                f"/internal/v1/actions/{r_sp.json()['pending_action']['action_id']}/confirm",
                headers=headers,
            )
        ).json()["result"]["schedule"]["id"]

        r_run = await api_client.post(f"/internal/v1/schedules/{sch_id}/run", headers=headers)
        assert r_run.status_code == 200

        with pg_superuser_engine.connect() as conn:
            row = conn.execute(
                text(
                    "SELECT status, attempt_count, http_status "
                    "FROM agent_meta.webhook_deliveries WHERE webhook_id = :wid"
                ),
                {"wid": wh_id},
            ).fetchone()

        mock_webhook_server.mode = "200"
        assert row is not None
        assert row[0] == "DEAD_LETTER"
        assert row[2] == 500
        # Spec TC-WH-007: attempt_count == 3
        assert row[1] == 3, (
            f"TC-WH-007 specifies attempt_count == 3 (after 3 total attempts), "
            f"got attempt_count == {row[1]} (received {len(mock_webhook_server.requests)} HTTP calls)"
        )

    async def test_tc_wh_008_test_webhook_endpoint(self, api_client, mock_webhook_server):
        mock_webhook_server.clear()
        mock_webhook_server.mode = "200"
        headers = build_signed_headers("qa_admin")

        r_wp = await api_client.post(
            "/internal/v1/webhooks/propose",
            json={"operation": "CREATE", "name": "Test Ping Hook", "target_url": mock_webhook_server.url},
            headers=headers,
        )
        wh_id = (
            await api_client.post(
                f"/internal/v1/actions/{r_wp.json()['pending_action']['action_id']}/confirm",
                headers=headers,
            )
        ).json()["result"]["webhook"]["id"]

        r_test = await api_client.post(f"/internal/v1/webhooks/{wh_id}/test", headers=headers)
        assert r_test.status_code == 200
        res = r_test.json()
        assert res["delivered"] is True
        assert res["http_status"] == 200
        assert isinstance(res["latency_ms"], int) and res["latency_ms"] >= 0
        assert len(mock_webhook_server.requests) == 1
        assert mock_webhook_server.requests[0]["json"]["event_type"] == "webhook.test"
