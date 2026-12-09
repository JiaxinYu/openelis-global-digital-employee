-- M3: Digital Employee reads clinlims ONLY through lab-unit-scoped views (schema de_scope), per request, as the logged-in user.
--   * oe_agent_ro (login role used by the DE api) gets NO table privilege any more and is NOINHERIT: it can only
--       - SET ROLE oe_de_scoped   (done by the DE api inside every transaction: SET LOCAL ROLE + set_config('app.user_id', ..., true))
--       - EXECUTE de_scope.principal_status()  (scheduler owner re-validation; replaces the direct system_user/role grants)
--   * oe_de_scoped (NOLOGIN) can only SELECT the de_scope views.  Views run with the OWNER's rights (the role applying this file),
--     filter rows by app.user_id (+ app.lab_units='ALL' only honoured for admins / de_scope.all_scope_logins) and FAIL CLOSED:
--     no / invalid / disabled user  -> zero rows.
-- Idempotent.  Applied after 001 on every start (so it also re-removes the table grants 001 re-issues).  Synthetic-data safe: contains no data.
DO $m3$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM information_schema.schemata WHERE schema_name = 'clinlims') THEN
    RAISE NOTICE 'schema clinlims missing: 002_scoped_views skipped';
    RETURN;
  END IF;

  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'oe_de_scoped') THEN
    CREATE ROLE oe_de_scoped NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'oe_agent_ro') THEN
    CREATE ROLE oe_agent_ro NOLOGIN;   -- 001 normally creates it (with a login password set by the runner)
  END IF;

  CREATE SCHEMA IF NOT EXISTS de_scope;

  -- logins that may request the whole-hospital view (DEMO account of the public trial site); filled by the deploy script from ACL_DEMO_LOGINS
  -- when ACL_ALLOW_DEMO=true, emptied when it is false.  Admin accounts (login_user.is_admin='Y' / role Global Administrator) are always "all".
  CREATE TABLE IF NOT EXISTS de_scope.all_scope_logins (login_name text PRIMARY KEY);
END
$m3$;

-- Everything below only makes sense when the schema exists (CREATE OR REPLACE is idempotent).
DO $m3b$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM information_schema.schemata WHERE schema_name = 'de_scope') THEN RETURN; END IF;

  EXECUTE $f$
  CREATE OR REPLACE FUNCTION de_scope.cur_user() RETURNS numeric
  LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $b$
  DECLARE v text := nullif(btrim(current_setting('app.user_id', true)), '');
  BEGIN
    IF v IS NULL OR v !~ '^[0-9]{1,18}$' THEN RETURN NULL; END IF;
    RETURN v::numeric;
  END $b$ $f$;

  -- the user (system_user.id) when the account is usable (active, not locked/disabled), else NULL  -> every view returns nothing
  EXECUTE $f$
  CREATE OR REPLACE FUNCTION de_scope.live_user() RETURNS numeric
  LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $b$
    SELECT su.id FROM clinlims.system_user su
      JOIN clinlims.login_user lu ON lu.login_name = su.login_name
     WHERE su.id = de_scope.cur_user() AND su.is_active = 'Y'
       AND COALESCE(lu.account_disabled, 'N') <> 'Y' AND COALESCE(lu.account_locked, 'N') <> 'Y' $b$ $f$;

  EXECUTE $f$
  CREATE OR REPLACE FUNCTION de_scope.is_all() RETURNS boolean
  LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $b$
    SELECT COALESCE((
      SELECT (lu.is_admin = 'Y'
              OR EXISTS (SELECT 1 FROM clinlims.system_user_role sur JOIN clinlims.system_role r ON r.id = sur.role_id
                          WHERE sur.system_user_id = su.id AND r.name = 'Global Administrator')
              OR (current_setting('app.lab_units', true) = 'ALL'
                  AND su.login_name IN (SELECT login_name FROM de_scope.all_scope_logins)))
        FROM clinlims.system_user su JOIN clinlims.login_user lu ON lu.login_name = su.login_name
       WHERE su.id = de_scope.live_user()), false) $b$ $f$;

  -- test_section ids (as text) the current user may see, incl. child sections (OE: expandWithChildSections); empty when unassigned (fail-closed)
  EXECUTE $f$
  CREATE OR REPLACE FUNCTION de_scope.scope_sections() RETURNS TABLE(id numeric)
  LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $b$
    WITH me AS (SELECT de_scope.live_user() AS uid),
    units AS (
      SELECT m.lab_unit FROM clinlims.lab_unit_roles lr
        JOIN clinlims.lab_unit_role_map m ON m.lab_unit_role_map_id = lr.lab_unit_role_map_id, me
       WHERE lr.system_user_id = me.uid AND m.lab_unit <> 'AllLabUnits')
    SELECT ts.id FROM clinlims.test_section ts
     WHERE de_scope.is_all()
        OR ts.id::text IN (SELECT lab_unit FROM units)
        OR ts.parent_test_section::text IN (SELECT lab_unit FROM units) $b$ $f$;

  -- owner re-validation for scheduled runs (replaces direct SELECT on system_user/system_user_role): (active, roles, login_name)
  EXECUTE 'DROP FUNCTION IF EXISTS de_scope.principal_status(text)';
  EXECUTE $f$
  CREATE OR REPLACE FUNCTION de_scope.principal_status(uid text) RETURNS TABLE(active boolean, roles text[], login_name text)
  LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $b$
    SELECT (su.is_active = 'Y' AND COALESCE(lu.account_disabled,'N') <> 'Y' AND COALESCE(lu.account_locked,'N') <> 'Y'),
           COALESCE((SELECT array_agg(r.name ORDER BY r.name) FROM clinlims.system_user_role sur
                       JOIN clinlims.system_role r ON r.id = sur.role_id WHERE sur.system_user_id = su.id), ARRAY[]::text[]),
           su.login_name::text
      FROM clinlims.system_user su LEFT JOIN clinlims.login_user lu ON lu.login_name = su.login_name
     WHERE su.id::text = uid AND uid ~ '^[0-9]{1,18}$' $b$ $f$;
END
$m3b$;

-- views (security_barrier: the filter is evaluated before any user-supplied predicate/function can see a row)
DO $m3c$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM information_schema.schemata WHERE schema_name = 'de_scope') THEN RETURN; END IF;

  -- reference data (not patient data)
  EXECUTE $f$ CREATE OR REPLACE VIEW de_scope.test_section AS SELECT id, name, parent_test_section FROM clinlims.test_section $f$;
  EXECUTE $f$ CREATE OR REPLACE VIEW de_scope.test AS SELECT id, description, test_section_id FROM clinlims.test $f$;

  -- analyses: only those of the user's lab units (stricter than OE's sample-level rule: a sample shared by two units shows each unit its own tests)
  EXECUTE $f$ CREATE OR REPLACE VIEW de_scope.analysis WITH (security_barrier = true) AS
    SELECT a.id, a.sampitem_id, a.test_sect_id, a.test_id, a.started_date, a.completed_date, a.released_date, a.lastupdated, a.status_id
      FROM clinlims.analysis a WHERE a.test_sect_id IN (SELECT id FROM de_scope.scope_sections()) $f$;

  EXECUTE $f$ CREATE OR REPLACE VIEW de_scope.sample_item WITH (security_barrier = true) AS
    SELECT si.id, si.samp_id FROM clinlims.sample_item si
     WHERE EXISTS (SELECT 1 FROM de_scope.analysis a WHERE a.sampitem_id = si.id) $f$;

  -- samples: has a visible analysis (D5: samples without any analysis are visible to their creator / admins only)
  EXECUTE $f$ CREATE OR REPLACE VIEW de_scope.sample WITH (security_barrier = true) AS
    SELECT s.id, s.accession_number, s.collection_date, s.received_date, s.entered_date, s.lastupdated
      FROM clinlims.sample s
     WHERE EXISTS (SELECT 1 FROM clinlims.sample_item si JOIN de_scope.analysis a ON a.sampitem_id = si.id WHERE si.samp_id = s.id)
        OR (NOT EXISTS (SELECT 1 FROM clinlims.sample_item si JOIN clinlims.analysis a ON a.sampitem_id = si.id WHERE si.samp_id = s.id)
            AND (de_scope.is_all() OR s.sys_user_id = de_scope.live_user())) $f$;

  -- patient lookup for audit ONLY (never selected into answers): which patients own the visible samples
  EXECUTE $f$ CREATE OR REPLACE VIEW de_scope.sample_patient WITH (security_barrier = true) AS
    SELECT sh.samp_id, sh.patient_id, s.accession_number
      FROM clinlims.sample_human sh JOIN de_scope.sample s2 ON s2.id = sh.samp_id JOIN clinlims.sample s ON s.id = sh.samp_id $f$;

  EXECUTE $f$ CREATE OR REPLACE VIEW de_scope.result WITH (security_barrier = true) AS
    SELECT r.id, r.analysis_id, r.result_type, r.value, r.min_normal, r.max_normal, r.lastupdated
      FROM clinlims.result r WHERE r.analysis_id IN (SELECT id FROM de_scope.analysis) $f$;

  -- non-conformity events: visible when tied (lab_order_number) to a visible sample; events without a sample link: admin / all-scope only
  EXECUTE $f$ CREATE OR REPLACE VIEW de_scope.nc_event WITH (security_barrier = true) AS
    SELECT e.id, e.nce_number, e.title, e.name, e.status, e.severity, e.report_date, e.date_completed, e.lab_order_number
      FROM clinlims.nc_event e
     WHERE (e.lab_order_number IS NOT NULL AND e.lab_order_number IN (SELECT accession_number FROM de_scope.sample))
        OR de_scope.is_all() $f$;
END
$m3c$;

-- privileges
DO $m3d$
DECLARE r record;
BEGIN
  IF NOT EXISTS (SELECT 1 FROM information_schema.schemata WHERE schema_name = 'de_scope') THEN RETURN; END IF;

  REVOKE ALL ON SCHEMA de_scope FROM PUBLIC;
  REVOKE ALL ON ALL TABLES IN SCHEMA de_scope FROM PUBLIC;
  REVOKE ALL ON ALL FUNCTIONS IN SCHEMA de_scope FROM PUBLIC;
  GRANT USAGE ON SCHEMA de_scope TO oe_de_scoped;
  GRANT SELECT ON de_scope.test_section, de_scope.test, de_scope.analysis, de_scope.sample_item, de_scope.sample,
                  de_scope.sample_patient, de_scope.result, de_scope.nc_event TO oe_de_scoped;
  REVOKE ALL ON de_scope.all_scope_logins FROM oe_de_scoped, oe_agent_ro;
  -- helper functions called by the views are permission-checked against the INVOKING role (unlike tables): oe_de_scoped needs EXECUTE.
  -- They are SECURITY DEFINER, read only app.user_id / app.lab_units of the current transaction and return nothing about other users.
  GRANT EXECUTE ON FUNCTION de_scope.cur_user(), de_scope.live_user(), de_scope.is_all(), de_scope.scope_sections() TO oe_de_scoped;

  -- oe_agent_ro: no table access at all; may SET ROLE oe_de_scoped (NOINHERIT => it does not hold the view rights itself)
  ALTER ROLE oe_agent_ro NOINHERIT;
  ALTER ROLE oe_agent_ro SET default_transaction_read_only = on;
  ALTER ROLE oe_agent_ro SET statement_timeout = '10s';
  ALTER ROLE oe_de_scoped SET default_transaction_read_only = on;
  ALTER ROLE oe_de_scoped SET statement_timeout = '10s';
  ALTER ROLE oe_de_scoped SET search_path = pg_catalog;
  GRANT oe_de_scoped TO oe_agent_ro;
  GRANT USAGE ON SCHEMA de_scope TO oe_agent_ro;
  GRANT EXECUTE ON FUNCTION de_scope.principal_status(text) TO oe_agent_ro;

  FOR r IN SELECT table_name FROM information_schema.tables WHERE table_schema = 'clinlims' LOOP
    EXECUTE format('REVOKE ALL ON TABLE clinlims.%I FROM oe_agent_ro', r.table_name);
    EXECUTE format('REVOKE ALL ON TABLE clinlims.%I FROM oe_de_scoped', r.table_name);
  END LOOP;
  REVOKE ALL ON SCHEMA clinlims FROM oe_agent_ro, oe_de_scoped;
END
$m3d$;
