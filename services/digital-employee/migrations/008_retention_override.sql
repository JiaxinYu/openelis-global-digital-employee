-- retention v2 1214: administrator override of a retention setting (owner decision 2026-12-14: DB backup retention is decided by the site
-- administrator, not hard-coded).  One row per key; only 'db_backup_retention_days' (1-365) is writable through the service
-- (PUT /internal/v1/admin/retention/db-backup or python -m app.maintenance.backup_retention --set).  No content, no secrets: an integer, who, when.
-- Every change is also an appended audit row (agent_meta.audit_logs, ADMIN_RETENTION_UPDATE).  Idempotent, additive.
DO $r$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM information_schema.schemata WHERE schema_name = 'agent_meta') THEN RETURN; END IF;
  CREATE TABLE IF NOT EXISTS agent_meta.retention_override (
    key        text        PRIMARY KEY,
    value      integer     NOT NULL,
    updated_by text        NOT NULL DEFAULT '',
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT ck_retention_override_key CHECK (key IN ('db_backup_retention_days')),
    CONSTRAINT ck_retention_override_value CHECK (value BETWEEN 1 AND 365)
  );
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'oe_agent_app') THEN
    GRANT SELECT, INSERT, UPDATE ON agent_meta.retention_override TO oe_agent_app;   -- upsert only; rows are never deleted by the app
  END IF;
END
$r$;
