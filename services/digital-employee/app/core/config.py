from __future__ import annotations

import os
from functools import lru_cache
from typing import List, Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


AUDIT_RETENTION_MIN_YEARS = 6


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "openelis-digital-employee"
    app_version: str = "1.0.0"
    log_level: str = Field(default="INFO", alias="LOG_LEVEL")

    # Bridge authentication (shared with OpenELIS Spring Boot Bridge)
    bridge_shared_secret: str = Field(
        default="dev-only-bridge-secret-change-in-production",
        alias="BRIDGE_SHARED_SECRET",
    )
    bridge_max_skew_seconds: int = Field(default=30, alias="BRIDGE_MAX_SKEW_SECONDS")

    # Database URLs
    database_url: str = Field(
        default="sqlite:///./digital_employee_dev.db",
        alias="DATABASE_URL",
    )
    clinlims_ro_database_url: str = Field(
        default="",
        alias="CLINLIMS_RO_DATABASE_URL",
    )

    # LLM settings
    llm_provider: Literal["mock", "openai_compatible", "gemini", "anthropic"] = Field(
        default="mock",
        alias="LLM_PROVIDER",
    )
    llm_model: str = Field(default="mock-v1", alias="LLM_MODEL")
    llm_base_url: str = Field(default="", alias="LLM_BASE_URL")
    llm_api_key: str = Field(default="", alias="LLM_API_KEY")
    llm_timeout_seconds: float = Field(default=30.0, alias="LLM_TIMEOUT_SECONDS")
    # Comma/space separated host names that are explicitly trusted as LOCAL LLM endpoints
    # (e.g. "llm-gw.hospital.example,.lan.example"). Built-in: localhost, loopback/private IP literals,
    # ollama, vllm, local-llm, *.local, *.internal. DNS answers are never used to decide.
    local_llm_hosts: str = Field(default="", alias="LOCAL_LLM_HOSTS")

    # Clinical Privacy Mode: dev_hybrid | local_only
    deployment_privacy_mode: Literal["dev_hybrid", "local_only"] = Field(
        default="dev_hybrid",
        alias="DEPLOYMENT_PRIVACY_MODE",
    )

    # Analytics & SQL Guard
    sql_statement_timeout_ms: int = Field(default=10000, alias="SQL_STATEMENT_TIMEOUT_MS")
    sql_max_rows: int = Field(default=1000, alias="SQL_MAX_ROWS")

    # HITL
    hitl_action_ttl_seconds: int = Field(default=300, alias="HITL_ACTION_TTL_SECONDS")

    # Scheduler
    enable_scheduler: bool = Field(default=True, alias="ENABLE_SCHEDULER")
    default_timezone: str = Field(default="UTC", alias="DEFAULT_TIMEZONE")
    min_schedule_interval_minutes: int = Field(
        default=5, alias="MIN_SCHEDULE_INTERVAL_MINUTES"
    )
    openelis_bridge_verify_url: str = Field(
        default="", alias="OPENELIS_BRIDGE_VERIFY_URL"
    )

    # Webhook Security & Retry
    webhook_encryption_key: str = Field(default="", alias="WEBHOOK_ENCRYPTION_KEY")
    webhook_allow_http_allowlist: str = Field(
        default="", alias="WEBHOOK_ALLOW_HTTP_ALLOWLIST"
    )
    webhook_allow_internal_allowlist: str = Field(
        default="", alias="WEBHOOK_ALLOW_INTERNAL_ALLOWLIST"
    )
    webhook_retry_backoff_seconds: str = Field(
        default="5,30,120", alias="WEBHOOK_RETRY_BACKOFF_SECONDS"
    )
    webhook_timeout_seconds: float = Field(
        default=10.0, alias="WEBHOOK_TIMEOUT_SECONDS"
    )

    # Exports
    export_dir: str = Field(default="/tmp/oe_de_exports", alias="EXPORT_DIR")

    # Audit retention (H-5). Floor of 6 years: 45 CFR 164.316(b)(2)(i) and 164.530(j)(2).
    # Values below the floor make Settings validation fail (startup refuses). Purge guards and
    # expiry export are Phase 1; this only fixes the configuration contract.
    audit_retention_years: int = Field(default=6, ge=AUDIT_RETENTION_MIN_YEARS, alias="AUDIT_RETENTION_YEARS")

    # Clinical rule check (Phase 0): directory of a micro-synth *small* dataset (SYNTHETIC data only).
    cdss_fixture_dir: str = Field(default="", alias="CDSS_FIXTURE_DIR")

    @property
    def webhook_http_allowlist(self) -> List[str]:
        return [
            item.strip().lower()
            for item in self.webhook_allow_http_allowlist.split(",")
            if item.strip()
        ]

    @property
    def webhook_internal_allowlist(self) -> List[str]:
        return [
            item.strip().lower()
            for item in self.webhook_allow_internal_allowlist.split(",")
            if item.strip()
        ]

    @property
    def webhook_retry_backoffs(self) -> List[float]:
        values: List[float] = []
        for item in self.webhook_retry_backoff_seconds.split(","):
            item = item.strip()
            if not item:
                continue
            try:
                values.append(max(0.0, float(item)))
            except ValueError:
                continue
        return values or [5.0, 30.0, 120.0]


def audit_retention_check(settings: "Settings") -> dict:
    """Internal configuration check (deliberately NOT exposed through /health)."""
    years = int(settings.audit_retention_years)
    return {
        "audit_retention_years": years,
        "minimum_years": AUDIT_RETENTION_MIN_YEARS,
        "ok": years >= AUDIT_RETENTION_MIN_YEARS,
        "basis": ["45 CFR 164.316(b)(2)(i)", "45 CFR 164.530(j)(2)"],
    }


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def reload_settings() -> Settings:
    get_settings.cache_clear()
    return get_settings()
