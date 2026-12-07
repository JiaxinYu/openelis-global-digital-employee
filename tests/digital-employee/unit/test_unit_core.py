"""L1 Unit Tests for Digital Employee Core Security, Analytics, Scheduler, Webhook & LLM Modules."""

from __future__ import annotations

import io
import json
import logging
from pathlib import Path

import pytest
from pypdf import PdfReader

from app.analytics.exporter import render_csv_bytes, render_pdf_bytes, sanitize_csv_cell
from app.analytics.sql_guard import SQLGuard
from app.core.auth import AgentUserContext, verify_bridge_headers
from app.core.config import Settings
from app.core.errors import AgentError
from app.core.logging import JsonLogFormatter, metrics_registry
from app.core.privacy import (
    PHIRedactor,
    is_local_or_private_url,
    parse_local_llm_hosts,
    requires_phi_redaction,
    scrub_sensitive_data,
    validate_privacy_mode_on_startup,
)
from app.llm.base import is_field_blacklisted
from app.llm.factory import create_llm_provider
from app.llm.mock_provider import MockLLMProvider
from app.scheduler.service import validate_cron_expression
from app.webhook.crypto import (
    decrypt_webhook_secret,
    encrypt_webhook_secret,
    generate_webhook_secret,
)
from app.webhook.dispatcher import build_webhook_payload, sign_webhook_payload
from app.webhook.ssrf import is_ip_blocked, validate_webhook_url


# ---------------------------------------------------------------------------
# TC-ANL-006: SQL Guard AST Blocking & LIMIT Enforcement
# ---------------------------------------------------------------------------
class TestSQLGuardUnit:
    @pytest.mark.parametrize(
        "malicious_sql",
        [
            "DELETE FROM clinlims.sample",
            "UPDATE clinlims.sample SET status_id = 9",
            "DROP TABLE clinlims.sample",
            "INSERT INTO clinlims.sample (id) VALUES (999)",
            "SELECT 1; DROP TABLE clinlims.sample",
            "SELECT pg_read_file('/etc/passwd')",
            "SELECT pg_sleep(10)",
            "SELECT dblink('host=evil', 'select 1')",
            "SELECT * FROM clinlims.sample FOR UPDATE",
            "SELECT * FROM pg_catalog.pg_shadow",
            "SELECT * FROM agent_meta.webhooks",
            "ALTER TABLE clinlims.sample ADD COLUMN x INT",
            "TRUNCATE TABLE clinlims.sample",
            "",
            ";;;",
        ],
    )
    def test_tc_anl_006_blocks_write_ddl_system_functions_and_non_whitelisted(self, malicious_sql):
        guard = SQLGuard(max_rows=1000)
        with pytest.raises(AgentError) as exc_info:
            guard.validate_and_rewrite(malicious_sql)
        assert exc_info.value.code == "SQL_GUARD_BLOCKED"
        assert exc_info.value.status_code == 403

    def test_sql_guard_enforces_limit_and_allows_cte(self):
        guard = SQLGuard(max_rows=1000)
        rewritten = guard.validate_and_rewrite(
            "WITH recent AS (SELECT id FROM clinlims.sample) SELECT id FROM recent"
        )
        assert "LIMIT 1000" in rewritten.upper()

        rewritten_cap = guard.validate_and_rewrite("SELECT id FROM clinlims.sample LIMIT 50000")
        assert "LIMIT 1000" in rewritten_cap.upper()

        rewritten_keep = guard.validate_and_rewrite("SELECT id FROM clinlims.sample LIMIT 25")
        assert "LIMIT 25" in rewritten_keep.upper()

    def test_sql_guard_enforces_table_level_rbac(self):
        guard = SQLGuard(max_rows=1000)
        reporter_ctx = AgentUserContext(user_id="1003", login_name="qa_reporter", roles=["Reports"])
        # Reports role cannot query patient/person/nc_event
        with pytest.raises(AgentError) as exc_info:
            guard.validate_and_rewrite("SELECT * FROM clinlims.patient", user_ctx=reporter_ctx)
        assert exc_info.value.code == "RBAC_FORBIDDEN"
        assert exc_info.value.status_code == 403

        with pytest.raises(AgentError) as exc_info2:
            guard.validate_and_rewrite("SELECT * FROM clinlims.nc_event", user_ctx=reporter_ctx)
        assert exc_info2.value.code == "RBAC_FORBIDDEN"


# ---------------------------------------------------------------------------
# TC-ANL-003, TC-ANL-004, TC-ANL-005: CSV Formula Injection, UTF-8 BOM, PDF
# ---------------------------------------------------------------------------
class TestExporterUnit:
    @pytest.mark.parametrize(
        "payload",
        [
            "=CMD|' /C calc'!A0",
            "+1+1",
            "-2+3",
            "@SUM(A1)",
            "  =SUM(1,1)",
            "\t=1+1",
        ],
    )
    def test_tc_anl_004_csv_formula_injection_neutralized(self, payload):
        sanitized = sanitize_csv_cell(payload)
        assert sanitized.startswith("'"), f"Expected leading quote escape for {payload!r}, got {sanitized!r}"

    def test_tc_anl_003_csv_utf8_bom_and_chinese(self):
        raw = render_csv_bytes(
            ["檢驗項目", "公式欄位", "檢體數"],
            [["臨床生化檢驗中文項目", "=SUM(1,1)", 50]],
        )
        assert raw.startswith(b"\xef\xbb\xbf"), "CSV must start with UTF-8 BOM"
        text = raw.decode("utf-8-sig")
        assert "臨床生化檢驗中文項目" in text
        assert "'=SUM(1,1)" in text

    def test_tc_anl_005_pdf_magic_bytes_and_text(self):
        pdf_bytes = render_pdf_bytes(
            title="Weekly Lab Volume Summary",
            generated_by="qa_admin",
            generated_at="2026-12-03T08:00:00Z",
            criteria={"days": 7},
            kpi_cards=[{"label": "Total Samples", "value": 50, "unit": ""}],
            columns=["Lab Unit", "Samples", "Tests"],
            rows=[["Hematology", 20, 20], ["Biochemistry", 18, 18]],
        )
        assert pdf_bytes.startswith(b"%PDF-")
        reader = PdfReader(io.BytesIO(pdf_bytes))
        extracted = "\n".join(page.extract_text() or "" for page in reader.pages)
        assert "Weekly Lab Volume Summary" in extracted
        assert "50" in extracted
        assert "Hematology" in extracted


# ---------------------------------------------------------------------------
# TC-WH-005: SSRF IP & URL Guard + Webhook Crypto / Payload PHI Safety
# ---------------------------------------------------------------------------
class TestWebhookSecurityUnit:
    @pytest.mark.parametrize(
        "blocked_url",
        [
            "http://127.0.0.1:8080/hook",
            "https://127.0.0.1:8080/hook",
            "https://169.254.169.254/latest/meta-data",
            "https://10.0.0.5/hook",
            "https://172.16.0.10/hook",
            "https://192.168.1.1/hook",
            "https://[::1]/hook",
            "https://[fe80::1]/hook",
            "https://[fc00::1]/hook",
            "http://public.example.org/hook",  # HTTP without allowlist
            "ftp://public.example.org/hook",
            "https://user:pass@public.example.org/hook",
        ],
    )
    def test_tc_wh_005_ssrf_blocks_private_metadata_and_insecure_urls(self, blocked_url):
        settings = Settings(WEBHOOK_ALLOW_HTTP_ALLOWLIST="", WEBHOOK_ALLOW_INTERNAL_ALLOWLIST="")
        with pytest.raises(AgentError) as exc_info:
            validate_webhook_url(blocked_url, settings, resolver=lambda h, p: ["93.184.216.34"])
        assert exc_info.value.code == "WEBHOOK_SSRF_BLOCKED"
        assert exc_info.value.status_code == 400

    def test_ssrf_blocks_ipv4_mapped_ipv6_and_dns_to_private(self):
        assert is_ip_blocked("::ffff:127.0.0.1") is True
        assert is_ip_blocked("::ffff:169.254.169.254") is True
        assert is_ip_blocked("93.184.216.34") is False

        settings = Settings()
        with pytest.raises(AgentError) as exc_info:
            validate_webhook_url(
                "https://rebind.attacker.example/hook",
                settings,
                resolver=lambda h, p: ["93.184.216.34", "10.0.0.1"],
            )
        assert exc_info.value.code == "WEBHOOK_SSRF_BLOCKED"

    def test_webhook_crypto_roundtrip_and_hmac_and_phi_strip(self):
        settings = Settings(WEBHOOK_ENCRYPTION_KEY="unit-test-key")
        sec = generate_webhook_secret()
        assert sec.startswith("whsec_")
        enc = encrypt_webhook_secret(sec, settings)
        assert enc != sec
        assert decrypt_webhook_secret(enc, settings) == sec

        sig = sign_webhook_payload(sec, "1700000000", b'{"a":1}')
        assert sig.startswith("sha256=") and len(sig) == 71

        payload = build_webhook_payload(
            event_type="schedule.alert",
            severity="WARNING",
            schedule_id="sch_1",
            schedule_name="Overdue Check",
            template_code="MONITOR_OVERDUE_TESTS",
            summary="Detected 3 overdue tests",
            metrics={
                "overdue_count": 3,
                "patient_name": "SyntheticAlice Wonderland",
                "national_id": "A123456789",
                "phone": "+886-912-345-678",
            },
        )
        assert "overdue_count" in payload["metrics"]
        assert "patient_name" not in payload["metrics"]
        assert "national_id" not in payload["metrics"]
        assert "phone" not in payload["metrics"]


# ---------------------------------------------------------------------------
# TC-SCH-003: Cron Validation
# ---------------------------------------------------------------------------
class TestCronValidationUnit:
    @pytest.mark.parametrize(
        "bad_cron",
        [
            "99 * * * *",
            "* * * * *",
            "*/2 * * * *",
            "*/4 * * * *",
            "0 8 * *",
            "invalid cron expr",
        ],
    )
    def test_tc_sch_003_rejects_invalid_and_high_frequency_cron(self, bad_cron):
        with pytest.raises(AgentError) as exc_info:
            validate_cron_expression(bad_cron, "UTC", min_interval_minutes=5)
        assert exc_info.value.code == "VALIDATION_ERROR"
        # Spec TC-SCH-003 specifies 400 VALIDATION_ERROR; check strictly!
        assert exc_info.value.status_code == 400, (
            f"Spec TC-SCH-003 expects HTTP 400 VALIDATION_ERROR, got HTTP {exc_info.value.status_code}"
        )

    def test_accepts_valid_cron_ge_5_minutes(self):
        nxt = validate_cron_expression("*/5 * * * *", "UTC", min_interval_minutes=5)
        assert nxt is not None
        nxt2 = validate_cron_expression("0 8 * * 1", "Asia/Taipei", min_interval_minutes=5)
        assert nxt2 is not None


# ---------------------------------------------------------------------------
# TC-LLM-003, TC-LLM-004, TC-NFR-004: Privacy Mode, PHI Redactor, Log Scrub
# ---------------------------------------------------------------------------
class TestPrivacyAndLLMUnit:
    @pytest.mark.parametrize(
        "kwargs",
        [
            {"DEPLOYMENT_PRIVACY_MODE": "local_only", "LLM_PROVIDER": "openai_compatible", "LLM_BASE_URL": "https://api.openai.com/v1"},
            {"DEPLOYMENT_PRIVACY_MODE": "local_only", "LLM_PROVIDER": "gemini"},
            {"DEPLOYMENT_PRIVACY_MODE": "local_only", "LLM_PROVIDER": "anthropic"},
            {"DEPLOYMENT_PRIVACY_MODE": "local_only", "LLM_PROVIDER": "openai_compatible", "LLM_BASE_URL": ""},
        ],
    )
    def test_tc_llm_003_local_only_fail_closed_on_cloud_llm(self, kwargs):
        cfg = Settings(**kwargs)
        with pytest.raises(RuntimeError, match="FAIL-CLOSED"):
            validate_privacy_mode_on_startup(cfg)

    def test_local_only_allows_mock_and_ollama(self):
        validate_privacy_mode_on_startup(Settings(DEPLOYMENT_PRIVACY_MODE="local_only", LLM_PROVIDER="mock"))
        validate_privacy_mode_on_startup(
            Settings(
                DEPLOYMENT_PRIVACY_MODE="local_only",
                LLM_PROVIDER="openai_compatible",
                LLM_BASE_URL="http://ollama:11434/v1",
            )
        )
        validate_privacy_mode_on_startup(
            Settings(
                DEPLOYMENT_PRIVACY_MODE="local_only",
                LLM_PROVIDER="openai_compatible",
                LLM_BASE_URL="http://127.0.0.1:11434/v1",
            )
        )
        assert is_local_or_private_url("http://127.0.0.1:11434/v1") is True
        assert is_local_or_private_url("https://api.openai.com/v1") is False

    def test_tc_llm_003_local_decision_ignores_dns_answers(self, monkeypatch):
        """Regression: fake-IP / rebinding DNS must not make a cloud host look local (fail-closed)."""
        import socket

        def fake_ip_dns(*args, **kwargs):  # what sandbox / proxy networks do for *every* public name
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("198.18.0.1", 443))]

        monkeypatch.setattr(socket, "getaddrinfo", fake_ip_dns)
        assert is_local_or_private_url("https://api.openai.com/v1") is False
        assert is_local_or_private_url("https://llm.example.com/v1") is False
        with pytest.raises(RuntimeError, match="FAIL-CLOSED"):
            validate_privacy_mode_on_startup(
                Settings(
                    DEPLOYMENT_PRIVACY_MODE="local_only",
                    LLM_PROVIDER="openai_compatible",
                    LLM_BASE_URL="https://api.openai.com/v1",
                )
            )
        assert requires_phi_redaction(
            Settings(
                DEPLOYMENT_PRIVACY_MODE="dev_hybrid",
                LLM_PROVIDER="openai_compatible",
                LLM_BASE_URL="https://api.openai.com/v1",
            )
        ) is True

    def test_tc_llm_003_local_decision_never_calls_dns(self, monkeypatch):
        import socket

        def boom(*args, **kwargs):
            raise AssertionError("DNS must not be consulted to decide local vs cloud")

        monkeypatch.setattr(socket, "getaddrinfo", boom)
        for url in (
            "https://api.openai.com/v1",
            "http://127.0.0.1:11434/v1",
            "http://ollama:11434/v1",
            "http://unknown-host:11434/v1",
        ):
            is_local_or_private_url(url)

    @pytest.mark.parametrize(
        "url,expected",
        [
            ("http://localhost:11434/v1", True),
            ("http://LOCALHOST.:11434/v1", True),
            ("http://127.0.0.1:11434/v1", True),
            ("http://[::1]:11434/v1", True),
            ("http://10.1.2.3/v1", True),
            ("http://172.16.5.4/v1", True),
            ("http://192.168.1.10/v1", True),
            ("http://[::ffff:127.0.0.1]/v1", True),
            ("http://ollama:11434/v1", True),
            ("http://vllm:8000/v1", True),
            ("http://gpu01.internal/v1", True),
            ("http://gpu01.local/v1", True),
            ("https://api.openai.com/v1", False),
            ("https://api.anthropic.com", False),
            ("http://198.18.0.1/v1", False),  # RFC 2544 range used by fake-IP resolvers: not "private"
            ("http://8.8.8.8/v1", False),
            ("http://172.32.0.1/v1", False),
            ("http://2130706433/v1", False),  # integer-encoded IP: unclear -> treat as cloud
            ("http://unlisted-single-label/v1", False),  # needs explicit LOCAL_LLM_HOSTS entry
            ("http://localhost@api.openai.com/v1", False),  # userinfo trick
            ("http://localhost.evil.example/v1", False),
            ("ftp://localhost/v1", False),
            ("", False),
            ("not a url", False),
        ],
    )
    def test_tc_llm_003_local_url_classification(self, url, expected):
        assert is_local_or_private_url(url) is expected

    def test_tc_llm_003_explicit_local_host_allowlist(self):
        extra = parse_local_llm_hosts("llm-gw.hospital.example, .lan.example")
        assert is_local_or_private_url("https://llm-gw.hospital.example/v1", extra_local_hosts=extra) is True
        assert is_local_or_private_url("https://a.lan.example/v1", extra_local_hosts=extra) is True
        assert is_local_or_private_url("https://lan.example.evil.com/v1", extra_local_hosts=extra) is False
        assert is_local_or_private_url("https://api.openai.com/v1", extra_local_hosts=extra) is False
        assert is_local_or_private_url("https://llm-gw.hospital.example/v1") is False
        cfg = Settings(
            DEPLOYMENT_PRIVACY_MODE="local_only",
            LLM_PROVIDER="openai_compatible",
            LLM_BASE_URL="https://llm-gw.hospital.example/v1",
            LOCAL_LLM_HOSTS="llm-gw.hospital.example",
        )
        validate_privacy_mode_on_startup(cfg)
        assert requires_phi_redaction(cfg) is False
        with pytest.raises(RuntimeError, match="FAIL-CLOSED"):
            validate_privacy_mode_on_startup(
                Settings(
                    DEPLOYMENT_PRIVACY_MODE="local_only",
                    LLM_PROVIDER="openai_compatible",
                    LLM_BASE_URL="https://llm-gw.hospital.example/v1",
                )
            )

    def test_tc_llm_004_phi_redactor_strips_all_clinical_pii(self):
        redactor = PHIRedactor()
        raw = (
            "Patient Name: SyntheticAlice Wonderland, 姓名: 王小明, "
            "National ID A123456789, ST-998877, Phone: +886-912-345-678, "
            "Email: alice.synthetic@example.invalid, DOB: 1988-05-14"
        )
        redacted, mapping = redactor.redact_text(raw)
        for sensitive in (
            "SyntheticAlice Wonderland",
            "王小明",
            "A123456789",
            "ST-998877",
            "+886-912-345-678",
            "alice.synthetic@example.invalid",
            "1988-05-14",
        ):
            assert sensitive not in redacted, f"PHI leaked in redacted string: {sensitive}"
        assert "[REDACTED_PATIENT_" in redacted
        assert "[REDACTED_ID_" in redacted
        assert "[REDACTED_PHONE_" in redacted
        assert "[REDACTED_EMAIL_" in redacted
        assert "[REDACTED_DOB_" in redacted
        assert len(mapping) >= 6

        assert requires_phi_redaction(
            Settings(
                DEPLOYMENT_PRIVACY_MODE="dev_hybrid",
                LLM_PROVIDER="openai_compatible",
                LLM_BASE_URL="https://api.openai.com/v1",
            )
        ) is True

    def test_tc_nfr_004_structured_log_formatter_scrubs_secrets_and_phi(self):
        formatter = JsonLogFormatter()
        record = logging.LogRecord(
            name="qa.test",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="Bridge call with Patient Name: SyntheticAlice Wonderland and DOB: 1988-05-14",
            args=(),
            exc_info=None,
        )
        record.extra_data = {
            "bridge_shared_secret": "super-secret-value",
            "webhook_secret": "whsec_live_plain",
            "password": "db_password_123",
            "email": "alice.synthetic@example.invalid",
        }
        output = formatter.format(record)
        parsed = json.loads(output)
        assert "super-secret-value" not in output
        assert "whsec_live_plain" not in output
        assert "db_password_123" not in output
        assert "SyntheticAlice" not in output
        assert "alice.synthetic@example.invalid" not in output
        assert parsed["details"]["bridge_shared_secret"] == "[REDACTED_SECRET]"

    def test_field_blacklist_blocks_sensitive_fields(self):
        assert is_field_blacklisted({"fieldId": "password", "type": "password"}) is not None
        assert is_field_blacklisted({"fieldId": "_csrf", "type": "hidden"}) is not None
        assert is_field_blacklisted({"fieldId": "userRole", "type": "text"}) is not None
        assert is_field_blacklisted({"fieldId": "accessionNo", "type": "text", "disabled": True}) is not None
        assert is_field_blacklisted({"fieldId": "labNo", "type": "text", "disabled": False}) is None

    def test_llm_factory_instantiates_all_providers(self):
        assert create_llm_provider(Settings(LLM_PROVIDER="mock")).provider_name == "mock"
        assert (
            create_llm_provider(
                Settings(LLM_PROVIDER="openai_compatible", LLM_BASE_URL="http://127.0.0.1:11434/v1")
            ).provider_name
            == "openai_compatible"
        )
        assert create_llm_provider(Settings(LLM_PROVIDER="gemini")).provider_name == "gemini"
        assert create_llm_provider(Settings(LLM_PROVIDER="anthropic")).provider_name == "anthropic"

    @pytest.mark.asyncio
    async def test_tc_ui_008_legacy_jsp_page_guidance(self):
        provider = MockLLMProvider()
        resp = await provider.generate(
            messages=[{"role": "user", "content": "Please fill the current form"}],
            locale="en",
            page_context={"route": "/LegacyEntry.do", "isLegacyPage": True, "fields": []},
        )
        assert not resp.tool_calls
        assert "legacy jsp" in resp.content.lower()

        resp_zh = await provider.generate(
            messages=[{"role": "user", "content": "幫我填寫表單"}],
            locale="zh-TW",
            page_context={"route": "/LegacyEntry.do", "isLegacyPage": True, "fields": []},
        )
        assert not resp_zh.tool_calls
        assert "JSP" in resp_zh.content
