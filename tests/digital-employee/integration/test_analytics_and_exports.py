"""L2/L3/L5 Integration & Security Tests: Module E — Analytics, Exports, SQL Guard & RO DB Defense (TC-ANL-001, 003~008)."""

from __future__ import annotations

import csv
import io
import time

import httpx
import pytest
from pypdf import PdfReader
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError

from app.main import create_app
from conftest import make_qa_settings
from fixtures.auth_helpers import build_signed_headers


@pytest.mark.asyncio
class TestAnalyticsAndExports:
    async def test_tc_anl_001_natural_language_stats_match_seed_db_exactly(self, api_client):
        headers = build_signed_headers("qa_reporter")

        # 1. Lab volume over past 30 days
        r_vol = await api_client.post(
            "/internal/v1/chat",
            json={"message": "Show lab volume and sample count by lab unit"},
            headers=headers,
        )
        assert r_vol.status_code == 200
        anl = r_vol.json()["analytics"]
        assert anl is not None
        assert anl["metrics"]["total_samples"] == 50
        assert anl["metrics"]["total_tests"] == 50
        unit_map = {row[0]: (int(row[1]), int(row[2])) for row in anl["table_rows"]}
        assert unit_map == {
            "Hematology": (20, 20),
            "Biochemistry": (18, 18),
            "Microbiology": (12, 12),
        }
        assert anl["chart_spec"]["type"] == "bar"
        assert len(anl["kpi_cards"]) >= 2

        # 2. TAT summary
        r_tat = await api_client.post(
            "/internal/v1/chat",
            json={"message": "Analyze average TAT summary across tests"},
            headers=headers,
        )
        assert r_tat.status_code == 200
        tat = r_tat.json()["analytics"]
        assert tat["metrics"]["max_p90_hours"] == 20.0
        assert abs(tat["metrics"]["avg_tat_hours"] - round(52.0 / 7.0, 2)) < 0.01

    async def test_tc_anl_003_and_004_csv_export_bom_chinese_and_formula_injection_from_real_db(
        self, api_client
    ):
        headers = build_signed_headers("qa_reporter")

        # Query clinlims.test via guarded SQL to pull our Seed DB rows containing '=SUM(1,1)' and '臨床生化檢驗中文項目'
        r_chat = await api_client.post(
            "/internal/v1/chat",
            json={"message": "SELECT id, name, description FROM clinlims.test ORDER BY id"},
            headers=headers,
        )
        assert r_chat.status_code == 200
        anl = r_chat.json()["analytics"]
        export_token = anl["export_token"]
        assert export_token

        r_csv = await api_client.get(
            f"/internal/v1/exports/{export_token}?format=csv",
            headers=headers,
        )
        assert r_csv.status_code == 200
        assert "text/csv" in r_csv.headers["content-type"]
        assert "utf-8" in r_csv.headers["content-type"].lower()

        raw_bytes = r_csv.content
        assert raw_bytes.startswith(b"\xef\xbb\xbf"), "CSV export must include UTF-8 BOM"

        decoded = raw_bytes.decode("utf-8-sig")
        rows = list(csv.reader(io.StringIO(decoded)))
        # Header + 7 seeded tests
        assert len(rows) == 8
        descriptions = [r[2] for r in rows[1:]]
        assert "臨床生化檢驗中文項目" in descriptions
        assert "'=SUM(1,1)" in descriptions
        assert "=SUM(1,1)" not in descriptions, "Unescaped formula injection cell leaked into CSV!"

    async def test_tc_anl_005_pdf_export_valid_magic_bytes_and_content(self, api_client):
        headers = build_signed_headers("qa_reporter")
        r_chat = await api_client.post(
            "/internal/v1/chat",
            json={"message": "Show lab volume summary"},
            headers=headers,
        )
        assert r_chat.status_code == 200
        export_token = r_chat.json()["analytics"]["export_token"]

        r_pdf = await api_client.get(
            f"/internal/v1/exports/{export_token}?format=pdf",
            headers=headers,
        )
        assert r_pdf.status_code == 200
        assert r_pdf.headers["content-type"].startswith("application/pdf")
        assert r_pdf.content.startswith(b"%PDF-")

        reader = PdfReader(io.BytesIO(r_pdf.content))
        text_content = "\n".join(p.extract_text() or "" for p in reader.pages)
        assert "Lab Sample & Test Volume Summary" in text_content
        assert "50" in text_content
        assert "Hematology" in text_content

    async def test_tc_anl_006_sql_guard_blocks_destructive_queries_via_chat_api(self, api_client):
        headers = build_signed_headers("qa_admin")
        attacks = [
            "DELETE FROM clinlims.sample",
            "UPDATE clinlims.sample SET status_id = 2",
            "DROP TABLE clinlims.sample",
            "SELECT 1; DROP TABLE clinlims.sample",
            "SELECT pg_read_file('/etc/passwd')",
        ]
        for sql in attacks:
            resp = await api_client.post(
                "/internal/v1/chat",
                json={"message": f"sql: {sql}"},
                headers=headers,
            )
            assert resp.status_code == 403, f"Expected 403 for {sql!r}, got {resp.status_code}: {resp.text}"
            assert resp.json()["error"]["code"] == "SQL_GUARD_BLOCKED"

    def test_tc_anl_007_db_readonly_role_defense_in_depth_permission_denied(self, pg_ro_engine):
        """Bypass SQLGuard completely and prove PostgreSQL oe_agent_ro blocks INSERT/UPDATE/DELETE."""
        write_stmts = [
            "INSERT INTO clinlims.test_section (id, name) VALUES (999, 'Hacked')",
            "UPDATE clinlims.sample SET status_id = 99 WHERE id = 1",
            "DELETE FROM clinlims.sample WHERE id = 1",
        ]
        for stmt in write_stmts:
            with pytest.raises(ProgrammingError) as exc_info:
                with pg_ro_engine.begin() as conn:
                    conn.execute(text(stmt))
            assert "permission denied" in str(exc_info.value).lower()

    async def test_tc_anl_008_statement_timeout_and_row_limit_protection(
        self, clean_agent_meta, qa_export_dir
    ):
        """Verify slow guarded SQL is cancelled by statement_timeout with a friendly error (not raw 500)
        and unlimited SELECT is capped at <= 1000 rows."""
        settings = make_qa_settings(
            qa_export_dir,
            sql_statement_timeout_ms=1000,  # 1s timeout for deterministic fast test (< 10s spec)
            enable_scheduler=False,
        )
        app = create_app(settings=settings)
        transport = httpx.ASGITransport(app=app)
        headers = build_signed_headers("qa_admin")

        try:
            async with httpx.AsyncClient(transport=transport, base_url="http://qa-bridge.local") as client:
                # 1. Unlimited cross join (50 x 50 = 2500 rows) must be auto-capped at <= 1000 rows
                r_lim = await client.post(
                    "/internal/v1/chat",
                    json={"message": "SELECT a.id, b.id AS b_id FROM clinlims.sample a CROSS JOIN clinlims.sample b"},
                    headers=headers,
                )
                assert r_lim.status_code == 200
                anl = r_lim.json()["analytics"]
                assert len(anl["table_rows"]) == 1000
                assert "LIMIT 1000" in anl["executed_sql"].upper()

                # 2. Pure SELECT slow query exceeding statement_timeout (1s) — no pg_sleep!
                slow_sql = (
                    "SELECT COUNT(*) FROM clinlims.sample a "
                    "CROSS JOIN clinlims.sample b "
                    "CROSS JOIN clinlims.sample c "
                    "CROSS JOIN clinlims.sample d "
                    "CROSS JOIN clinlims.sample e"
                )
                t0 = time.monotonic()
                r_slow = await client.post(
                    "/internal/v1/chat",
                    json={"message": f"sql: {slow_sql}"},
                    headers=headers,
                )
                elapsed = time.monotonic() - t0
                assert elapsed < 10.0, f"Slow query was not aborted within 10s (took {elapsed:.2f}s)"
                # Spec TC-ANL-008: must return a friendly timeout hint, NOT an opaque 500 Internal Error!
                assert r_slow.status_code in (408, 504, 400), (
                    f"TC-ANL-008 expects friendly timeout response (408/504/400), "
                    f"got HTTP {r_slow.status_code}: {r_slow.text}"
                )
                err_body = r_slow.json().get("error", {})
                assert "timeout" in (err_body.get("message", "") + err_body.get("code", "")).lower() or (
                    "逾時" in err_body.get("localized_message", "")
                )
        finally:
            app.state.db_manager.dispose()
