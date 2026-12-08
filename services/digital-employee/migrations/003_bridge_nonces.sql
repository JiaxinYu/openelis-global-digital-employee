-- M3: shared nonce store for bridge replay protection when the DE api runs with more than one worker (BRIDGE_NONCE_BACKEND=db).
-- The default backend is process memory (single uvicorn worker).  Idempotent.
DO $n$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM information_schema.schemata WHERE schema_name = 'agent_meta') THEN RETURN; END IF;
  CREATE TABLE IF NOT EXISTS agent_meta.bridge_nonces (
    nonce_hash text PRIMARY KEY,
    expires_at timestamptz NOT NULL
  );
  CREATE INDEX IF NOT EXISTS ix_bridge_nonces_expires ON agent_meta.bridge_nonces (expires_at);
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'oe_agent_app') THEN
    GRANT SELECT, INSERT, DELETE ON agent_meta.bridge_nonces TO oe_agent_app;   -- expired nonces are purged by the app
  END IF;
END
$n$;
