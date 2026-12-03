-- =============================================================================
-- OpenELIS Global Digital Employee — Migration 001
-- Creates:
--   1. Read-only role `oe_agent_ro` (SELECT only on whitelisted clinlims tables)
--   2. Application role `oe_agent_app` (CRUD on agent_meta tables, INSERT+SELECT
--      ONLY on agent_meta.audit_logs — NO UPDATE / DELETE / TRUNCATE)
--   3. Schema `agent_meta` with all 9 core tables and indexes
--
-- Idempotent: safe to re-run multiple times.
-- =============================================================================

-- 1. Create database roles if they do not exist
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'oe_agent_ro') THEN
        CREATE ROLE oe_agent_ro LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT
            PASSWORD 'oe_agent_ro_change_me';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'oe_agent_app') THEN
        CREATE ROLE oe_agent_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT
            PASSWORD 'oe_agent_app_change_me';
    END IF;
END
$$;

-- Allow both roles to connect to the current database
DO $$
DECLARE
    db_name text := current_database();
BEGIN
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO oe_agent_ro', db_name);
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO oe_agent_app', db_name);
END
$$;

-- 2. Create agent_meta schema (owned by current migration superuser, NOT oe_agent_app,
--    so REVOKE UPDATE/DELETE on audit_logs cannot be bypassed via ownership)
CREATE SCHEMA IF NOT EXISTS agent_meta;
GRANT USAGE ON SCHEMA agent_meta TO oe_agent_app;
REVOKE CREATE ON SCHEMA agent_meta FROM oe_agent_app;
REVOKE ALL ON SCHEMA agent_meta FROM oe_agent_ro;

-- 3. Create the 9 core agent_meta tables

CREATE TABLE IF NOT EXISTS agent_meta.conversations (
    id UUID PRIMARY KEY,
    user_id VARCHAR(64) NOT NULL,
    locale VARCHAR(16) NOT NULL DEFAULT 'en',
    title VARCHAR(255) NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_de_conversations_user_updated
    ON agent_meta.conversations (user_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS agent_meta.messages (
    id UUID PRIMARY KEY,
    conversation_id UUID NOT NULL REFERENCES agent_meta.conversations(id) ON DELETE CASCADE,
    role VARCHAR(32) NOT NULL CHECK (role IN ('user', 'assistant', 'tool', 'system')),
    content TEXT NOT NULL DEFAULT '',
    structured_payload JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_de_messages_conv_created
    ON agent_meta.messages (conversation_id, created_at ASC);

CREATE TABLE IF NOT EXISTS agent_meta.pending_actions (
    id UUID PRIMARY KEY,
    conversation_id UUID REFERENCES agent_meta.conversations(id) ON DELETE SET NULL,
    owner_user_id VARCHAR(64) NOT NULL,
    tier INTEGER NOT NULL CHECK (tier IN (1, 2, 3)),
    action_type VARCHAR(64) NOT NULL,
    summary TEXT NOT NULL,
    payload JSONB NOT NULL,
    payload_hash VARCHAR(64) NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'PENDING'
        CHECK (status IN ('PENDING', 'CONFIRMED', 'REJECTED', 'EXPIRED', 'EXECUTED', 'FAILED')),
    expires_at TIMESTAMPTZ NOT NULL,
    decided_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_de_pending_actions_owner_status
    ON agent_meta.pending_actions (owner_user_id, status, expires_at);

CREATE TABLE IF NOT EXISTS agent_meta.schedules (
    id UUID PRIMARY KEY,
    owner_user_id VARCHAR(64) NOT NULL,
    owner_roles JSONB NOT NULL DEFAULT '[]'::jsonb,
    name VARCHAR(255) NOT NULL,
    template_code VARCHAR(64) NOT NULL,
    cron_expr VARCHAR(64) NOT NULL,
    timezone VARCHAR(64) NOT NULL DEFAULT 'UTC',
    params JSONB NOT NULL DEFAULT '{}'::jsonb,
    webhook_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
    status VARCHAR(32) NOT NULL DEFAULT 'ACTIVE'
        CHECK (status IN ('ACTIVE', 'PAUSED', 'PAUSED_AUTH_REVOKED', 'DELETED')),
    next_run_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_de_schedules_owner_status
    ON agent_meta.schedules (owner_user_id, status);

CREATE TABLE IF NOT EXISTS agent_meta.schedule_runs (
    id UUID PRIMARY KEY,
    schedule_id UUID NOT NULL REFERENCES agent_meta.schedules(id) ON DELETE CASCADE,
    triggered_by VARCHAR(32) NOT NULL CHECK (triggered_by IN ('CRON', 'MANUAL')),
    status VARCHAR(32) NOT NULL CHECK (status IN ('RUNNING', 'SUCCESS', 'FAILED', 'SKIPPED_AUTH')),
    severity VARCHAR(16) NOT NULL DEFAULT 'INFO' CHECK (severity IN ('INFO', 'WARNING', 'CRITICAL')),
    summary TEXT NOT NULL DEFAULT '',
    metrics JSONB NOT NULL DEFAULT '{}'::jsonb,
    artifact_path VARCHAR(512),
    error_message TEXT,
    started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    finished_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_de_schedule_runs_schedule_started
    ON agent_meta.schedule_runs (schedule_id, started_at DESC);

CREATE TABLE IF NOT EXISTS agent_meta.webhooks (
    id UUID PRIMARY KEY,
    owner_user_id VARCHAR(64) NOT NULL,
    name VARCHAR(255) NOT NULL,
    target_url TEXT NOT NULL,
    secret_encrypted TEXT NOT NULL,
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_de_webhooks_owner_enabled
    ON agent_meta.webhooks (owner_user_id, enabled);

CREATE TABLE IF NOT EXISTS agent_meta.webhook_deliveries (
    id UUID PRIMARY KEY,
    webhook_id UUID NOT NULL REFERENCES agent_meta.webhooks(id) ON DELETE CASCADE,
    schedule_run_id UUID REFERENCES agent_meta.schedule_runs(id) ON DELETE SET NULL,
    event_id VARCHAR(64) NOT NULL,
    attempt_count INTEGER NOT NULL DEFAULT 0,
    http_status INTEGER,
    status VARCHAR(32) NOT NULL
        CHECK (status IN ('DELIVERED', 'RETRYING', 'DEAD_LETTER', 'BLOCKED_SSRF')),
    last_error TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    delivered_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_de_webhook_deliveries_webhook_created
    ON agent_meta.webhook_deliveries (webhook_id, created_at DESC);

CREATE TABLE IF NOT EXISTS agent_meta.notifications (
    id UUID PRIMARY KEY,
    recipient_user_id VARCHAR(64) NOT NULL,
    schedule_run_id UUID REFERENCES agent_meta.schedule_runs(id) ON DELETE SET NULL,
    severity VARCHAR(16) NOT NULL DEFAULT 'INFO' CHECK (severity IN ('INFO', 'WARNING', 'CRITICAL')),
    title VARCHAR(255) NOT NULL,
    message TEXT NOT NULL,
    artifact_id VARCHAR(128),
    is_read BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    read_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_de_notifications_recipient_unread
    ON agent_meta.notifications (recipient_user_id, is_read, created_at DESC);

CREATE TABLE IF NOT EXISTS agent_meta.audit_logs (
    id UUID PRIMARY KEY,
    timestamp TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    user_id VARCHAR(64) NOT NULL,
    login_name VARCHAR(128) NOT NULL DEFAULT '',
    user_roles JSONB NOT NULL DEFAULT '[]'::jsonb,
    action_type VARCHAR(64) NOT NULL,
    tier INTEGER NOT NULL CHECK (tier IN (0, 1, 2, 3)),
    tool_name VARCHAR(128),
    input_summary JSONB NOT NULL DEFAULT '{}'::jsonb,
    confirmation_action_id UUID,
    outcome VARCHAR(32) NOT NULL CHECK (outcome IN ('SUCCESS', 'DENIED', 'FAILED')),
    error_code VARCHAR(64),
    duration_ms INTEGER NOT NULL DEFAULT 0,
    client_ip VARCHAR(64)
);
CREATE INDEX IF NOT EXISTS idx_de_audit_logs_ts
    ON agent_meta.audit_logs (timestamp DESC);
CREATE INDEX IF NOT EXISTS idx_de_audit_logs_user_ts
    ON agent_meta.audit_logs (user_id, timestamp DESC);

-- 4. Grant table privileges on agent_meta to oe_agent_app
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE
    agent_meta.conversations,
    agent_meta.messages,
    agent_meta.pending_actions,
    agent_meta.schedules,
    agent_meta.schedule_runs,
    agent_meta.webhooks,
    agent_meta.webhook_deliveries,
    agent_meta.notifications
TO oe_agent_app;

-- Strictly Append-Only privileges on agent_meta.audit_logs:
-- NO UPDATE, NO DELETE, NO TRUNCATE!
REVOKE ALL ON TABLE agent_meta.audit_logs FROM PUBLIC;
REVOKE ALL ON TABLE agent_meta.audit_logs FROM oe_agent_app;
GRANT INSERT, SELECT ON TABLE agent_meta.audit_logs TO oe_agent_app;

-- 5. Grant strictly Read-Only SELECT privileges on whitelisted clinlims tables to oe_agent_ro
DO $$
DECLARE
    tbl text;
    whitelisted_tables text[] := ARRAY[
        'sample',
        'sample_item',
        'analysis',
        'result',
        'test',
        'test_section',
        'type_of_sample',
        'status_of_sample',
        'panel',
        'nc_event',
        'nce_category',
        'nce_type',
        'patient',
        'person',
        'sample_human',
        'organization',
        'sample_organization',
        'localization',
        'localization_value',
        'dictionary',
        'test_result',
        'analyte',
        'system_user',
        'role',
        'system_user_role'
    ];
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.schemata WHERE schema_name = 'clinlims') THEN
        REVOKE ALL ON SCHEMA clinlims FROM oe_agent_ro;
        GRANT USAGE ON SCHEMA clinlims TO oe_agent_ro;

        FOREACH tbl IN ARRAY whitelisted_tables LOOP
            IF EXISTS (
                SELECT 1
                FROM information_schema.tables
                WHERE table_schema = 'clinlims' AND table_name = tbl
            ) THEN
                EXECUTE format('REVOKE ALL ON TABLE clinlims.%I FROM oe_agent_ro', tbl);
                EXECUTE format('GRANT SELECT ON TABLE clinlims.%I TO oe_agent_ro', tbl);
            END IF;
        END LOOP;
    END IF;
END
$$;
