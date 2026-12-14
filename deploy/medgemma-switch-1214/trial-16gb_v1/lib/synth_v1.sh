# synth_v1.sh - medgemma-switch-1214 (copied from hide-model-1212-pkg_v3/lib/synth.sh, prefix mg1214_): throw-away SYNTHETIC OpenELIS login accounts for the in-place verification.  Sourced by apply.sh of deploy-medgemma-trial_v1 (needs: $D docker cmd, $DB db container, $API_CT, $GW_CT, $MICRO_ID, $W1).
# Passwords are generated on the host, live only in shell variables, travel to the container over STDIN (never a command line) and are never printed.
# Same pattern as deploy-mfa-1211_v2/lib/synth.sh; the expiry date is time-zone safe (latest calendar date anywhere + 3 days, computed in the database).
#   $SYNTH_T1 (mg1214_t1_<random>) : ordinary user, roles Reception + Results      $SYNTH_ADM (mg1214_adm_<random>) : administrator (login_user.is_admin = Y, role Global Administrator)
# review L11: the names carry a random suffix (set by apply.sh for every run), the cleanup covers EVERY mg1214_* account that exists (also left-overs of an earlier run / of v1), and
# synth_left counts accounts in ANY state - an account that could only be disabled, not deleted, is a left-over and fails the verification.
synth_logins(){   # this run's two names + every mg1214_* login in the database (names are restricted to [A-Za-z0-9_] before they are used in SQL)
  { echo "${SYNTH_T1:-}"; echo "${SYNTH_ADM:-}"; psql_pg -c "select login_name from clinlims.system_user where login_name like 'mg1214\\_%' union select login_name from clinlims.login_user where login_name like 'mg1214\\_%'" 2>/dev/null; } | tr -d '\r' | grep -E '^mg1214_[A-Za-z0-9_]{1,24}$' | LC_ALL=C sort -u
}
psql_pg(){ $D exec -i "$DB" psql -X -q -At -v ON_ERROR_STOP=1 -U postgres -d clinlims "$@"; }
synth_pw(){ openssl rand -hex 12 2>/dev/null || "$PY3" -I -c 'import secrets;print(secrets.token_hex(12))'; }
synth_hash(){   # stdin = password -> prints a bcrypt $2a$ hash (libxcrypt in the DE image; identical algorithm to $2b$ for ASCII passwords)
  $D exec -i "$API_CT" python -W ignore -c 'import sys,crypt;pw=sys.stdin.read().strip();h=crypt.crypt(pw,crypt.mksalt(crypt.METHOD_BLOWFISH,rounds=1024));assert h.startswith("$2");print("$2a$"+h[4:])' 2>/dev/null | tr -d '\r\n'
}
SYNTH_CREATE_SQL='
BEGIN;
DO $do$
DECLARE sid numeric; lid numeric; mapid numeric;
BEGIN
  SELECT id INTO sid FROM clinlims.system_user WHERE login_name=$l$__LOGIN__$l$;
  IF sid IS NULL THEN
    sid := nextval($s$clinlims.system_user_seq$s$);
    INSERT INTO clinlims.system_user(id,login_name,first_name,last_name,initials,is_active,is_employee,lastupdated) VALUES (sid,$l$__LOGIN__$l$,$f$Synthetic$f$,$f$mg1214$f$,$i$SM$i$,$y$Y$y$,$n$N$n$,now());
  END IF;
  UPDATE clinlims.system_user SET is_active=$y$Y$y$ WHERE id=sid;
  SELECT id INTO lid FROM clinlims.login_user WHERE login_name=$l$__LOGIN__$l$;
  IF lid IS NULL THEN
    lid := nextval($s$clinlims.login_user_seq$s$);
    INSERT INTO clinlims.login_user(id,login_name,password,password_expired_dt,account_locked,account_disabled,is_admin,user_time_out,last_updated)
      VALUES (lid,$l$__LOGIN__$l$,$oe_h$__HASH__$oe_h$, ((now() AT TIME ZONE $z$UTC$z$) + interval $x$14 hours$x$)::date + 3,$n$N$n$,$n$N$n$,$a$__ADMIN__$a$,$t$220$t$,now());
  ELSE
    UPDATE clinlims.login_user SET password=$oe_h$__HASH__$oe_h$, password_expired_dt=((now() AT TIME ZONE $z$UTC$z$) + interval $x$14 hours$x$)::date + 3, account_locked=$n$N$n$, account_disabled=$n$N$n$, is_admin=$a$__ADMIN__$a$ WHERE id=lid;
  END IF;
  DELETE FROM clinlims.system_user_role WHERE system_user_id=sid;
  INSERT INTO clinlims.system_user_role(system_user_id,role_id) SELECT sid,id FROM clinlims.system_role WHERE trim(name) IN ($r1$__ROLE1__$r1$,$r2$__ROLE2__$r2$);
  SELECT lab_unit_role_map_id INTO mapid FROM clinlims.lab_unit_roles WHERE system_user_id=sid;
  IF mapid IS NULL THEN
    mapid := nextval($s$clinlims.lab_unit_role_map_lab_unit_role_map_id_seq$s$);
    INSERT INTO clinlims.lab_unit_role_map(lab_unit_role_map_id,lab_unit) VALUES (mapid,$u$__UNIT__$u$);
    INSERT INTO clinlims.user_lab_unit_roles(system_user_id,last_updated) VALUES (sid,now()) ON CONFLICT DO NOTHING;
    INSERT INTO clinlims.lab_unit_roles(system_user_id,lab_unit_role_map_id) VALUES (sid,mapid);
  END IF;
  UPDATE clinlims.lab_unit_role_map SET lab_unit=$u$__UNIT__$u$ WHERE lab_unit_role_map_id=mapid;
  DELETE FROM clinlims.lab_roles WHERE lab_unit_role_map_id=mapid;
  INSERT INTO clinlims.lab_roles(lab_unit_role_map_id,role) SELECT mapid,id FROM clinlims.system_role WHERE trim(name) IN ($a$Reception$a$,$b$Results$b$);
END $do$;
COMMIT;'
synth_create(){   # $1 login  $2 = Y for an administrator account (N otherwise)  $3 $4 = global role names ; password on stdin -> account in unit $MICRO_ID
  local h sql; h="$(synth_hash)"; case "$h" in '$2a$'*) ;; *) return 1 ;; esac
  sql="${SYNTH_CREATE_SQL//__LOGIN__/$1}"; sql="${sql//__ADMIN__/$2}"; sql="${sql//__ROLE1__/$3}"; sql="${sql//__ROLE2__/$4}"; sql="${sql//__UNIT__/$MICRO_ID}"; sql="${sql//__HASH__/$h}"
  printf '%s\n' "$sql" | psql_pg >/dev/null 2>"$W1.synerr" || { sed 's/\$2a\$[^ ]*/<hash>/g' "$W1.synerr" | tail -2; return 1; }
}
gw_acl(){   # $1 = mfa/reset | lockout/unlock   $2 login : gateway machine endpoint, guard token read INSIDE the container (never printed)
  $D exec -i "$GW_CT" python3 - "$1" "$2" <<'PY' >/dev/null 2>&1
import json, os, sys, urllib.request
tok = os.environ.get("GUARD_STATUS_TOKEN") or open(os.environ["GUARD_STATUS_TOKEN_FILE"]).read().strip()
req = urllib.request.Request("http://127.0.0.1:%s/_acl/%s" % (os.environ.get("ACL_PORT", "8080"), sys.argv[1]), data=json.dumps({"login": sys.argv[2], "by": "medgemma-1214-deploy"}).encode(), headers={"X-Guard-Token": tok, "Content-Type": "application/json"})
urllib.request.urlopen(req, timeout=5).read()
PY
}
synth_cleanup(){   # idempotent; removes every mutable trace (accounts, role rows, rate rows, suspensions, conversations) and clears (never deletes) guard alerts; the append-only audit rows stay
  local lg
  for lg in $(synth_logins); do
    gw_acl mfa/reset "$lg"; gw_acl lockout/unlock "$lg"
    psql_pg <<SQL >/dev/null 2>&1
BEGIN;
DELETE FROM agent_meta.chat_rate_event WHERE user_id IN (SELECT id::text FROM clinlims.system_user WHERE login_name='$lg');
DELETE FROM agent_meta.user_suspension WHERE login_name='$lg';
UPDATE agent_meta.guard_strike SET alert_cleared_at=now(), alert_cleared_by='medgemma-1214-deploy' WHERE login_name='$lg' AND alert_cleared_at IS NULL;
COMMIT;
SQL
    psql_pg <<SQL >/dev/null 2>&1
BEGIN;
DELETE FROM agent_meta.messages WHERE conversation_id IN (SELECT id FROM agent_meta.conversations WHERE user_id IN (SELECT id::text FROM clinlims.system_user WHERE login_name='$lg'));
DELETE FROM agent_meta.conversations WHERE user_id IN (SELECT id::text FROM clinlims.system_user WHERE login_name='$lg');
COMMIT;
SQL
    # OpenELIS writes a "password will expire" notification for an account at sign-in; that row references the account (own statement: the table does not exist in every OE version)
    psql_pg -c "DELETE FROM clinlims.notifications WHERE user_id IN (SELECT id FROM clinlims.system_user WHERE login_name='$lg')" >/dev/null 2>&1
    # delete the account; when an FK keeps it (history tables) fall back to disabling it with an unusable password
    psql_pg <<SQL >/dev/null 2>&1 || psql_pg -c "UPDATE clinlims.login_user SET account_disabled='Y', account_locked='Y', password='!disabled-mg1214' WHERE login_name='$lg'; UPDATE clinlims.system_user SET is_active='N' WHERE login_name='$lg';" >/dev/null 2>&1
BEGIN;
CREATE TEMP TABLE _m AS SELECT r.lab_unit_role_map_id AS mid, s.id AS sid FROM clinlims.lab_unit_roles r JOIN clinlims.system_user s ON s.id=r.system_user_id WHERE s.login_name='$lg';
DELETE FROM clinlims.lab_roles WHERE lab_unit_role_map_id IN (SELECT mid FROM _m);
DELETE FROM clinlims.lab_unit_roles WHERE system_user_id IN (SELECT sid FROM _m);
DELETE FROM clinlims.lab_unit_role_map WHERE lab_unit_role_map_id IN (SELECT mid FROM _m);
DELETE FROM clinlims.user_lab_unit_roles WHERE system_user_id IN (SELECT id FROM clinlims.system_user WHERE login_name='$lg');
DELETE FROM clinlims.system_user_role WHERE system_user_id IN (SELECT id FROM clinlims.system_user WHERE login_name='$lg');
DELETE FROM clinlims.login_user WHERE login_name='$lg';
DELETE FROM clinlims.system_user WHERE login_name='$lg';
COMMIT;
SQL
  done
  return 0
}
synth_left(){ psql_pg -c "select (select count(*) from (select login_name from clinlims.login_user where login_name like 'mg1214\\_%' union select login_name from clinlims.system_user where login_name like 'mg1214\\_%') x) || '|' || (select count(*) from agent_meta.guard_strike where login_name like 'mg1214\\_%' and alert_cleared_at is null)" 2>/dev/null | head -1; }
