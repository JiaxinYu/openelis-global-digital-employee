-- Idempotent synthetic test account (same rules as deploy/access-control/scripts/gen_accounts.py): one lab unit, non-admin, idle timeout 15 min, password expiry today+90 days.
-- @HASH@ is either NULL (keep the existing password) or a quoted bcrypt hash.  No secret is ever printed.
DO $$ DECLARE sid numeric; lid numeric; mapid numeric; h text := @HASH@; BEGIN
  SELECT id INTO sid FROM clinlims.system_user WHERE login_name='@LOGIN@';
  IF sid IS NULL THEN sid:=nextval('clinlims.system_user_seq');
    INSERT INTO clinlims.system_user(id,login_name,first_name,last_name,initials,is_active,is_employee,lastupdated)
    VALUES (sid,'@LOGIN@','@FIRST@','@LAST@','@FIRST1@@LAST1@','Y','N',now());
  ELSE UPDATE clinlims.system_user SET is_active='Y' WHERE id=sid AND NOT EXISTS
       (SELECT 1 FROM clinlims.login_user WHERE login_name='@LOGIN@' AND account_disabled='Y'); END IF;
  SELECT id INTO lid FROM clinlims.login_user WHERE login_name='@LOGIN@';
  IF lid IS NULL THEN lid:=nextval('clinlims.login_user_seq');
    INSERT INTO clinlims.login_user(id,login_name,password,password_expired_dt,account_locked,account_disabled,is_admin,user_time_out,last_updated)
    VALUES (lid,'@LOGIN@',h,current_date+90,'N','N','N','15',now());
  ELSE UPDATE clinlims.login_user SET is_admin='N', user_time_out='15',
       password=COALESCE(h,password), password_expired_dt=CASE WHEN h IS NULL THEN password_expired_dt ELSE current_date+90 END WHERE id=lid; END IF;
  DELETE FROM clinlims.system_user_role WHERE system_user_id=sid;
  INSERT INTO clinlims.system_user_role(system_user_id,role_id) SELECT sid, unnest(ARRAY[5,10,7]::int[]);
  SELECT lab_unit_role_map_id INTO mapid FROM clinlims.lab_unit_roles WHERE system_user_id=sid LIMIT 1;
  IF mapid IS NULL THEN mapid:=nextval('clinlims.lab_unit_role_map_lab_unit_role_map_id_seq');
    INSERT INTO clinlims.lab_unit_role_map(lab_unit_role_map_id,lab_unit) VALUES (mapid,'@UNIT@');
    INSERT INTO clinlims.user_lab_unit_roles(system_user_id,last_updated) VALUES (sid,now()) ON CONFLICT DO NOTHING;
    INSERT INTO clinlims.lab_unit_roles(system_user_id,lab_unit_role_map_id) VALUES (sid,mapid);
  END IF;
  UPDATE clinlims.lab_unit_role_map SET lab_unit='@UNIT@' WHERE lab_unit_role_map_id=mapid;
  DELETE FROM clinlims.lab_roles WHERE lab_unit_role_map_id=mapid;
  INSERT INTO clinlims.lab_roles(lab_unit_role_map_id,role) SELECT mapid, unnest(ARRAY[5,10,7]::int[]);
END $$;
