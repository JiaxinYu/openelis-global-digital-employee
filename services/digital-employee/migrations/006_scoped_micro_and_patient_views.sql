-- T33-IMP-01 / T33-IMP-02 (round 5): extra lab-unit-scoped views for the Digital Employee, same rules as 002_scoped_views.sql.
--   * de_scope.micro_isolate / micro_ast_reading / micro_ast_run : isolates + AST readings of the cases whose lab unit (micro_case.lab_unit_id) is in the user's
--       scope (de_scope.scope_sections(): fail-closed, admins / all-scope logins see all).  NO patient / person column is exposed: the rule review is aggregate only.
--   * de_scope.patient_ref : (patient_id, national_id) of patients that own at least one VISIBLE sample (de_scope.sample_patient).  A patient with samples only in other
--       units is simply not in the view, so "foreign" and "non-existent" are indistinguishable.  Only the identifier the user typed is matched; names / birth dates are not exposed.
-- Idempotent; applied after 002 on every start.  Contains no data.  Skipped when the micro_* tables do not exist.
DO $m6$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM information_schema.schemata WHERE schema_name = 'de_scope') THEN RETURN; END IF;

  EXECUTE $f$ CREATE OR REPLACE VIEW de_scope.patient_ref WITH (security_barrier = true) AS
    SELECT DISTINCT sp.patient_id, p.national_id
      FROM de_scope.sample_patient sp JOIN clinlims.patient p ON p.id = sp.patient_id $f$;

  IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema = 'clinlims' AND table_name IN ('micro_case', 'micro_isolate', 'micro_ast_run', 'micro_ast_reading', 'micro_organism', 'micro_antibiotic')
             GROUP BY table_schema HAVING count(*) = 6) THEN
    EXECUTE $f$ CREATE OR REPLACE VIEW de_scope.micro_isolate WITH (security_barrier = true) AS
      SELECT i.id AS isolate_id, o.display_name AS organism_name, o.whonet_code AS organism_whonet, i.reported_organism_text, c.lab_unit_id
        FROM clinlims.micro_isolate i
        JOIN clinlims.micro_case c ON c.id = i.case_id
        LEFT JOIN clinlims.micro_organism o ON o.id = COALESCE(i.reported_organism_id, i.organism_id)
       WHERE i.cancelled_at IS NULL AND c.lab_unit_id IN (SELECT id FROM de_scope.scope_sections()) $f$;

    EXECUTE $f$ CREATE OR REPLACE VIEW de_scope.micro_ast_run WITH (security_barrier = true) AS
      SELECT r.id AS run_id, r.isolate_id, r.analyzer_expert_flags
        FROM clinlims.micro_ast_run r WHERE r.isolate_id IN (SELECT isolate_id FROM de_scope.micro_isolate) $f$;

    EXECUTE $f$ CREATE OR REPLACE VIEW de_scope.micro_ast_reading WITH (security_barrier = true) AS
      SELECT r.id AS run_id, r.isolate_id, a.display_name AS antibiotic_name, a.whonet_code AS antibiotic_whonet, g.method, g.raw_value, g.raw_text, g.units,
             g.interpretation, g.override_interpretation, g.instrument_interpretation, g.entry_sequence
        FROM clinlims.micro_ast_reading g
        JOIN clinlims.micro_ast_run r ON r.id = g.ast_run_id
        JOIN clinlims.micro_antibiotic a ON a.id = g.antibiotic_id
       WHERE r.isolate_id IN (SELECT isolate_id FROM de_scope.micro_isolate) $f$;
  END IF;
END
$m6$;

DO $m6p$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM information_schema.schemata WHERE schema_name = 'de_scope') OR NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'oe_de_scoped') THEN RETURN; END IF;
  GRANT SELECT ON de_scope.patient_ref TO oe_de_scoped;
  IF EXISTS (SELECT 1 FROM information_schema.views WHERE table_schema = 'de_scope' AND table_name = 'micro_isolate') THEN
    GRANT SELECT ON de_scope.micro_isolate, de_scope.micro_ast_run, de_scope.micro_ast_reading TO oe_de_scoped;
  END IF;
END
$m6p$;
