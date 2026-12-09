-- Remove a synthetic test account created by apply.sh.  If the account already has history rows (foreign keys) it is DISABLED instead of deleted.
DO $$ DECLARE sid numeric; maps numeric[]; BEGIN
  SELECT id INTO sid FROM clinlims.system_user WHERE login_name='@LOGIN@';
  IF sid IS NULL THEN
    DELETE FROM clinlims.login_user WHERE login_name='@LOGIN@';
    RETURN;
  END IF;
  SELECT array_agg(lab_unit_role_map_id) INTO maps FROM clinlims.lab_unit_roles WHERE system_user_id=sid;
  BEGIN
    DELETE FROM clinlims.lab_roles WHERE lab_unit_role_map_id = ANY(COALESCE(maps,'{}'));
    DELETE FROM clinlims.lab_unit_roles WHERE system_user_id=sid;
    DELETE FROM clinlims.lab_unit_role_map WHERE lab_unit_role_map_id = ANY(COALESCE(maps,'{}'));
    DELETE FROM clinlims.user_lab_unit_roles WHERE system_user_id=sid;
    DELETE FROM clinlims.system_user_role WHERE system_user_id=sid;
    DELETE FROM clinlims.login_user WHERE login_name='@LOGIN@';
    DELETE FROM clinlims.system_user WHERE id=sid;
  EXCEPTION WHEN foreign_key_violation THEN
    UPDATE clinlims.login_user SET account_disabled='Y' WHERE login_name='@LOGIN@';
    UPDATE clinlims.system_user SET is_active='N' WHERE id=sid;
    RAISE NOTICE 'account @LOGIN@ has history rows: disabled instead of deleted';
  END;
END $$;
