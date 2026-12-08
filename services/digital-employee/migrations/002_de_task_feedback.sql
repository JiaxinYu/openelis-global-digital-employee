-- =============================================================================
-- OpenELIS Global Digital Employee — Migration 002 (Phase 0 CDSS)
-- Creates agent_meta.de_task, agent_meta.ai_suggestion, agent_meta.feedback_event.
--   * ai_suggestion  : immutable (INSERT, SELECT only + deny trigger)
--   * feedback_event : append-only hash chain (INSERT, SELECT only + deny triggers
--                      for UPDATE/DELETE/TRUNCATE + chain-linkage guard trigger)
--   * de_task        : "current state" projection (no DELETE for oe_agent_app)
-- Idempotent: app/db/migrate.py re-applies every .sql on each run.
-- No patient identifiers are stored: subject_ref is a random pseudonym.
-- =============================================================================

CREATE TABLE IF NOT EXISTS agent_meta.de_task (
    task_id          UUID PRIMARY KEY,
    task_type        VARCHAR(32) NOT NULL
        CHECK (task_type IN ('AST_REVIEW','MDRO_SCREEN','MDRO_REPORT_DRAFT','CRITICAL_NOTIFY_DRAFT','TAT_OVERDUE','SHIFT_HANDOVER')),
    status           VARCHAR(24) NOT NULL DEFAULT 'new' CHECK (status IN
        ('new','ai_prechecked','assigned','in_review','accepted','modified','rejected',
         'signed','closed','escalated','cancelled')),
    priority         SMALLINT NOT NULL DEFAULT 3,
    subject_ref      VARCHAR(128) NOT NULL,           -- random pseudonym, never an accession / MRN
    subject_type     VARCHAR(24) NOT NULL DEFAULT 'micro_case',
    required_role    VARCHAR(64) NOT NULL DEFAULT 'results',
    assignee_user_id VARCHAR(64),
    created_by       VARCHAR(64) NOT NULL,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    due_at           TIMESTAMPTZ,
    ai_result_id     UUID,
    data_source      VARCHAR(24) NOT NULL DEFAULT 'synthetic_fixture',
    trace_id         VARCHAR(64) NOT NULL,
    version          INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_de_task_status_priority ON agent_meta.de_task (status, priority, due_at);
CREATE INDEX IF NOT EXISTS idx_de_task_assignee ON agent_meta.de_task (assignee_user_id, status);

CREATE TABLE IF NOT EXISTS agent_meta.ai_suggestion (
    suggestion_id      UUID PRIMARY KEY,
    task_id            UUID NOT NULL REFERENCES agent_meta.de_task(task_id),
    created_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    kind               VARCHAR(32) NOT NULL,
    rule_id            VARCHAR(64),
    rule_version       VARCHAR(32),
    breakpoint_version VARCHAR(64),
    model_provider     VARCHAR(64),
    model_name         VARCHAR(128),
    prompt_id          VARCHAR(64),
    content            JSONB NOT NULL,                -- rule codes only; no accession / name / organism
    content_hash       CHAR(64) NOT NULL,
    confidence         VARCHAR(8) NOT NULL DEFAULT 'rule',
    disclaimers        JSONB NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ai_suggestion_task ON agent_meta.ai_suggestion (task_id);

CREATE TABLE IF NOT EXISTS agent_meta.feedback_event (
    seq                 BIGSERIAL PRIMARY KEY,
    event_id            UUID NOT NULL UNIQUE,
    task_id             UUID NOT NULL,
    suggestion_id       UUID,
    subject_ref         VARCHAR(128) NOT NULL,
    occurred_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    kind                VARCHAR(24) NOT NULL CHECK (kind IN
        ('viewed','decision','sign','escalation','handover_ack','comment','dispute','retract')),
    actor_type          VARCHAR(8) NOT NULL CHECK (actor_type IN ('human','system')),
    actor_user_id       VARCHAR(64) NOT NULL,          -- OE staff user id (not a patient)
    actor_roles         JSONB NOT NULL,                -- role snapshot at the time
    suggestion_hash     CHAR(64),
    rule_id             VARCHAR(64),
    rule_version        VARCHAR(32),
    breakpoint_version  VARCHAR(64),
    model_provider      VARCHAR(64),
    model_name          VARCHAR(128),
    model_version       VARCHAR(128),
    prompt_id           VARCHAR(64),
    routing_version     VARCHAR(32),
    decision            VARCHAR(16) CHECK (decision IN ('accept','modify','reject','defer')),
    reason_code         VARCHAR(48),
    free_text           TEXT,                          -- scanned by Safe Harbor detector before insert
    final_content_hash  CHAR(64),
    diff                JSONB,
    latency_ms_from_open INTEGER,
    oe_ref              VARCHAR(64),
    prev_hash           CHAR(64) NOT NULL,
    hash                CHAR(64) NOT NULL,
    CONSTRAINT human_decision CHECK (decision IS NULL OR actor_type = 'human'),
    CONSTRAINT reason_required CHECK (decision IS NULL OR decision NOT IN ('modify','reject') OR reason_code IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS idx_feedback_event_task ON agent_meta.feedback_event (task_id, seq);
CREATE INDEX IF NOT EXISTS idx_feedback_event_rule ON agent_meta.feedback_event (rule_id, rule_version, occurred_at);

-- ---- trigger functions (CREATE OR REPLACE => idempotent) --------------------
CREATE OR REPLACE FUNCTION agent_meta.deny_mutation() RETURNS trigger AS $fn$
BEGIN
    RAISE EXCEPTION 'append-only table: % is not allowed on %', TG_OP, TG_TABLE_NAME;
END;
$fn$ LANGUAGE plpgsql;

-- Serialises writers and refuses a row whose prev_hash / seq does not extend the chain.
-- (The hash itself is computed by the application with the canonical-JSON rule of
--  hitl/manager.py::compute_payload_hash; PostgreSQL cannot reproduce that text form.)
CREATE OR REPLACE FUNCTION agent_meta.feedback_chain_guard() RETURNS trigger AS $fn$
DECLARE
    last_seq  BIGINT;
    last_hash CHAR(64);
BEGIN
    PERFORM pg_advisory_xact_lock(hashtext('agent_meta.feedback_chain'));
    SELECT seq, hash INTO last_seq, last_hash
      FROM agent_meta.feedback_event ORDER BY seq DESC LIMIT 1;
    IF NOT FOUND THEN
        last_seq := 0;
        last_hash := repeat('0', 64);
    END IF;
    IF NEW.prev_hash IS DISTINCT FROM last_hash THEN
        RAISE EXCEPTION 'feedback chain: prev_hash does not match chain head';
    END IF;
    IF NEW.seq <= last_seq THEN
        RAISE EXCEPTION 'feedback chain: out-of-order seq, retry';
    END IF;
    RETURN NEW;
END;
$fn$ LANGUAGE plpgsql;

-- ---- triggers (DROP IF EXISTS then CREATE => idempotent) -------------------
DROP TRIGGER IF EXISTS trg_feedback_no_update ON agent_meta.feedback_event;
CREATE TRIGGER trg_feedback_no_update BEFORE UPDATE OR DELETE ON agent_meta.feedback_event
    FOR EACH ROW EXECUTE FUNCTION agent_meta.deny_mutation();
DROP TRIGGER IF EXISTS trg_feedback_no_truncate ON agent_meta.feedback_event;
CREATE TRIGGER trg_feedback_no_truncate BEFORE TRUNCATE ON agent_meta.feedback_event
    FOR EACH STATEMENT EXECUTE FUNCTION agent_meta.deny_mutation();
DROP TRIGGER IF EXISTS trg_feedback_chain_guard ON agent_meta.feedback_event;
CREATE TRIGGER trg_feedback_chain_guard BEFORE INSERT ON agent_meta.feedback_event
    FOR EACH ROW EXECUTE FUNCTION agent_meta.feedback_chain_guard();

DROP TRIGGER IF EXISTS trg_suggestion_no_update ON agent_meta.ai_suggestion;
CREATE TRIGGER trg_suggestion_no_update BEFORE UPDATE OR DELETE ON agent_meta.ai_suggestion
    FOR EACH ROW EXECUTE FUNCTION agent_meta.deny_mutation();
DROP TRIGGER IF EXISTS trg_suggestion_no_truncate ON agent_meta.ai_suggestion;
CREATE TRIGGER trg_suggestion_no_truncate BEFORE TRUNCATE ON agent_meta.ai_suggestion
    FOR EACH STATEMENT EXECUTE FUNCTION agent_meta.deny_mutation();

-- ---- privileges --------------------------------------------------------------
REVOKE ALL ON TABLE agent_meta.feedback_event, agent_meta.ai_suggestion FROM PUBLIC;
REVOKE ALL ON TABLE agent_meta.feedback_event, agent_meta.ai_suggestion FROM oe_agent_app;
GRANT INSERT, SELECT ON TABLE agent_meta.feedback_event, agent_meta.ai_suggestion TO oe_agent_app;
GRANT USAGE ON SEQUENCE agent_meta.feedback_event_seq_seq TO oe_agent_app;

REVOKE ALL ON TABLE agent_meta.de_task FROM PUBLIC;
REVOKE ALL ON TABLE agent_meta.de_task FROM oe_agent_app;
GRANT INSERT, SELECT, UPDATE ON TABLE agent_meta.de_task TO oe_agent_app;
