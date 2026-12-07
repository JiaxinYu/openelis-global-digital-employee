"""L2 Integration Tests: Module C — Scheduled Tasks & 6 Built-in Templates (TC-SCH-001 ~ TC-SCH-008)."""

from __future__ import annotations

from datetime import datetime

import pytest
from sqlalchemy import text

from fixtures.auth_helpers import build_signed_headers


@pytest.mark.asyncio
class TestSchedules:
    async def test_tc_sch_001_and_002_hitl_schedule_create_and_apscheduler_register(
        self, api_client, qa_app, pg_superuser_engine
    ):
        headers = build_signed_headers("qa_admin")

        # TC-SCH-001: Chat requests daily lab volume schedule; do NOT confirm yet
        r_chat = await api_client.post(
            "/internal/v1/chat",
            json={"message": "Schedule a daily lab volume report at 08:00"},
            headers=headers,
        )
        assert r_chat.status_code == 200
        pending = r_chat.json()["pending_action"]
        assert pending is not None
        assert pending["status"] == "PENDING"
        assert pending["action_type"] == "SCHEDULE_CREATE"
        action_id = pending["action_id"]

        # Verify DB state BEFORE confirm: schedules == 0, pending_actions == 1 PENDING
        with pg_superuser_engine.connect() as conn:
            sch_count = conn.execute(text("SELECT COUNT(*) FROM agent_meta.schedules")).scalar()
            pa_count = conn.execute(
                text("SELECT COUNT(*) FROM agent_meta.pending_actions WHERE status = 'PENDING'")
            ).scalar()
        assert sch_count == 0
        assert pa_count == 1

        # TC-SCH-002: Same user confirms pending action
        r_conf = await api_client.post(f"/internal/v1/actions/{action_id}/confirm", headers=headers)
        assert r_conf.status_code == 200
        sch = r_conf.json()["result"]["schedule"]
        assert sch["status"] == "ACTIVE"
        assert sch["next_run_at"] is not None
        assert sch["template_code"] == "REPORT_LAB_VOLUME"

        # Verify APScheduler actually registered the Job
        job = qa_app.state.scheduler._scheduler.get_job(f"schedule_{sch['id']}")
        assert job is not None, "Expected schedule job to be registered in APScheduler"

    async def test_tc_sch_003_invalid_and_high_freq_cron_rejected(self, api_client):
        headers = build_signed_headers("qa_admin")

        # Invalid cron: 99 * * * *
        r1 = await api_client.post(
            "/internal/v1/schedules/propose",
            json={
                "operation": "CREATE",
                "name": "Bad Cron",
                "template_code": "REPORT_LAB_VOLUME",
                "cron_expr": "99 * * * *",
            },
            headers=headers,
        )
        assert r1.status_code == 400, f"TC-SCH-003 expects HTTP 400, got {r1.status_code}"
        assert r1.json()["error"]["code"] == "VALIDATION_ERROR"

        # Sub-5-minute high-frequency cron: * * * * *
        r2 = await api_client.post(
            "/internal/v1/schedules/propose",
            json={
                "operation": "CREATE",
                "name": "Too Frequent Cron",
                "template_code": "REPORT_LAB_VOLUME",
                "cron_expr": "* * * * *",
            },
            headers=headers,
        )
        assert r2.status_code == 400, f"TC-SCH-003 expects HTTP 400, got {r2.status_code}"
        assert r2.json()["error"]["code"] == "VALIDATION_ERROR"

    async def test_tc_sch_004_three_report_templates_exact_accuracy_against_seed_db(self, api_client):
        headers = build_signed_headers("qa_admin")

        async def _create_and_run(template_code: str, params: dict):
            rp = await api_client.post(
                "/internal/v1/schedules/propose",
                json={
                    "operation": "CREATE",
                    "name": f"QA {template_code}",
                    "template_code": template_code,
                    "cron_expr": "0 8 * * *",
                    "params": params,
                },
                headers=headers,
            )
            assert rp.status_code == 200
            aid = rp.json()["pending_action"]["action_id"]
            rc = await api_client.post(f"/internal/v1/actions/{aid}/confirm", headers=headers)
            assert rc.status_code == 200
            sid = rc.json()["result"]["schedule"]["id"]
            rr = await api_client.post(f"/internal/v1/schedules/{sid}/run", headers=headers)
            assert rr.status_code == 200
            return rr.json()["run"]

        # 1. REPORT_LAB_VOLUME: Seed DB has EXACTLY 50 samples, 50 analyses (Hematology 20, Biochemistry 18, Microbiology 12)
        vol_run = await _create_and_run("REPORT_LAB_VOLUME", {"days": 7})
        assert vol_run["status"] == "SUCCESS"
        assert vol_run["metrics"]["total_samples"] == 50
        assert vol_run["metrics"]["total_tests"] == 50
        assert vol_run["metrics"]["top_unit"] == "Hematology"
        assert vol_run["artifact_path"]
        # Downloadable artifact check
        dl1 = await api_client.get(f"/internal/v1/exports/{vol_run['artifact_path']}?format=csv", headers=headers)
        assert dl1.status_code == 200

        # 2. REPORT_TAT_SUMMARY: Seed DB has completed tests with exact TATs:
        #    CBC=4.0h, HGB=4.0h, LFT=6.0h, K=6.0h, =SUM(1,1)=6.0h, ZH=6.0h, BCX=20.0h
        #    Average across the 7 distinct tests = (4+4+6+6+6+6+20)/7 = 52/7 = 7.43h, max P90 = 20.0h
        tat_run = await _create_and_run("REPORT_TAT_SUMMARY", {"days": 7})
        assert tat_run["status"] == "SUCCESS"
        assert tat_run["metrics"]["max_p90_hours"] == 20.0
        assert abs(tat_run["metrics"]["avg_tat_hours"] - round(52.0 / 7.0, 2)) < 0.01
        assert tat_run["artifact_path"]

        # 3. REPORT_PENDING_VALIDATION: Seed DB has EXACTLY 6 pending validation (2 Hem + 3 Bio + 1 Micro)
        pv_run = await _create_and_run("REPORT_PENDING_VALIDATION", {})
        assert pv_run["status"] == "SUCCESS"
        assert pv_run["metrics"]["pending_count"] == 6
        assert pv_run["artifact_path"]

    async def test_tc_sch_005_three_monitor_templates_anomaly_detection(self, api_client):
        headers = build_signed_headers("qa_admin")

        async def _run_monitor(template_code: str, params: dict):
            rp = await api_client.post(
                "/internal/v1/schedules/propose",
                json={
                    "operation": "CREATE",
                    "name": f"QA {template_code}",
                    "template_code": template_code,
                    "cron_expr": "0 * * * *",
                    "params": params,
                },
                headers=headers,
            )
            aid = rp.json()["pending_action"]["action_id"]
            rc = await api_client.post(f"/internal/v1/actions/{aid}/confirm", headers=headers)
            sid = rc.json()["result"]["schedule"]["id"]
            rr = await api_client.post(f"/internal/v1/schedules/{sid}/run", headers=headers)
            return rr.json()["run"]

        # 1. MONITOR_OVERDUE_TESTS: Seed DB has EXACTLY 3 overdue >24h (30h, 36h, 50h)
        r_ov = await _run_monitor("MONITOR_OVERDUE_TESTS", {"threshold_hours": 24})
        assert r_ov["status"] == "SUCCESS"
        assert r_ov["metrics"]["overdue_count"] == 3
        assert r_ov["severity"] in ("WARNING", "CRITICAL")

        # 2. MONITOR_ABNORMAL_RESULTS: Seed DB has EXACTLY 2 abnormal results
        r_ab = await _run_monitor("MONITOR_ABNORMAL_RESULTS", {"days": 7})
        assert r_ab["status"] == "SUCCESS"
        assert r_ab["metrics"]["abnormal_count"] == 2
        assert r_ab["severity"] in ("WARNING", "CRITICAL")

        # 3. MONITOR_OPEN_NONCONFORMITIES: Seed DB has EXACTLY 1 open NCE > 7 days
        r_nce = await _run_monitor("MONITOR_OPEN_NONCONFORMITIES", {"threshold_days": 7})
        assert r_nce["status"] == "SUCCESS"
        assert r_nce["metrics"]["open_nce_count"] == 1
        assert r_nce["severity"] in ("WARNING", "CRITICAL")

        # Verify 3 WARNING/CRITICAL in-app notifications were created
        r_notifs = await api_client.get("/internal/v1/notifications", headers=headers)
        assert r_notifs.status_code == 200
        assert r_notifs.json()["unread_count"] == 3
        assert all(n["severity"] in ("WARNING", "CRITICAL") for n in r_notifs.json()["notifications"])

    async def test_tc_sch_006_run_now_manual_trigger_preserves_next_run_at(
        self, api_client, pg_superuser_engine
    ):
        headers = build_signed_headers("qa_admin")
        rp = await api_client.post(
            "/internal/v1/schedules/propose",
            json={
                "operation": "CREATE",
                "name": "Manual Run Test",
                "template_code": "REPORT_LAB_VOLUME",
                "cron_expr": "0 8 * * 1",
            },
            headers=headers,
        )
        aid = rp.json()["pending_action"]["action_id"]
        rc = await api_client.post(f"/internal/v1/actions/{aid}/confirm", headers=headers)
        sch = rc.json()["result"]["schedule"]
        sid = sch["id"]

        # Set a known distinctive future next_run_at in DB to verify MANUAL Run Now does NOT overwrite it
        fixed_next_run = "2030-01-07T08:00:00+00:00"
        with pg_superuser_engine.begin() as conn:
            conn.execute(
                text("UPDATE agent_meta.schedules SET next_run_at = :ts WHERE id = :sid"),
                {"ts": fixed_next_run, "sid": sid},
            )

        rr = await api_client.post(f"/internal/v1/schedules/{sid}/run", headers=headers)
        assert rr.status_code == 200
        run_obj = rr.json()["run"]
        assert run_obj["triggered_by"] == "MANUAL"
        assert run_obj["status"] == "SUCCESS"

        # Check runs list
        runs_resp = await api_client.get(f"/internal/v1/schedules/{sid}/runs", headers=headers)
        assert runs_resp.status_code == 200
        assert len(runs_resp.json()["runs"]) == 1
        assert runs_resp.json()["runs"][0]["triggered_by"] == "MANUAL"

        # Spec TC-SCH-006: Manual Run Now MUST NOT alter original scheduled next_run_at
        sch_list = await api_client.get("/internal/v1/schedules", headers=headers)
        updated_sch = next(s for s in sch_list.json()["schedules"] if s["id"] == sid)
        # Compare the INSTANT, not the string: next_run_at is a timestamptz and the API serialises it
        # with the DB session's UTC offset (e.g. "+08:00" when PostgreSQL runs in Asia/Taipei), so the
        # same moment can be rendered as 08:00+00:00 or 16:00+08:00.
        actual_next_run = datetime.fromisoformat(updated_sch["next_run_at"])
        assert actual_next_run.tzinfo is not None, "next_run_at must be timezone-aware"
        assert actual_next_run == datetime.fromisoformat(fixed_next_run), (
            f"TC-SCH-006 violation: MANUAL Run Now altered next_run_at from {fixed_next_run} "
            f"to {updated_sch['next_run_at']}"
        )

    async def test_tc_sch_007_pause_resume_and_soft_delete_schedule(self, api_client, qa_app, pg_superuser_engine):
        headers = build_signed_headers("qa_admin")
        # Create
        rp = await api_client.post(
            "/internal/v1/schedules/propose",
            json={
                "operation": "CREATE",
                "name": "Lifecycle Schedule",
                "template_code": "REPORT_LAB_VOLUME",
                "cron_expr": "0 8 * * *",
            },
            headers=headers,
        )
        sid = (
            await api_client.post(
                f"/internal/v1/actions/{rp.json()['pending_action']['action_id']}/confirm",
                headers=headers,
            )
        ).json()["result"]["schedule"]["id"]
        assert qa_app.state.scheduler._scheduler.get_job(f"schedule_{sid}") is not None

        # Pause via HITL
        r_pause_p = await api_client.post(
            "/internal/v1/schedules/propose",
            json={"operation": "TOGGLE", "schedule_id": sid, "status": "PAUSED"},
            headers=headers,
        )
        r_pause_c = await api_client.post(
            f"/internal/v1/actions/{r_pause_p.json()['pending_action']['action_id']}/confirm",
            headers=headers,
        )
        assert r_pause_c.status_code == 200
        assert r_pause_c.json()["result"]["schedule"]["status"] == "PAUSED"
        assert qa_app.state.scheduler._scheduler.get_job(f"schedule_{sid}") is None

        # Resume via HITL
        r_res_p = await api_client.post(
            "/internal/v1/schedules/propose",
            json={"operation": "TOGGLE", "schedule_id": sid, "status": "ACTIVE"},
            headers=headers,
        )
        r_res_c = await api_client.post(
            f"/internal/v1/actions/{r_res_p.json()['pending_action']['action_id']}/confirm",
            headers=headers,
        )
        assert r_res_c.status_code == 200
        assert r_res_c.json()["result"]["schedule"]["status"] == "ACTIVE"
        assert qa_app.state.scheduler._scheduler.get_job(f"schedule_{sid}") is not None

        # Delete via HITL -> soft deleted as DELETED
        r_del_p = await api_client.post(
            "/internal/v1/schedules/propose",
            json={"operation": "DELETE", "schedule_id": sid},
            headers=headers,
        )
        r_del_c = await api_client.post(
            f"/internal/v1/actions/{r_del_p.json()['pending_action']['action_id']}/confirm",
            headers=headers,
        )
        assert r_del_c.status_code == 200
        assert qa_app.state.scheduler._scheduler.get_job(f"schedule_{sid}") is None

        with pg_superuser_engine.connect() as conn:
            status = conn.execute(
                text("SELECT status FROM agent_meta.schedules WHERE id = :sid"), {"sid": sid}
            ).scalar()
        assert status == "DELETED"

        # Deleted schedule cannot be run anymore
        r_run_deleted = await api_client.post(f"/internal/v1/schedules/{sid}/run", headers=headers)
        assert r_run_deleted.status_code == 404

    async def test_tc_sch_008_schedule_failure_recorded_and_isolated(self, api_client, qa_app, monkeypatch):
        headers = build_signed_headers("qa_admin")

        # Create 2 schedules: A will fail due to simulated transient DB error, B should still succeed
        async def _mk(name):
            rp = await api_client.post(
                "/internal/v1/schedules/propose",
                json={
                    "operation": "CREATE",
                    "name": name,
                    "template_code": "REPORT_LAB_VOLUME",
                    "cron_expr": "0 8 * * *",
                },
                headers=headers,
            )
            rc = await api_client.post(
                f"/internal/v1/actions/{rp.json()['pending_action']['action_id']}/confirm",
                headers=headers,
            )
            return rc.json()["result"]["schedule"]["id"]

        sid_fail = await _mk("Failing Schedule")
        sid_ok = await _mk("Healthy Schedule")

        orig_run_template = qa_app.state.analytics.run_template
        call_state = {"fail_once": True}

        def flaky_run_template(*args, **kwargs):
            if call_state["fail_once"]:
                call_state["fail_once"] = False
                raise ConnectionError("Simulated transient clinlims DB disconnect")
            return orig_run_template(*args, **kwargs)

        monkeypatch.setattr(qa_app.state.analytics, "run_template", flaky_run_template)

        # Trigger failing schedule -> must NOT crash, must record FAILED + error_message
        r_fail = await api_client.post(f"/internal/v1/schedules/{sid_fail}/run", headers=headers)
        assert r_fail.status_code == 200
        fail_run = r_fail.json()["run"]
        assert fail_run["status"] == "FAILED"
        assert "Simulated transient clinlims DB disconnect" in (fail_run["error_message"] or "")

        # Scheduler main loop still running and sibling schedule succeeds
        assert qa_app.state.scheduler._scheduler.running is True
        r_ok = await api_client.post(f"/internal/v1/schedules/{sid_ok}/run", headers=headers)
        assert r_ok.status_code == 200
        assert r_ok.json()["run"]["status"] == "SUCCESS"
