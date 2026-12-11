
-- 外層用 $do$ 而不是 $$：apply_demo_user.sh 會把雜湊以 $oe_demo_hash$…$oe_demo_hash$ 嵌進來，雜湊本身含 "$2a$"，不能和外層 $$ 衝突
BEGIN;
DO $do$
DECLARE sid numeric; lid numeric; mapid numeric;
BEGIN
  SELECT id INTO sid FROM clinlims.system_user WHERE login_name='astai2026';
  IF sid IS NULL THEN
    sid := nextval('clinlims.system_user_seq');
    INSERT INTO clinlims.system_user(id,login_name,first_name,last_name,initials,is_active,is_employee,lastupdated)
      VALUES (sid,'astai2026','Demo','astai','DA','Y','N',now());
  ELSE
    UPDATE clinlims.system_user SET first_name='Demo', last_name='astai', is_active='Y' WHERE id=sid;
  END IF;
  SELECT id INTO lid FROM clinlims.login_user WHERE login_name='astai2026';
  IF lid IS NULL THEN
    lid := nextval('clinlims.login_user_seq');
    INSERT INTO clinlims.login_user(id,login_name,password,password_expired_dt,account_locked,account_disabled,is_admin,user_time_out,last_updated)
      VALUES (lid,'astai2026','__PW_HASH__', now()+interval '10 years','N','N','N','220',now());
  ELSE
    UPDATE clinlims.login_user SET password='__PW_HASH__', password_expired_dt=now()+interval '10 years', account_locked='N', account_disabled='N', is_admin='N' WHERE id=lid;
  END IF;
  -- 全域角色：不給 Global Administrator / User Account Administrator
  DELETE FROM clinlims.system_user_role WHERE system_user_id=sid;
  INSERT INTO clinlims.system_user_role(system_user_id,role_id) VALUES (sid,4),(sid,5),(sid,10),(sid,7);
  -- 實驗室單位角色（OWC1-01）：DEMO 只綁單一單位（__LAB_UNIT__ = ACL_DEMO_UNIT 的 test_section id；未指定時為 AllLabUnits，但閘道／DE 對未指定單位的 DEMO 一律無範圍）上的 Reception / Results / Validation / Reports
  SELECT lab_unit_role_map_id INTO mapid FROM clinlims.lab_unit_roles WHERE system_user_id=sid;
  IF mapid IS NULL THEN
    mapid := nextval('clinlims.lab_unit_role_map_lab_unit_role_map_id_seq');
    INSERT INTO clinlims.lab_unit_role_map(lab_unit_role_map_id,lab_unit) VALUES (mapid,'__LAB_UNIT__');
    INSERT INTO clinlims.user_lab_unit_roles(system_user_id,last_updated) VALUES (sid,now()) ON CONFLICT DO NOTHING;
    INSERT INTO clinlims.lab_unit_roles(system_user_id,lab_unit_role_map_id) VALUES (sid,mapid);
  END IF;
  UPDATE clinlims.lab_unit_role_map SET lab_unit='__LAB_UNIT__' WHERE lab_unit_role_map_id=mapid;
  DELETE FROM clinlims.lab_roles WHERE lab_unit_role_map_id=mapid;
  INSERT INTO clinlims.lab_roles(lab_unit_role_map_id,role) VALUES (mapid,4),(mapid,5),(mapid,10),(mapid,7);
END $do$;
COMMIT;
