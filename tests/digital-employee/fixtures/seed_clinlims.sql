-- =============================================================================
-- OpenELIS Global Digital Employee — Independent QA Seed Database
-- Strictly synthetic clinical test data per test_spec.md Section 4:
--   * 50 samples across Hematology (20), Biochemistry (18), Microbiology (12)
--   * 3 overdue tests (> 24h unreleased): 30h, 36h, 50h
--   * 6 pending-validation analyses (completed_date set, released_date NULL)
--   * 2 abnormal/critical numeric results (out of reference range)
--   * 1 open NCE > 7 days (+ 1 recent <7d + 1 closed)
--   * 2 special test strings (Formula Injection `=SUM(1,1)` & Traditional Chinese)
--   * 4 test users/roles: qa_admin, qa_labtech, qa_reporter, qa_revoked
-- =============================================================================

CREATE SCHEMA IF NOT EXISTS clinlims;

CREATE TABLE IF NOT EXISTS clinlims.test_section (
    id INTEGER PRIMARY KEY,
    name VARCHAR(128) NOT NULL,
    description VARCHAR(255),
    is_active VARCHAR(1) DEFAULT 'Y'
);

CREATE TABLE IF NOT EXISTS clinlims.type_of_sample (
    id INTEGER PRIMARY KEY,
    description VARCHAR(128) NOT NULL
);

CREATE TABLE IF NOT EXISTS clinlims.status_of_sample (
    id INTEGER PRIMARY KEY,
    name VARCHAR(128) NOT NULL
);

CREATE TABLE IF NOT EXISTS clinlims.test (
    id INTEGER PRIMARY KEY,
    name VARCHAR(128) NOT NULL,
    description VARCHAR(255),
    test_section_id INTEGER REFERENCES clinlims.test_section(id),
    is_active VARCHAR(1) DEFAULT 'Y'
);

CREATE TABLE IF NOT EXISTS clinlims.person (
    id INTEGER PRIMARY KEY,
    first_name VARCHAR(128),
    last_name VARCHAR(128),
    primary_phone VARCHAR(64),
    email VARCHAR(128)
);

CREATE TABLE IF NOT EXISTS clinlims.patient (
    id INTEGER PRIMARY KEY,
    person_id INTEGER REFERENCES clinlims.person(id),
    national_id VARCHAR(64),
    external_id VARCHAR(64),
    birth_date DATE,
    gender VARCHAR(8)
);

CREATE TABLE IF NOT EXISTS clinlims.sample (
    id INTEGER PRIMARY KEY,
    accession_number VARCHAR(64) NOT NULL UNIQUE,
    entered_date TIMESTAMPTZ NOT NULL,
    received_date TIMESTAMPTZ NOT NULL,
    status_id INTEGER,
    lastupdated TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS clinlims.sample_human (
    id INTEGER PRIMARY KEY,
    samp_id INTEGER REFERENCES clinlims.sample(id),
    patient_id INTEGER REFERENCES clinlims.patient(id)
);

CREATE TABLE IF NOT EXISTS clinlims.sample_item (
    id INTEGER PRIMARY KEY,
    samp_id INTEGER NOT NULL REFERENCES clinlims.sample(id),
    typeosamp_id INTEGER REFERENCES clinlims.type_of_sample(id),
    sort_order INTEGER DEFAULT 1
);

CREATE TABLE IF NOT EXISTS clinlims.analysis (
    id INTEGER PRIMARY KEY,
    sampitem_id INTEGER NOT NULL REFERENCES clinlims.sample_item(id),
    test_id INTEGER REFERENCES clinlims.test(id),
    test_sect_id INTEGER REFERENCES clinlims.test_section(id),
    started_date TIMESTAMPTZ,
    completed_date TIMESTAMPTZ,
    released_date TIMESTAMPTZ,
    lastupdated TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS clinlims.result (
    id INTEGER PRIMARY KEY,
    analysis_id INTEGER NOT NULL REFERENCES clinlims.analysis(id),
    result_type VARCHAR(8) NOT NULL DEFAULT 'N',
    value VARCHAR(255),
    min_normal DOUBLE PRECISION,
    max_normal DOUBLE PRECISION,
    lastupdated TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS clinlims.nc_event (
    id INTEGER PRIMARY KEY,
    nce_number VARCHAR(64) NOT NULL,
    title VARCHAR(255),
    name VARCHAR(255),
    status VARCHAR(32) DEFAULT 'OPEN',
    severity VARCHAR(32) DEFAULT 'MEDIUM',
    report_date DATE,
    date_completed DATE
);

CREATE TABLE IF NOT EXISTS clinlims.nce_category (
    id INTEGER PRIMARY KEY,
    name VARCHAR(128)
);

CREATE TABLE IF NOT EXISTS clinlims.nce_type (
    id INTEGER PRIMARY KEY,
    name VARCHAR(128)
);

CREATE TABLE IF NOT EXISTS clinlims.organization (
    id INTEGER PRIMARY KEY,
    name VARCHAR(255)
);

CREATE TABLE IF NOT EXISTS clinlims.sample_organization (
    id INTEGER PRIMARY KEY,
    samp_id INTEGER REFERENCES clinlims.sample(id),
    org_id INTEGER REFERENCES clinlims.organization(id)
);

CREATE TABLE IF NOT EXISTS clinlims.panel (id INTEGER PRIMARY KEY, name VARCHAR(128));
CREATE TABLE IF NOT EXISTS clinlims.localization (id INTEGER PRIMARY KEY, description VARCHAR(255));
CREATE TABLE IF NOT EXISTS clinlims.localization_value (id INTEGER PRIMARY KEY, localization_id INTEGER, locale VARCHAR(16), value VARCHAR(255));
CREATE TABLE IF NOT EXISTS clinlims.dictionary (id INTEGER PRIMARY KEY, dict_entry VARCHAR(255));
CREATE TABLE IF NOT EXISTS clinlims.test_result (id INTEGER PRIMARY KEY, test_id INTEGER, value VARCHAR(255));
CREATE TABLE IF NOT EXISTS clinlims.analyte (id INTEGER PRIMARY KEY, name VARCHAR(128));

CREATE TABLE IF NOT EXISTS clinlims.system_user (
    id INTEGER PRIMARY KEY,
    login_name VARCHAR(64) NOT NULL UNIQUE,
    first_name VARCHAR(64),
    last_name VARCHAR(64),
    is_active VARCHAR(1) NOT NULL DEFAULT 'Y'
);

CREATE TABLE IF NOT EXISTS clinlims.role (
    id INTEGER PRIMARY KEY,
    name VARCHAR(128) NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS clinlims.system_user_role (
    system_user_id INTEGER NOT NULL REFERENCES clinlims.system_user(id),
    role_id INTEGER NOT NULL REFERENCES clinlims.role(id),
    PRIMARY KEY (system_user_id, role_id)
);

-- Reset seed tables idempotently
TRUNCATE TABLE
    clinlims.result,
    clinlims.analysis,
    clinlims.sample_item,
    clinlims.sample_human,
    clinlims.sample_organization,
    clinlims.sample,
    clinlims.patient,
    clinlims.person,
    clinlims.nc_event,
    clinlims.test,
    clinlims.test_section,
    clinlims.type_of_sample,
    clinlims.system_user_role,
    clinlims.role,
    clinlims.system_user
CASCADE;

-- 1. Test Users & Roles (test_spec.md Section 4.1)
INSERT INTO clinlims.system_user (id, login_name, first_name, last_name, is_active) VALUES
    (1001, 'qa_admin', 'QA', 'Admin', 'Y'),
    (1002, 'qa_labtech', 'QA', 'LabTech', 'Y'),
    (1003, 'qa_reporter', 'QA', 'Reporter', 'Y'),
    (1004, 'qa_revoked', 'QA', 'Revoked', 'Y');

INSERT INTO clinlims.role (id, name) VALUES
    (1, 'Global Administrator'),
    (2, 'Results'),
    (3, 'Validation'),
    (4, 'Reports'),
    (5, 'Reception'),
    (6, 'NonConformity');

INSERT INTO clinlims.system_user_role (system_user_id, role_id) VALUES
    (1001, 1),
    (1002, 2),
    (1002, 3),
    (1003, 4),
    (1004, 4);

-- 2. Lab Units (Test Sections) & Tests
INSERT INTO clinlims.test_section (id, name, description, is_active) VALUES
    (1, 'Hematology', 'Hematology Section', 'Y'),
    (2, 'Biochemistry', 'Clinical Biochemistry Section', 'Y'),
    (3, 'Microbiology', 'Clinical Microbiology Section', 'Y');

INSERT INTO clinlims.type_of_sample (id, description) VALUES
    (1, 'Whole Blood'),
    (2, 'Serum'),
    (3, 'Blood Culture Bottle');

INSERT INTO clinlims.test (id, name, description, test_section_id, is_active) VALUES
    (101, 'CBC', 'Complete Blood Count (CBC)', 1, 'Y'),
    (102, 'HGB', 'Hemoglobin', 1, 'Y'),
    (103, 'LFT', 'Liver Function Panel', 2, 'Y'),
    (104, 'K', 'Serum Potassium', 2, 'Y'),
    (105, 'BCX', 'Blood Culture', 3, 'Y'),
    (106, 'FORMULA_TEST', '=SUM(1,1)', 2, 'Y'),
    (107, 'ZH_TEST', '臨床生化檢驗中文項目', 2, 'Y');

-- 3. Synthetic Fictional Patients (for PHI-Safe Webhook & PHI Redaction checks)
INSERT INTO clinlims.person (id, first_name, last_name, primary_phone, email) VALUES
    (1, 'SyntheticAlice', 'Wonderland', '+886-912-345-678', 'alice.synthetic@example.invalid'),
    (2, 'SyntheticBob', 'Testing', '+1-555-234-5678', 'bob.synthetic@example.invalid');

INSERT INTO clinlims.patient (id, person_id, national_id, external_id, birth_date, gender) VALUES
    (1, 1, 'A123456789', 'ST-998877', DATE '1988-05-14', 'F'),
    (2, 2, 'B223456789', 'ST-998878', DATE '1979-11-23', 'M');

-- 4. 50 Deterministic Clinical Samples & Analyses
--    Hematology:   IDs  1..20 (17 released @ 4.0h TAT, 2 pending validation, 1 overdue @ 30h)
--    Biochemistry: IDs 21..38 (14 released @ 6.0h TAT incl. formula & zh-TW tests, 3 pending validation, 1 overdue @ 36h)
--    Microbiology: IDs 39..50 (10 released @ 20.0h TAT, 1 pending validation, 1 overdue @ 50h)
DO $$
DECLARE
    i INTEGER;
    v_sect INTEGER;
    v_test INTEGER;
    v_received TIMESTAMPTZ;
    v_completed TIMESTAMPTZ;
    v_released TIMESTAMPTZ;
    v_acc TEXT;
BEGIN
    FOR i IN 1..50 LOOP
        v_acc := format('OE-QA-%04s', i);

        IF i <= 20 THEN
            -- Hematology (20)
            v_sect := 1;
            v_test := CASE WHEN i = 1 THEN 102 ELSE 101 END;
            IF i <= 17 THEN
                v_received := NOW() - INTERVAL '3 days' + (i * INTERVAL '10 minutes');
                v_completed := v_received + INTERVAL '3 hours';
                v_released := v_received + INTERVAL '4 hours'; -- Exact 4.00h TAT
            ELSIF i <= 19 THEN
                -- Pending validation (completed, not released, <24h old)
                v_received := NOW() - INTERVAL '12 hours';
                v_completed := NOW() - INTERVAL '10 hours';
                v_released := NULL;
            ELSE
                -- Overdue #1 (30h old, unreleased)
                v_received := NOW() - INTERVAL '30 hours';
                v_completed := NULL;
                v_released := NULL;
            END IF;
        ELSIF i <= 38 THEN
            -- Biochemistry (18)
            v_sect := 2;
            IF i = 21 THEN
                v_test := 104; -- Serum Potassium (abnormal result attached below)
            ELSIF i = 22 THEN
                v_test := 106; -- =SUM(1,1) formula injection test
            ELSIF i = 23 THEN
                v_test := 107; -- Traditional Chinese test name
            ELSE
                v_test := 103;
            END IF;

            IF i <= 34 THEN
                v_received := NOW() - INTERVAL '2 days' + ((i - 20) * INTERVAL '10 minutes');
                v_completed := v_received + INTERVAL '5 hours';
                v_released := v_received + INTERVAL '6 hours'; -- Exact 6.00h TAT
            ELSIF i <= 37 THEN
                -- Pending validation (completed, not released, <24h old)
                v_received := NOW() - INTERVAL '10 hours';
                v_completed := NOW() - INTERVAL '8 hours';
                v_released := NULL;
            ELSE
                -- Overdue #2 (36h old, unreleased)
                v_received := NOW() - INTERVAL '36 hours';
                v_completed := NULL;
                v_released := NULL;
            END IF;
        ELSE
            -- Microbiology (12)
            v_sect := 3;
            v_test := 105;
            IF i <= 48 THEN
                v_received := NOW() - INTERVAL '4 days' + ((i - 38) * INTERVAL '10 minutes');
                v_completed := v_received + INTERVAL '18 hours';
                v_released := v_received + INTERVAL '20 hours'; -- Exact 20.00h TAT
            ELSIF i = 49 THEN
                -- Pending validation (completed, not released, <24h old)
                v_received := NOW() - INTERVAL '8 hours';
                v_completed := NOW() - INTERVAL '6 hours';
                v_released := NULL;
            ELSE
                -- Overdue #3 (50h old, unreleased)
                v_received := NOW() - INTERVAL '50 hours';
                v_completed := NULL;
                v_released := NULL;
            END IF;
        END IF;

        INSERT INTO clinlims.sample (id, accession_number, entered_date, received_date, status_id, lastupdated)
        VALUES (i, v_acc, v_received, v_received, 1, v_received);

        INSERT INTO clinlims.sample_item (id, samp_id, typeosamp_id, sort_order)
        VALUES (i, i, v_sect, 1);

        INSERT INTO clinlims.analysis (id, sampitem_id, test_id, test_sect_id, started_date, completed_date, released_date, lastupdated)
        VALUES (i, i, v_test, v_sect, v_received, v_completed, v_released, COALESCE(v_released, v_completed, v_received));
    END LOOP;
END
$$;

-- Link patients to the 2 samples with abnormal results
INSERT INTO clinlims.sample_human (id, samp_id, patient_id) VALUES
    (1, 1, 1),
    (2, 21, 2);

-- 5. Results: EXACTLY 2 abnormal/critical + 5 normal within reference range
INSERT INTO clinlims.result (id, analysis_id, result_type, value, min_normal, max_normal, lastupdated) VALUES
    -- 2 Abnormal / Critical Results
    (1, 1, 'N', '5.8', 12.0, 16.0, NOW() - INTERVAL '6 hours'),
    (2, 21, 'N', '6.9', 3.5, 5.1, NOW() - INTERVAL '4 hours'),
    -- 5 Normal Results (must NOT trigger MONITOR_ABNORMAL_RESULTS)
    (3, 2, 'N', '13.8', 12.0, 16.0, NOW() - INTERVAL '12 hours'),
    (4, 3, 'N', '14.2', 12.0, 16.0, NOW() - INTERVAL '12 hours'),
    (5, 24, 'N', '4.1', 3.5, 5.1, NOW() - INTERVAL '12 hours'),
    (6, 25, 'N', '4.5', 3.5, 5.1, NOW() - INTERVAL '12 hours'),
    (7, 26, 'N', '4.0', 3.5, 5.1, NOW() - INTERVAL '12 hours');

-- 6. Non-Conformity Events: EXACTLY 1 open > 7 days (+ 1 recent open + 1 closed)
INSERT INTO clinlims.nc_event (id, nce_number, title, name, status, severity, report_date, date_completed) VALUES
    (1, 'NCE-QA-001', 'Cold chain breach 檢體冷鏈異常', 'NCE-QA-001', 'OPEN', 'HIGH', CURRENT_DATE - 10, NULL),
    (2, 'NCE-QA-002', 'Recent minor label issue', 'NCE-QA-002', 'OPEN', 'LOW', CURRENT_DATE - 3, NULL),
    (3, 'NCE-QA-003', 'Resolved historical NCE', 'NCE-QA-003', 'CLOSED', 'MEDIUM', CURRENT_DATE - 20, CURRENT_DATE - 5);
