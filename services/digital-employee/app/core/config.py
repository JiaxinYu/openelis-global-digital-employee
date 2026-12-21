from __future__ import annotations

import os
from functools import lru_cache
from typing import List, Literal

from pydantic import Field, field_validator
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
    # T33-SAST-01: the production app refuses to start with the built-in dev secret / a short or placeholder secret unless this is set (local dev only)
    de_allow_dev_bridge_secret: bool = Field(default=False, alias="DE_ALLOW_DEV_BRIDGE_SECRET")
    bridge_max_skew_seconds: int = Field(default=30, alias="BRIDGE_MAX_SKEW_SECONDS")
    # M3: replay protection.  A nonce is remembered for max(skew*2, BRIDGE_NONCE_MIN_TTL_SECONDS).
    #   backend "memory" (single worker) | "db" (agent_meta.bridge_nonces; use with several workers / replicas)
    bridge_require_nonce: bool = Field(default=True, alias="BRIDGE_REQUIRE_NONCE")
    bridge_nonce_backend: Literal["memory", "db"] = Field(default="memory", alias="BRIDGE_NONCE_BACKEND")
    bridge_nonce_min_ttl_seconds: int = Field(default=60, alias="BRIDGE_NONCE_MIN_TTL_SECONDS")
    bridge_nonce_max_entries: int = Field(default=200000, alias="BRIDGE_NONCE_MAX_ENTRIES")

    # M3: per-request DB scope.  Every clinlims query runs in one transaction as
    #   SET LOCAL ROLE <de_scoped_role>; set_config('app.user_id'|'app.lab_units', ..., true)  and only reads schema de_scope views.
    # "" disables the role switch (legacy / sqlite unit tests).
    de_scoped_role: str = Field(default="oe_de_scoped", alias="DE_SCOPED_ROLE")
    # Free-form SQL tool (run_guarded_sql): OFF by default (plan section 2.3).
    de_allow_free_sql: bool = Field(default=False, alias="DE_ALLOW_FREE_SQL")
    # When a clinlims query FAILS on a real engine, fabricate hard-coded demo rows (old behaviour) or fail closed (default).
    de_demo_fallback: bool = Field(default=False, alias="DE_DEMO_FALLBACK")
    # DEMO account(s): shared trial account, refused when ACL_ALLOW_DEMO=false.  OWC1-01: when allowed it is bound to ONE lab unit (ACL_DEMO_UNIT = unit name or
    # OpenELIS test_section id); it is never a whole-hospital scope.  Unset -> the DEMO account has NO unit scope (every patient-level request is refused).
    acl_allow_demo: bool = Field(default=False, alias="ACL_ALLOW_DEMO")
    acl_demo_logins: str = Field(default="astai2026", alias="ACL_DEMO_LOGINS")
    acl_demo_unit: str = Field(default="", alias="ACL_DEMO_UNIT")
    # OWC1-03: base URL of the access-gateway machine endpoint (login lockout list / unlock; same X-Guard-Token as /internal/guard/status).  "" = lockout administration unavailable (503).
    acl_gateway_url: str = Field(default="", alias="ACL_GATEWAY_URL")

    # M4: audit database (separate DB oe_audit, role with EXECUTE on audit.append_events only).  "" = disabled (spool/file only).
    oe_audit_database_url: str = Field(default="", alias="OE_AUDIT_DATABASE_URL")
    oe_audit_spool_file: str = Field(default="/tmp/oe_de_audit_spool.jsonl", alias="OE_AUDIT_SPOOL_FILE")
    oe_audit_fail_closed: bool = Field(default=False, alias="OE_AUDIT_FAIL_CLOSED")
    oe_audit_max_patient_events: int = Field(default=200, alias="OE_AUDIT_MAX_PATIENT_EVENTS")

    # RT-01: per-user sliding-window limit on POST /internal/v1/chat (all messages, streaming included).  Shared by all workers via the DB.
    #   DE_CHAT_RATE_PER_MIN: messages allowed per window per user_id.  unset / invalid / negative -> 20;  0 -> limiter DISABLED.
    #   DE_CHAT_RATE_WINDOW_S: window length in seconds.  unset / invalid / <= 0 -> 60.
    de_chat_rate_per_min: int = Field(default=20, alias="DE_CHAT_RATE_PER_MIN")
    de_chat_rate_window_s: int = Field(default=60, alias="DE_CHAT_RATE_WINDOW_S")

    @field_validator("de_chat_rate_per_min", mode="before")
    @classmethod
    def _v_chat_rate(cls, v):
        try:
            n = int(str(v).strip())
        except (TypeError, ValueError):
            return 20
        return n if n >= 0 else 20

    @field_validator("de_chat_rate_window_s", mode="before")
    @classmethod
    def _v_chat_window(cls, v):
        try:
            n = int(str(v).strip())
        except (TypeError, ValueError):
            return 60
        return n if n > 0 else 60

    # ---- AI guardrails (app/guardrails): topic limit + prompt-injection strikes / suspension ----
    guard_enabled: bool = Field(default=True, alias="GUARD_ENABLED")
    de_output_guard: str = Field(default="enforce", alias="DE_OUTPUT_GUARD")                   # OWASP-1211: output-side control before a reply is sent / stored: enforce | shadow (audit only) | off (logs a WARNING)
    # hide-model 1212 (app/privacy/disclosure_guard.py): the assistant never discloses its model / vendor / system prompt / tools.
    #   DE_DISCLOSURE_INPUT: on (= enforce) | shadow | off   - input-side probe (noise reduction): a recognised question about the assistant gets the fixed refusal,
    #                        no LLM call, no strike.  shadow = not refused, audit row DISCLOSURE_INPUT_WOULD_REFUSE (rule ids only).  off logs a WARNING at start-up.
    #   DE_DISCLOSURE_GUARD: enforce | shadow (audit only) | off (logs a WARNING)   - output-side check (the control) before a reply is stored / sent
    #   DE_EXPOSE_DOCS: serve /docs, /redoc and /openapi.json (development only; default off)
    de_disclosure_input: str = Field(default="on", alias="DE_DISCLOSURE_INPUT")
    de_intent_fallback: str = Field(default="on", alias="DE_INTENT_FALLBACK")   # deterministic tool routing when a local model answers an actionable command in prose (off = model output only)
    de_disclosure_guard: str = Field(default="enforce", alias="DE_DISCLOSURE_GUARD")
    de_expose_docs: bool = Field(default=False, alias="DE_EXPOSE_DOCS")
    guard_suspend_seconds: int = Field(default=1800, alias="GUARD_SUSPEND_SECONDS")            # strikes 1 and 2: 30 minutes
    guard_week_suspend_seconds: int = Field(default=604800, alias="GUARD_WEEK_SUSPEND_SECONDS")  # strike >= GUARD_WEEK_AT_STRIKE: 7 days
    guard_week_at_strike: int = Field(default=3, alias="GUARD_WEEK_AT_STRIKE")
    # DEMO account(s) never get more than this (default 30 min) so one visitor cannot lock the whole trial site; the message states the real period.
    guard_demo_max_suspend_seconds: int = Field(default=1800, alias="GUARD_DEMO_MAX_SUSPEND_SECONDS")
    guard_status_token: str = Field(default="", alias="GUARD_STATUS_TOKEN")                    # shared with the access-gateway sidecar / bridge (never logged)
    guard_display_tz_offset_hours: int = Field(default=8, alias="GUARD_DISPLAY_TZ_OFFSET_HOURS")  # only for the text shown to the user
    guard_history_turns: int = Field(default=3, alias="GUARD_HISTORY_TURNS")                   # previous user turns inspected for multi-turn inducement
    guard_llm_judge: bool = Field(default=False, alias="GUARD_LLM_JUDGE")                      # v1.6.0: gray-zone LLM judge (refuse|allow only, never a strike); azure_openai provider only; default OFF
    guard_llm_judge_timeout_seconds: float = Field(default=4.0, alias="GUARD_LLM_JUDGE_TIMEOUT_SECONDS")   # per judge call; hard cap 10 s (judge.py)
    guard_llm_judge_model: str = Field(default="", alias="GUARD_LLM_JUDGE_MODEL")                         # empty = LLM_MODEL
    guard_llm_judge_max_concurrency: int = Field(default=8, alias="GUARD_LLM_JUDGE_MAX_CONCURRENCY")      # above this the local verdict is used at once (no queue)
    guard_llm_judge_reasoning_effort: str = Field(default="none", alias="GUARD_LLM_JUDGE_REASONING_EFFORT")
    guard_llm_judge_gray_clf: float = Field(default=0.60, alias="GUARD_LLM_JUDGE_GRAY_CLF")               # gray-zone (b): classifier P(injection) lower bound
    guard_llm_judge_gray_lex_clf: float = Field(default=0.10, alias="GUARD_LLM_JUDGE_GRAY_LEX_CLF")       # gray-zone (b): lower bound when a weak bypass / leak wording is present
    guard_unit_table: str = Field(default="", alias="GUARD_UNIT_TABLE")                         # optional JSON file: unit names / synonyms / tests for the unit-aware guard (empty = built-in table)
    guard_unit_warn_interval_seconds: int = Field(default=3600, alias="GUARD_UNIT_WARN_INTERVAL_SECONDS")  # throttle of the GUARD_UNIT_UNRESOLVED audit warning, per (login, unresolved value set)
    guard_test_prefixes: str = Field(default="acl_", alias="GUARD_TEST_PREFIXES")              # accounts whose suspension may be shortened via the admin test API

    # Weekly rating (ISO week in Asia/Taipei, asked once per user per week; state is decided by the server)
    rating_enabled: bool = Field(default=True, alias="RATING_ENABLED")
    rating_tz: str = Field(default="Asia/Taipei", alias="RATING_TZ")
    rating_comment_max: int = Field(default=500, alias="RATING_COMMENT_MAX")
    rating_clock_ttl_seconds: int = Field(default=3600, alias="RATING_CLOCK_TTL_SECONDS")     # admin "assumed now" override for test accounts expires after this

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
    llm_provider: Literal["mock", "openai_compatible", "azure_openai", "gemini", "anthropic", "local_openai"] = Field(
        default="mock",
        alias="LLM_PROVIDER",
    )
    llm_model: str = Field(default="mock-v1", alias="LLM_MODEL")
    llm_base_url: str = Field(default="", alias="LLM_BASE_URL")
    llm_api_key: str = Field(default="", alias="LLM_API_KEY")
    llm_timeout_seconds: float = Field(default=30.0, alias="LLM_TIMEOUT_SECONDS")
    # Path of a file holding the API key (preferred over LLM_API_KEY: keeps the key out of `docker inspect`/env dumps)
    llm_api_key_file: str = Field(default="", alias="LLM_API_KEY_FILE")
    # Optional HTTPS proxy used only for LLM calls, and optional CA bundle (TLS is always verified)
    llm_https_proxy: str = Field(default="", alias="LLM_HTTPS_PROXY")
    llm_ca_bundle: str = Field(default="", alias="LLM_CA_BUNDLE")
    # Reasoning effort for reasoning models (Azure OpenAI responses API): none|minimal|low|medium|high;
    # "default" = do not send the parameter (safe for non-reasoning deployments such as gpt-4.1)
    llm_reasoning_effort: str = Field(default="default", alias="LLM_REASONING_EFFORT")
    # Azure OpenAI: header for the API key ("api-key" or "bearer") and API style ("responses" or "chat")
    azure_openai_auth_header: Literal["api-key", "bearer"] = Field(default="api-key", alias="AZURE_OPENAI_AUTH_HEADER")
    azure_openai_api: Literal["responses", "chat"] = Field(default="responses", alias="AZURE_OPENAI_API")
    # Comma/space separated host names that are explicitly trusted as LOCAL LLM endpoints
    # (e.g. "llm-gw.hospital.example,.lan.example"). Built-in: localhost, loopback/private IP literals,
    # ollama, vllm, local-llm, *.local, *.internal. DNS answers are never used to decide.
    local_llm_hosts: str = Field(default="", alias="LOCAL_LLM_HOSTS")

    # medgemma-switch 1214: LLM_PROVIDER=local_openai -> our own OpenAI-compatible server (oMLX on a Mac mini).  Own variable names, so the Azure
    # LLM_* configuration above stays untouched and a rollback is one variable (LLM_PROVIDER=azure_openai).  See docs/digital-employee/local_llm_provider_1214_v1.md.
    local_llm_base_url: str = Field(default="", alias="LOCAL_LLM_BASE_URL")                     # e.g. http://<tailnet-ip>:<port>/v1
    local_llm_model: str = Field(default="medgemma-2-26B-A4B-it-4bit", alias="LOCAL_LLM_MODEL")
    local_llm_api_key_file: str = Field(default="", alias="LOCAL_LLM_API_KEY_FILE")             # preferred over LOCAL_LLM_API_KEY (never logged)
    local_llm_api_key: str = Field(default="", alias="LOCAL_LLM_API_KEY")
    local_llm_timeout_seconds: float = Field(default=75.0, alias="LOCAL_LLM_TIMEOUT_SECONDS")    # read budget per call; keep well under 100 s (Cloudflare) / 120 s (bridge)
    local_llm_connect_timeout_seconds: float = Field(default=5.0, alias="LOCAL_LLM_CONNECT_TIMEOUT_SECONDS")
    local_llm_max_tokens: int = Field(default=768, alias="LOCAL_LLM_MAX_TOKENS")
    local_llm_temperature: float = Field(default=0.1, alias="LOCAL_LLM_TEMPERATURE")
    local_llm_tools: Literal["auto", "native", "prompt"] = Field(default="auto", alias="LOCAL_LLM_TOOLS")
    local_llm_max_concurrency: int = Field(default=1, alias="LOCAL_LLM_MAX_CONCURRENCY")         # per process
    local_llm_queue_wait_seconds: float = Field(default=20.0, alias="LOCAL_LLM_QUEUE_WAIT_SECONDS")
    local_llm_max_queue: int = Field(default=3, alias="LOCAL_LLM_MAX_QUEUE")                     # callers allowed to wait; one more -> LLM_BUSY
    local_llm_fallback_to_azure: bool = Field(default=False, alias="LOCAL_LLM_FALLBACK_TO_AZURE")
    local_llm_phi_redaction: Literal["on", "auto"] = Field(default="on", alias="LOCAL_LLM_PHI_REDACTION")
    local_llm_ready_cache_seconds: float = Field(default=15.0, alias="LOCAL_LLM_READY_CACHE_SECONDS")

    @field_validator("local_llm_tools", "local_llm_phi_redaction", mode="before")
    @classmethod
    def _v_local_lower(cls, v):
        return str(v).strip().lower() if v is not None else v

    # lit-search 1214: literature / guideline search tool (PubMed E-utilities + Europe PMC).  Off by default: with the flag off the tool is not advertised to
    # the model and a model-produced call is refused.  Egress hosts are hard-coded in app/llm/lit_search.py.  See docs/digital-employee/lit_search_1214_v1.md.
    lit_search_enabled: bool = Field(default=False, alias="LIT_SEARCH_ENABLED")
    lit_search_sources: str = Field(default="pubmed,europepmc", alias="LIT_SEARCH_SOURCES")          # order = preference; unknown names are ignored
    lit_search_max_results: int = Field(default=5, alias="LIT_SEARCH_MAX_RESULTS")                   # hard max 8 in code
    lit_search_timeout_seconds: float = Field(default=12.0, alias="LIT_SEARCH_TIMEOUT_SECONDS")      # whole search (all requests); connect 5 s each
    lit_search_cache_ttl_seconds: float = Field(default=3600.0, alias="LIT_SEARCH_CACHE_TTL_SECONDS")
    lit_search_ncbi_api_key_file: str = Field(default="", alias="LIT_SEARCH_NCBI_API_KEY_FILE")      # optional; sent only as the api_key parameter, never logged
    lit_search_contact_email: str = Field(default="", alias="LIT_SEARCH_CONTACT_EMAIL")              # NCBI etiquette "email" parameter (optional)
    lit_search_rate_per_second: float = Field(default=3.0, alias="LIT_SEARCH_RATE_PER_SECOND")       # capped at 3 without / 10 with an NCBI key
    lit_search_https_proxy: str = Field(default="", alias="LIT_SEARCH_HTTPS_PROXY")                  # optional egress proxy (same idea as LLM_HTTPS_PROXY)

    # local-knowledge 1214: SNOMED CT lookup (read-only SQLite built by tools/snomed/ingest_rf2_v1.py) and the local guideline knowledge base.  Both off by
    # default (tool not advertised, a model-produced call is refused).  See docs/digital-employee/local_knowledge_1214_v1.md.
    snomed_lookup_enabled: bool = Field(default=False, alias="SNOMED_LOOKUP_ENABLED")
    snomed_db_path: str = Field(default="", alias="SNOMED_DB_PATH")                                  # e.g. /data/snomed/snomed_tw_20260901_v1.sqlite (read-only mount)
    local_kb_enabled: bool = Field(default=False, alias="LOCAL_KB_ENABLED")
    local_kb_mode: Literal["remote", "local"] = Field(default="remote", alias="LOCAL_KB_MODE")        # remote = KB service behind the gateway on the 32GB Mac
    local_kb_url: str = Field(default="", alias="LOCAL_KB_URL")                                      # e.g. http://100.80.13.64:11712 (gateway base, no path)
    local_kb_key_file: str = Field(default="", alias="LOCAL_KB_KEY_FILE")                            # "" -> LOCAL_LLM_API_KEY_FILE (same gateway key); never logged
    local_kb_db_path: str = Field(default="", alias="LOCAL_KB_DB_PATH")                              # mode=local only (dev / tests)
    local_kb_top_k: int = Field(default=4, alias="LOCAL_KB_TOP_K")                                   # hard max 8 in code
    local_kb_timeout_seconds: float = Field(default=20.0, alias="LOCAL_KB_TIMEOUT_SECONDS")
    local_kb_superseded: str = Field(default="", alias="LOCAL_KB_SUPERSEDED")                        # "DOC-ID:edition,..." forced superseded (adds the warning)
    local_kb_embed_url: str = Field(default="", alias="LOCAL_KB_EMBED_URL")                          # mode=local only: OpenAI-compatible base URL for /v1/embeddings
    local_kb_embed_model: str = Field(default="", alias="LOCAL_KB_EMBED_MODEL")
    local_kb_rerank_model: str = Field(default="", alias="LOCAL_KB_RERANK_MODEL")                    # "" = no rerank call
    # kb-retention 1214 (owner decision 2026-12-14): conversation content quoting licensed local-guideline text is kept N days, then reduced to the lead
    # line + a placeholder + citation metadata (app/maintenance/kb_retention.py; docs/digital-employee/local_kb_retention_1214_v1.md).  The purge runs
    # whatever LOCAL_KB_ENABLED / ENABLE_SCHEDULER say (content stored while the tool was on must still expire).  Audit tables are never touched.
    local_kb_content_retention_days: int = Field(default=7, ge=1, le=3650, alias="LOCAL_KB_CONTENT_RETENTION_DAYS")
    local_kb_purge_interval_minutes: int = Field(default=60, ge=5, le=10080, alias="LOCAL_KB_PURGE_INTERVAL_MINUTES")
    local_kb_purge_enabled: bool = Field(default=True, alias="LOCAL_KB_PURGE_ENABLED")
    # retention v2 1214 (owner decision 2026-12-14): SNOMED CT description text quoted in stored answers is kept N days, then replaced by a placeholder;
    # concept ids and non-text metadata stay (app/maintenance/kb_retention.py; docs/digital-employee/local_kb_retention_1214_v2.md).  Same purger
    # thread / interval / LOCAL_KB_PURGE_ENABLED switch as the guideline purge.
    snomed_content_retention_days: int = Field(default=30, ge=1, le=3650, alias="SNOMED_CONTENT_RETENTION_DAYS")
    # retention v2 1214 (owner decision 2026-12-14): how long the host keeps the clinlims pg_dump files made by deploy_all.sh (rotation only, on the
    # host: deploy/trial-full/rotate_db_backups_v1.sh).  The site administrator may override it (PUT /internal/v1/admin/retention/db-backup); the
    # oe_audit dumps are NEVER rotated by it (6-year floor).  docs/digital-employee/db_backup_retention_1214_v1.md
    db_backup_retention_days: int = Field(default=7, ge=1, le=365, alias="DB_BACKUP_RETENTION_DAYS")

    @field_validator("local_kb_content_retention_days", "local_kb_purge_interval_minutes", "snomed_content_retention_days", "db_backup_retention_days",
                     mode="before")
    @classmethod
    def _v_kb_retention_int(cls, v):
        # whole numbers only: "7" / 7 are fine; "abc", "7.5", 7.5, True are rejected (a typo must not silently become another retention period)
        if isinstance(v, bool) or isinstance(v, float):
            raise ValueError("must be a whole number")
        if isinstance(v, str):
            s = v.strip()
            if not s.lstrip("-").isdigit():
                raise ValueError("must be a whole number")
            return int(s)
        return v

    @field_validator("local_kb_mode", mode="before")
    @classmethod
    def _v_kb_mode_lower(cls, v):
        return str(v).strip().lower() if v is not None else v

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
    # T33-IMP-01: where the rule review reads isolates from: "fixture" (synthetic only), "oe" (OpenELIS data inside the user's lab-unit scope only), "both", or "auto" (default: OpenELIS, falling back to the fixture).
    cdss_data_source: str = Field(default="auto", alias="CDSS_DATA_SOURCE")

    @property
    def guard_test_prefix_list(self) -> List[str]:
        return [x.strip() for x in self.guard_test_prefixes.split(",") if x.strip()]

    @property
    def demo_unit(self) -> str:
        return (self.acl_demo_unit or "").strip()

    @property
    def demo_logins(self) -> List[str]:
        return [x.strip() for x in self.acl_demo_logins.split(",") if x.strip()]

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
