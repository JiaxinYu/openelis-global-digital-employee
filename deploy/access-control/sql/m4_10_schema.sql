-- M4 step 2 (run connected to database oe_audit as the Postgres admin: psql -d oe_audit -f m4_10_schema.sql).  Idempotent; contains no secrets/data.
-- Objects are created AS oe_audit_owner (SET ROLE).  Hash chain: hash = sha256(prev_hash || canon(row)) computed INSIDE the database by
-- audit._append() under a transaction advisory lock => seq is contiguous and writers are serialised.  UPDATE / DELETE / TRUNCATE are refused by
-- triggers for everybody (the only exception is the owner-only, confirmation-guarded, >= 6 years purge of an old contiguous prefix).
SET ROLE oe_audit_owner;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
CREATE SCHEMA IF NOT EXISTS audit AUTHORIZATION oe_audit_owner;
REVOKE ALL ON SCHEMA audit FROM PUBLIC;

CREATE TABLE IF NOT EXISTS audit.events (
  seq           bigint      PRIMARY KEY,
  event_id      uuid        NOT NULL UNIQUE,
  ts            timestamptz NOT NULL,
  source        text        NOT NULL CHECK (source IN ('UI','API','FHIR','DE','REPORT','DB','GATEWAY','MIGRATION')),
  action        text        NOT NULL,
  resource      text,
  result        text        NOT NULL CHECK (result IN ('ALLOW','DENY','ERROR','WOULD_DENY')),
  reason_code   text,
  user_id       text,
  login_name    text,
  roles         jsonb       NOT NULL DEFAULT '[]'::jsonb,
  lab_unit      text,
  patient_id    bigint,
  sample_ref_hash text,
  purpose       text        NOT NULL DEFAULT 'UNSPECIFIED'
                CHECK (purpose IN ('REGISTRATION','RESULT_ENTRY','VALIDATION','REPORTING','QA','UNSPECIFIED','BREAK_GLASS')),
  client_ip     text,
  request_id    text,
  rows_returned integer,
  detail        jsonb       NOT NULL DEFAULT '{}'::jsonb,
  legacy_hash   text        UNIQUE,
  prev_hash     text        NOT NULL,
  hash          text        NOT NULL UNIQUE
);
CREATE INDEX IF NOT EXISTS ix_audit_events_ts      ON audit.events (ts);
CREATE INDEX IF NOT EXISTS ix_audit_events_patient ON audit.events (patient_id) WHERE patient_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_audit_events_user    ON audit.events (user_id);
CREATE INDEX IF NOT EXISTS ix_audit_events_login   ON audit.events (login_name);

CREATE TABLE IF NOT EXISTS audit.chain_head (id int PRIMARY KEY CHECK (id = 1), seq bigint NOT NULL, hash text NOT NULL);
INSERT INTO audit.chain_head (id, seq, hash) VALUES (1, 0, repeat('0', 64)) ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS audit.retention (
  id int PRIMARY KEY CHECK (id = 1),
  retention_years int NOT NULL CHECK (retention_years >= 6),            -- HIPAA documentation retention: floor of 6 years (plan section 3.3)
  anchor_seq bigint NOT NULL DEFAULT 0,                                  -- last seq removed by a purge (chain verification starts after it)
  anchor_hash text NOT NULL DEFAULT repeat('0', 64),
  updated_at timestamptz NOT NULL DEFAULT now()
);
INSERT INTO audit.retention (id, retention_years) VALUES (1, 6) ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS audit.purge_log (
  id bigserial PRIMARY KEY, purged_at timestamptz NOT NULL DEFAULT now(), by_role text NOT NULL,
  cutoff_ts timestamptz NOT NULL, deleted_rows bigint NOT NULL, anchor_seq bigint NOT NULL, anchor_hash text NOT NULL
);

-- ---- immutability -------------------------------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION audit.deny_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' AND TG_TABLE_NAME = 'events' AND current_setting('audit.purge_ok', true) = 'on' THEN
    RETURN OLD;                                   -- only audit.purge_expired() sets this (owner-only, >= retention_years, contiguous prefix)
  END IF;
  IF TG_TABLE_NAME = 'chain_head' AND TG_OP = 'UPDATE' AND current_setting('audit.append_ok', true) = 'on' THEN
    RETURN NEW;
  END IF;
  IF TG_TABLE_NAME = 'retention' AND TG_OP = 'UPDATE' THEN
    RETURN NEW;                                   -- retention settings / purge anchor (owner only by privilege); rows are never deleted
  END IF;
  RAISE EXCEPTION 'audit.% is append-only: % refused', TG_TABLE_NAME, TG_OP USING ERRCODE = '42501';
END $$;
CREATE OR REPLACE FUNCTION audit.deny_truncate() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'audit.% is append-only: TRUNCATE refused', TG_TABLE_NAME USING ERRCODE = '42501'; END $$;

DROP TRIGGER IF EXISTS trg_events_nomut ON audit.events;
CREATE TRIGGER trg_events_nomut BEFORE UPDATE OR DELETE ON audit.events FOR EACH ROW EXECUTE FUNCTION audit.deny_mutation();
DROP TRIGGER IF EXISTS trg_events_notrunc ON audit.events;
CREATE TRIGGER trg_events_notrunc BEFORE TRUNCATE ON audit.events FOR EACH STATEMENT EXECUTE FUNCTION audit.deny_truncate();
DROP TRIGGER IF EXISTS trg_head_nomut ON audit.chain_head;
CREATE TRIGGER trg_head_nomut BEFORE UPDATE OR DELETE ON audit.chain_head FOR EACH ROW EXECUTE FUNCTION audit.deny_mutation();
DROP TRIGGER IF EXISTS trg_head_notrunc ON audit.chain_head;
CREATE TRIGGER trg_head_notrunc BEFORE TRUNCATE ON audit.chain_head FOR EACH STATEMENT EXECUTE FUNCTION audit.deny_truncate();
DROP TRIGGER IF EXISTS trg_ret_nodel ON audit.retention;
CREATE TRIGGER trg_ret_nodel BEFORE DELETE ON audit.retention FOR EACH ROW EXECUTE FUNCTION audit.deny_mutation();
DROP TRIGGER IF EXISTS trg_ret_notrunc ON audit.retention;
CREATE TRIGGER trg_ret_notrunc BEFORE TRUNCATE ON audit.retention FOR EACH STATEMENT EXECUTE FUNCTION audit.deny_truncate();

-- ---- canonical form + chain ---------------------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION audit.canon(e audit.events) RETURNS text LANGUAGE sql IMMUTABLE AS $$
  SELECT jsonb_build_object(
    'seq', e.seq, 'event_id', e.event_id, 'ts', to_char(e.ts AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
    'source', e.source, 'action', e.action, 'resource', e.resource, 'result', e.result, 'reason_code', e.reason_code,
    'user_id', e.user_id, 'login_name', e.login_name, 'roles', e.roles, 'lab_unit', e.lab_unit, 'patient_id', e.patient_id,
    'sample_ref_hash', e.sample_ref_hash, 'purpose', e.purpose, 'client_ip', e.client_ip, 'request_id', e.request_id,
    'rows_returned', e.rows_returned, 'detail', e.detail, 'legacy_hash', e.legacy_hash)::text $$;

CREATE OR REPLACE FUNCTION audit.row_hash(prev text, e audit.events) RETURNS text LANGUAGE sql IMMUTABLE AS $$
  SELECT encode(sha256(convert_to(prev || audit.canon(e), 'UTF8')), 'hex') $$;

-- internal: append ONE event under the chain lock.  Returns the new seq, or NULL when legacy_hash was already imported (idempotent migration).
CREATE OR REPLACE FUNCTION audit._append(p jsonb) RETURNS bigint LANGUAGE plpgsql AS $$
DECLARE r audit.events; h audit.chain_head; lh text := nullif(p->>'legacy_hash', '');
BEGIN
  PERFORM pg_advisory_xact_lock(hashtext('oe_audit.chain'));
  IF lh IS NOT NULL AND EXISTS (SELECT 1 FROM audit.events WHERE legacy_hash = lh) THEN RETURN NULL; END IF;
  SELECT * INTO h FROM audit.chain_head WHERE id = 1 FOR UPDATE;
  r.seq := h.seq + 1;
  r.event_id := COALESCE(nullif(p->>'event_id', '')::uuid, gen_random_uuid());
  r.ts := COALESCE(nullif(p->>'ts', '')::timestamptz, clock_timestamp());
  r.source := COALESCE(nullif(p->>'source', ''), 'GATEWAY');
  r.action := COALESCE(nullif(p->>'action', ''), 'UNSPECIFIED');
  r.resource := nullif(p->>'resource', '');
  r.result := COALESCE(nullif(p->>'result', ''), 'ALLOW');
  r.reason_code := nullif(p->>'reason_code', '');
  r.user_id := nullif(p->>'user_id', '');
  r.login_name := nullif(p->>'login_name', '');
  r.roles := CASE WHEN jsonb_typeof(p->'roles') = 'array' THEN p->'roles' ELSE '[]'::jsonb END;
  r.lab_unit := nullif(p->>'lab_unit', '');
  r.patient_id := nullif(p->>'patient_id', '')::bigint;
  r.sample_ref_hash := nullif(p->>'sample_ref_hash', '');
  r.purpose := COALESCE(nullif(p->>'purpose', ''), 'UNSPECIFIED');
  r.client_ip := nullif(p->>'client_ip', '');
  r.request_id := nullif(p->>'request_id', '');
  r.rows_returned := nullif(p->>'rows_returned', '')::integer;
  r.detail := CASE WHEN jsonb_typeof(p->'detail') = 'object' THEN p->'detail' ELSE '{}'::jsonb END;
  r.legacy_hash := lh;
  r.prev_hash := h.hash;
  r.hash := audit.row_hash(r.prev_hash, r);
  INSERT INTO audit.events VALUES (r.*);
  PERFORM set_config('audit.append_ok', 'on', true);
  UPDATE audit.chain_head SET seq = r.seq, hash = r.hash WHERE id = 1;
  PERFORM set_config('audit.append_ok', 'off', true);
  RETURN r.seq;
END $$;

-- public writers (SECURITY DEFINER: callers need no table privilege)
CREATE OR REPLACE FUNCTION audit.append_events(p jsonb) RETURNS bigint LANGUAGE plpgsql SECURITY DEFINER SET search_path = audit, pg_catalog AS $$
DECLARE e jsonb; n bigint := 0;
BEGIN
  IF jsonb_typeof(p) = 'object' THEN p := jsonb_build_array(p); END IF;
  IF jsonb_typeof(p) <> 'array' THEN RAISE EXCEPTION 'append_events: array of events expected'; END IF;
  FOR e IN SELECT * FROM jsonb_array_elements(p) LOOP
    IF audit._append(e) IS NOT NULL THEN n := n + 1; END IF;
  END LOOP;
  RETURN n;
END $$;
CREATE OR REPLACE FUNCTION audit.append_event(p jsonb) RETURNS bigint LANGUAGE sql SECURITY DEFINER SET search_path = audit, pg_catalog AS $$
  SELECT audit.append_events(jsonb_build_array(p)) $$;

-- ---- review (reading the audit trail is itself audited) -----------------------------------------------------------
CREATE OR REPLACE FUNCTION audit.query_events(p_from timestamptz DEFAULT NULL, p_to timestamptz DEFAULT NULL, p_login text DEFAULT NULL,
                                              p_patient bigint DEFAULT NULL, p_limit int DEFAULT 1000)
RETURNS SETOF audit.events LANGUAGE plpgsql SECURITY DEFINER SET search_path = audit, pg_catalog AS $$
BEGIN
  PERFORM audit._append(jsonb_build_object('source', 'DB', 'action', 'AUDIT_READ', 'result', 'ALLOW', 'login_name', session_user,
           'purpose', 'QA', 'resource', 'audit.events',
           'detail', jsonb_build_object('from', p_from, 'to', p_to, 'login', p_login, 'patient_id', p_patient, 'limit', p_limit)));
  RETURN QUERY SELECT * FROM audit.events e
    WHERE (p_from IS NULL OR e.ts >= p_from) AND (p_to IS NULL OR e.ts < p_to)
      AND (p_login IS NULL OR e.login_name = p_login) AND (p_patient IS NULL OR e.patient_id = p_patient)
    ORDER BY e.seq LIMIT GREATEST(1, LEAST(COALESCE(p_limit, 1000), 1000000));
END $$;

CREATE OR REPLACE FUNCTION audit.chain_head_info() RETURNS TABLE(seq bigint, hash text) LANGUAGE sql SECURITY DEFINER SET search_path = audit, pg_catalog AS $$
  SELECT seq, hash FROM audit.chain_head WHERE id = 1 $$;

-- verify: seq contiguous, prev_hash links, recomputed hash, tail equals chain_head.  First broken seq is reported.
CREATE OR REPLACE FUNCTION audit.verify_chain() RETURNS TABLE(ok boolean, checked bigint, broken_at bigint, message text)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = audit, pg_catalog AS $$
DECLARE r audit.events; prev text; pseq bigint; n bigint := 0; a audit.retention; h audit.chain_head;
BEGIN
  SELECT * INTO a FROM audit.retention WHERE id = 1;
  prev := a.anchor_hash; pseq := a.anchor_seq;
  FOR r IN SELECT * FROM audit.events ORDER BY seq LOOP
    n := n + 1;
    IF r.seq <> pseq + 1 THEN RETURN QUERY SELECT false, n, r.seq, format('BROKEN at seq=%s: expected seq %s (row deleted or reordered)', r.seq, pseq + 1); RETURN; END IF;
    IF r.prev_hash <> prev THEN RETURN QUERY SELECT false, n, r.seq, format('BROKEN at seq=%s: prev_hash mismatch (row deleted/reordered)', r.seq); RETURN; END IF;
    IF audit.row_hash(r.prev_hash, r) <> r.hash THEN RETURN QUERY SELECT false, n, r.seq, format('BROKEN at seq=%s: hash mismatch (row modified)', r.seq); RETURN; END IF;
    prev := r.hash; pseq := r.seq;
  END LOOP;
  SELECT * INTO h FROM audit.chain_head WHERE id = 1;
  IF h.seq <> pseq OR h.hash <> prev THEN
    RETURN QUERY SELECT false, n, pseq + 1, format('BROKEN at seq=%s: chain head says seq=%s (tail truncated?)', pseq + 1, h.seq); RETURN;
  END IF;
  RETURN QUERY SELECT true, n, NULL::bigint, format('OK chain intact (%s rows, head seq=%s, head=%s)', n, pseq, left(prev, 16));
END $$;

DROP FUNCTION IF EXISTS audit.retention_status();
CREATE OR REPLACE FUNCTION audit.retention_status() RETURNS TABLE(retention_years int, anchor_seq bigint, anchor_hash text, cutoff_ts timestamptz, rows_total bigint, rows_expired bigint)
LANGUAGE sql SECURITY DEFINER SET search_path = audit, pg_catalog AS $$
  SELECT r.retention_years, r.anchor_seq, r.anchor_hash, now() - make_interval(years => r.retention_years),
         (SELECT count(*) FROM audit.events),
         (SELECT count(*) FROM audit.events e WHERE e.ts < now() - make_interval(years => r.retention_years))
    FROM audit.retention r WHERE r.id = 1 $$;

-- ---- retention: owner only, dry-run by default, never inside retention_years ----------------------------------------
CREATE OR REPLACE FUNCTION audit.set_retention_years(p_years int) RETURNS void LANGUAGE plpgsql AS $$
BEGIN
  IF NOT pg_has_role(session_user, 'oe_audit_owner', 'member') THEN RAISE EXCEPTION 'only oe_audit_owner may change the retention' USING ERRCODE = '42501'; END IF;
  IF p_years < 6 THEN RAISE EXCEPTION 'retention below 6 years is refused'; END IF;
  UPDATE audit.retention SET retention_years = p_years, updated_at = now() WHERE id = 1;
END $$;

CREATE OR REPLACE FUNCTION audit.purge_expired(p_dry_run boolean DEFAULT true, p_confirm text DEFAULT '')
RETURNS TABLE(dry_run boolean, cutoff_ts timestamptz, rows_to_delete bigint, deleted bigint, message text) LANGUAGE plpgsql AS $$
DECLARE yrs int; cut timestamptz; first_keep bigint; last_del bigint; cnt bigint; ahash text;
BEGIN
  IF NOT pg_has_role(session_user, 'oe_audit_owner', 'member') THEN RAISE EXCEPTION 'only oe_audit_owner may run the purge' USING ERRCODE = '42501'; END IF;
  SELECT retention_years INTO yrs FROM audit.retention WHERE id = 1;
  IF yrs < 6 THEN RAISE EXCEPTION 'retention setting below 6 years: refusing'; END IF;
  cut := now() - make_interval(years => yrs);
  SELECT min(seq) INTO first_keep FROM audit.events WHERE ts >= cut;        -- everything before the first row that must be kept (contiguous prefix only)
  last_del := COALESCE(first_keep, (SELECT max(seq) FROM audit.events) + 1) - 1;
  SELECT count(*) INTO cnt FROM audit.events WHERE seq <= last_del;
  IF p_dry_run OR cnt = 0 THEN
    RETURN QUERY SELECT true, cut, cnt, 0::bigint, format('dry-run: %s row(s) older than %s years would be deleted (seq <= %s)', cnt, yrs, last_del); RETURN;
  END IF;
  IF p_confirm <> 'PURGE-CONFIRMED' THEN
    RAISE EXCEPTION 'refusing: pass p_confirm => ''PURGE-CONFIRMED'' together with p_dry_run => false';
  END IF;
  SELECT hash INTO ahash FROM audit.events WHERE seq = last_del;
  PERFORM set_config('audit.purge_ok', 'on', true);
  DELETE FROM audit.events WHERE seq <= last_del AND ts < cut;
  GET DIAGNOSTICS cnt = ROW_COUNT;
  PERFORM set_config('audit.purge_ok', 'off', true);
  IF cnt > 0 THEN
    UPDATE audit.retention SET anchor_seq = last_del, anchor_hash = ahash, updated_at = now() WHERE id = 1;
    INSERT INTO audit.purge_log (by_role, cutoff_ts, deleted_rows, anchor_seq, anchor_hash) VALUES (session_user, cut, cnt, last_del, ahash);
    PERFORM audit._append(jsonb_build_object('source', 'DB', 'action', 'AUDIT_PURGE', 'result', 'ALLOW', 'login_name', session_user,
            'detail', jsonb_build_object('cutoff', cut, 'deleted', cnt, 'anchor_seq', last_del)));
  END IF;
  RETURN QUERY SELECT false, cut, cnt, cnt, format('deleted %s row(s) older than %s years', cnt, yrs);
END $$;

-- ---- privileges ---------------------------------------------------------------------------------------------------
REVOKE ALL ON ALL TABLES IN SCHEMA audit FROM PUBLIC;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA audit FROM PUBLIC;
GRANT USAGE ON SCHEMA audit TO oe_audit_gw, oe_audit_de, oe_audit_reader;
GRANT EXECUTE ON FUNCTION audit.append_events(jsonb), audit.append_event(jsonb) TO oe_audit_gw, oe_audit_de;
GRANT EXECUTE ON FUNCTION audit.query_events(timestamptz, timestamptz, text, bigint, int), audit.verify_chain(), audit.retention_status(),
                          audit.chain_head_info(), audit.canon(audit.events), audit.row_hash(text, audit.events) TO oe_audit_reader;
RESET ROLE;
