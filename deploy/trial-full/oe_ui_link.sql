-- oe-full：讓 labsim 合成檢體在 OpenELIS UI 看得到（只動 accession 以 SIM26- 開頭的合成資料與新建的 SIM 病人）
-- 1) 狀態：analysis 已發報告→Finalized(6)；已完成未發→Technical Acceptance(15，待驗證)；未完成→Not Tested(4，未開始)
--    sample：全部 finalized→Testing finished(3)；有任何完成→Testing Started(2)；否則 Test Entered(1)；sample_item→SampleEntered(20)
-- 2) 30 位合成病人（person/patient/patient_identity NATIONAL=SIM…），每個合成檢體輪流掛一位（sample_human）
-- 3) 序號：把 Hibernate 用的 *_seq 調到 MAX(id)，避免之後在 UI 建單撞號
BEGIN;
UPDATE clinlims.analysis a SET status_id = CASE WHEN a.released_date IS NOT NULL THEN 6 WHEN a.completed_date IS NOT NULL THEN 15 ELSE 4 END,
       entry_date = COALESCE(a.entry_date, a.started_date, a.lastupdated), is_reportable = COALESCE(a.is_reportable,'Y'),
       type_of_sample_name = COALESCE(a.type_of_sample_name, 'SIM Whole Blood')
  FROM clinlims.sample_item si JOIN clinlims.sample s ON s.id = si.samp_id
 WHERE a.sampitem_id = si.id AND s.accession_number LIKE 'SIM26-%';
UPDATE clinlims.sample_item si SET status_id = 20 FROM clinlims.sample s WHERE s.id = si.samp_id AND s.accession_number LIKE 'SIM26-%';
UPDATE clinlims.sample s SET domain = 'H', status_id = x.st, sys_user_id = COALESCE(s.sys_user_id, 1)
  FROM (SELECT si.samp_id, CASE WHEN bool_and(a.status_id = 6) THEN 3 WHEN bool_or(a.status_id IN (6,15)) THEN 2 ELSE 1 END st
          FROM clinlims.analysis a JOIN clinlims.sample_item si ON si.id = a.sampitem_id GROUP BY si.samp_id) x
 WHERE x.samp_id = s.id AND s.accession_number LIKE 'SIM26-%';
UPDATE clinlims.result r SET is_reportable = COALESCE(r.is_reportable,'Y'), sort_order = COALESCE(r.sort_order,1)
  FROM clinlims.analysis a JOIN clinlims.sample_item si ON si.id=a.sampitem_id JOIN clinlims.sample s ON s.id=si.samp_id
 WHERE r.analysis_id = a.id AND s.accession_number LIKE 'SIM26-%';

-- 合成病人（重跑時先清掉舊的 SIM 病人連結）
DELETE FROM clinlims.sample_human sh USING clinlims.sample s WHERE sh.samp_id = s.id AND s.accession_number LIKE 'SIM26-%';
CREATE TEMP TABLE sim_names(n int, last text, first text, g text, bd date) ON COMMIT DROP;
INSERT INTO sim_names
SELECT i, (ARRAY['陳','林','黃','張','李','王','吳','劉','蔡','楊'])[1 + (i % 10)] || '（模擬）',
       (ARRAY['志明','淑芬','建宏','雅婷','家豪','怡君','俊傑','美玲','冠宇','佩珊'])[1 + ((i * 7) % 10)] || lpad(i::text, 2, '0'),
       CASE WHEN i % 2 = 0 THEN 'M' ELSE 'F' END, date '1950-01-01' + (i * 811) % 25000
  FROM generate_series(1, 30) i;
DO $$
DECLARE r record; pid bigint; paid bigint;
BEGIN
  FOR r IN SELECT * FROM sim_names ORDER BY n LOOP
    SELECT p.id INTO paid FROM clinlims.patient p WHERE p.national_id = 'SIM' || lpad(r.n::text, 6, '0');
    IF paid IS NULL THEN
      pid := nextval('clinlims.person_seq');
      INSERT INTO clinlims.person(id, last_name, first_name, lastupdated) VALUES (pid, r.last, r.first, now());
      paid := nextval('clinlims.patient_seq');
      INSERT INTO clinlims.patient(id, person_id, gender, birth_date, entered_birth_date, national_id, lastupdated, fhir_uuid)
        VALUES (paid, pid, r.g, r.bd, to_char(r.bd, 'DD/MM/YYYY'), 'SIM' || lpad(r.n::text, 6, '0'), now(), clinlims.uuid_generate_v4());
      INSERT INTO clinlims.patient_identity(id, identity_type_id, patient_id, identity_data, lastupdated)
        VALUES (nextval('clinlims.patient_identity_seq'), 1, paid, 'SIM' || lpad(r.n::text, 6, '0'), now());
    END IF;
  END LOOP;
END $$;
INSERT INTO clinlims.sample_human(id, samp_id, patient_id, lastupdated)
SELECT nextval('clinlims.sample_human_seq'), s.id,
       (SELECT p.id FROM clinlims.patient p WHERE p.national_id = 'SIM' || lpad((1 + (s.id % 30))::text, 6, '0')), now()
  FROM clinlims.sample s WHERE s.accession_number LIKE 'SIM26-%';
COMMIT;
SELECT setval('clinlims.sample_seq', GREATEST((SELECT MAX(id) FROM clinlims.sample)::bigint, 1));
SELECT setval('clinlims.sample_item_seq', GREATEST((SELECT MAX(id) FROM clinlims.sample_item)::bigint, 1));
SELECT setval('clinlims.analysis_seq', GREATEST((SELECT MAX(id) FROM clinlims.analysis)::bigint, 1));
SELECT setval('clinlims.result_seq', GREATEST((SELECT MAX(id) FROM clinlims.result)::bigint, 1));
SELECT setval('clinlims.test_seq', GREATEST((SELECT MAX(id) FROM clinlims.test)::bigint, 1));
SELECT setval('clinlims.test_section_seq', GREATEST((SELECT MAX(id) FROM clinlims.test_section)::bigint, 1));
SELECT setval('clinlims.localization_seq', GREATEST((SELECT MAX(id) FROM clinlims.localization)::bigint, 1));
SELECT setval('clinlims.localization_value_seq', GREATEST((SELECT MAX(id) FROM clinlims.localization_value)::bigint, 1));
SELECT 'samples', count(*) FROM clinlims.sample WHERE accession_number LIKE 'SIM26-%';
SELECT 'linked', count(*) FROM clinlims.sample_human sh JOIN clinlims.sample s ON s.id=sh.samp_id WHERE s.accession_number LIKE 'SIM26-%' AND sh.patient_id IS NOT NULL;
SELECT 'analysis_status', status_id, count(*) FROM clinlims.analysis GROUP BY status_id ORDER BY 2;
