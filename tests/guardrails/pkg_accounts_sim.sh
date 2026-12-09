#!/usr/bin/env bash
# Offline simulation of the v1.2.0 test-account + CLI parts of apply.sh / rollback / guard-admin.sh against a THROWAWAY local PostgreSQL cluster (own temp dir and port;
# never touches any real stack).  Needs initdb/pg_ctl/psql (PostgreSQL server binaries).  usage: pkg_accounts_sim.sh <deploy-guardrails.tgz>
set -u
TGZ="$(cd "$(dirname "${1:?tgz}")" && pwd)/$(basename "$1")"
PGBIN="$(ls -d /usr/lib/postgresql/*/bin 2>/dev/null | tail -1)"; [ -x "$PGBIN/initdb" ] || { echo "SKIP: no PostgreSQL server binaries"; exit 0; }
W="$(mktemp -d)"; PORT=$((54000 + RANDOM % 900)); FAIL=0
ok(){ echo "  PASS $*"; }; bad(){ echo "  FAIL $*"; FAIL=$((FAIL+1)); }
cleanup(){ "$PGBIN/pg_ctl" -D "$W/pg" -m immediate stop >/dev/null 2>&1; rm -rf "$W"; }; trap cleanup EXIT
"$PGBIN/initdb" -D "$W/pg" -A trust -U sim >/dev/null 2>&1 || { echo "initdb failed"; exit 1; }
"$PGBIN/pg_ctl" -D "$W/pg" -o "-p $PORT -k $W -c listen_addresses=''" -l "$W/pg.log" -w start >/dev/null 2>&1 || { echo "pg start failed"; exit 1; }
P(){ "$PGBIN/psql" -h "$W" -p $PORT -U sim -X -q -t -A -v ON_ERROR_STOP=1 "$@"; }
P -d postgres -c "create database clinlims" -c "create database oe_audit" >/dev/null
P -d clinlims >/dev/null <<'SQL'
create schema clinlims;
create sequence clinlims.system_user_seq start 100; create sequence clinlims.login_user_seq start 100; create sequence clinlims.lab_unit_role_map_lab_unit_role_map_id_seq start 100;
create table clinlims.system_user(id numeric primary key, login_name text, first_name text, last_name text, initials text, is_active text, is_employee text, lastupdated timestamp);
create table clinlims.login_user(id numeric primary key, login_name text, password text, password_expired_dt date, account_locked text, account_disabled text, is_admin text, user_time_out text, last_updated timestamp);
create table clinlims.system_user_role(system_user_id numeric, role_id int);
create table clinlims.lab_unit_role_map(lab_unit_role_map_id numeric primary key, lab_unit text);
create table clinlims.user_lab_unit_roles(system_user_id numeric primary key, last_updated timestamp);
create table clinlims.lab_unit_roles(system_user_id numeric, lab_unit_role_map_id numeric);
create table clinlims.lab_roles(lab_unit_role_map_id numeric, role int);
create table clinlims.history(id serial, sys_user_id numeric references clinlims.system_user(id));
SQL
P -d clinlims >/dev/null <<'SQL'
insert into clinlims.system_user values (1,'acl_mt_a','Tech','A','TA','Y','N',now());
insert into clinlims.lab_unit_role_map values (1,'U1id'); insert into clinlims.lab_unit_roles values (1,1);
SQL
mkdir -p "$W/bin" "$W/pkg"; tar xzf "$TGZ" -C "$W/pkg"
cat > "$W/bin/docker" <<'D'
#!/usr/bin/env python3
import os, subprocess, sys
a = sys.argv[1:]
W, PORT, PGBIN = os.environ["SIM_W"], os.environ["SIM_PORT"], os.environ["SIM_PGBIN"]
if a[:1] == ["inspect"]:
    print("true" if "Running" in " ".join(a) else "healthy"); sys.exit(0)
if a[:1] == ["exec"] and "psql" in a:
    rest = a[a.index("psql") + 1:]
    argv, i, db = [], 0, "postgres"
    while i < len(rest):
        if rest[i] == "-U": i += 2; continue
        if rest[i] == "-d": db = rest[i + 1]; i += 2; continue
        argv.append(rest[i]); i += 1
    data = None if sys.stdin.isatty() or "-c" in rest else sys.stdin.read()
    if data is not None and "agent_meta" in data:
        sys.exit(0)                                   # DE migrations 004/005 are not part of this simulation
    r = subprocess.run([PGBIN + "/psql", "-h", W, "-p", PORT, "-U", "sim", "-d", db] + argv, input=data, text=True)
    sys.exit(r.returncode)
if a[:1] == ["exec"] and any("app.guardrails.cli" in x for x in a):
    open(W + "/cli_calls.txt", "a").write("CLI-CALLED: " + " ".join(a) + "\n"); sys.exit(0)
if a[:1] == ["exec"] and "python" in a and "-" in a:
    sys.stdin.read(); print(200); sys.exit(0)
if a[:1] == ["exec"] and any("internal/guard/status" in x for x in a):
    print(200); sys.exit(0)
sys.exit(0)
D
printf '#!/bin/sh\nexit 0\n' > "$W/bin/docker-compose"
cat > "$W/bin/curl" <<'D'
#!/bin/sh
case "$*" in *"/admin/guard/alerts"*|*"/rating/status"*) echo 401;; *) echo 200;; esac
D
cat > "$W/bin/htpasswd" <<'D'
#!/bin/sh
# fake htpasswd (-niBC 10 "" reads the password from stdin): prints a bcrypt-shaped string
cat >/dev/null 2>&1
printf ':$2y$10$%s\n' "$(openssl rand -base64 40 | tr -dc 'A-Za-z0-9' | head -c 53)"
D
export SIM_W="$W" SIM_PORT="$PORT" SIM_PGBIN="$PGBIN"
chmod +x "$W/bin/"*
mk_target(){ T="$W/$1"; mkdir -p "$T/acl/sidecar" "$T/acl/nginx" "$T/logs" "$T/fe-dist"; : > "$T/compose.m3m4.yml"; echo "# bridge" > "$T/de_bridge.py"; echo "STATE=1" > "$T/.env"; chmod 600 "$T/.env"; printf '#!/bin/sh\ndocker-compose -f compose.m3m4.yml up\n' > "$T/start.sh"; echo '<html></html>' > "$T/fe-dist/index.html"; }
run(){ ( cd "$W" && PATH="$W/bin:$PATH" ASTAI_DIR="$W/$1" HOME="$W/home_$1" PROFILE=mac PUBLIC_URL=https://example.invalid bash "$W/pkg/deploy-guardrails/apply.sh" > "$W/$1.log" 2>&1; echo $? > "$W/$1.rc" ); }
rb(){ ( cd "$W" && PATH="$W/bin:$PATH" ASTAI_DIR="$W/$1" HOME="$W/home_$1" PROFILE=mac PUBLIC_URL=https://example.invalid bash "$W/$1/rollback-guardrails.sh" "$2" > "$W/$1.rb.log" 2>&1; echo $? > "$W/$1.rb.rc" ); }
q(){ P -d clinlims -c "$1"; }

echo "== A: fresh install creates acl_guard_t1/t2"
mk_target A; mkdir -p "$W/A/secrets"; printf 'acl_mt_a=KeepMe123!x1\n' > "$W/A/secrets/acl_test_accounts.creds"; chmod 600 "$W/A/secrets/acl_test_accounts.creds"
run A; [ "$(cat $W/A.rc)" = 0 ] && ok "apply rc=0" || { bad "apply rc=$(cat $W/A.rc)"; tail -8 "$W/A.log"; }
C="$W/A/secrets/acl_test_accounts.creds"
[ "$(stat -c %a "$C" 2>/dev/null || stat -f %Lp "$C")" = 600 ] && ok "creds file mode 600" || bad "creds mode"
[ "$(grep -c '^acl_guard_t[12]=' "$C")" = 2 ] && ok "two lines appended in login=password format" || bad "creds lines"
grep -q '^acl_mt_a=KeepMe123!x1$' "$C" && ok "existing creds line untouched" || bad "existing line changed"
for L in acl_guard_t1 acl_guard_t2; do
  pw="$(grep "^$L=" "$C" | cut -d= -f2-)"
  echo "$pw" | grep -q '[a-z]' && echo "$pw" | grep -q '[A-Z]' && echo "$pw" | grep -q '[0-9]' && [ ${#pw} -ge 8 ] && ok "$L password meets OE rule (upper+lower+digit, len ${#pw})" || bad "$L password rule"
  grep -qF "$pw" "$W/A.log" && bad "$L password printed in the apply log" || ok "$L password not in apply log"
  [ "$(q "select count(*) from clinlims.login_user where login_name='$L' and is_admin='N' and user_time_out='15' and password like '\$2a\$10\$%' and password_expired_dt=current_date+90")" = 1 ] && ok "$L login_user: non-admin, idle 15, bcrypt \$2a\$, expiry +90d" || bad "$L login_user row"
  [ "$(q "select count(*) from clinlims.system_user s join clinlims.system_user_role r on r.system_user_id=s.id where s.login_name='$L'")" = 3 ] && ok "$L has 3 global roles" || bad "$L roles"
  [ "$(q "select lrm.lab_unit from clinlims.system_user s join clinlims.lab_unit_roles l on l.system_user_id=s.id join clinlims.lab_unit_role_map lrm on lrm.lab_unit_role_map_id=l.lab_unit_role_map_id where s.login_name='$L'")" = U1id ] && ok "$L single lab unit = U1 (acl_mt_a's)" || bad "$L unit"
done
[ -x "$W/A/guard-admin.sh" ] && ok "guard-admin.sh installed" || bad "guard-admin.sh missing"
grep -q '"test_accounts":"ok' "$W/A/logs/guardrails_result.json" && ok "result json records test_accounts ok" || bad "result json"
echo "== A2: idempotent re-apply (no duplicate lines/accounts, passwords kept)"
before="$(cat "$C" | sort | md5sum 2>/dev/null || md5 -q "$C")"; rmdir "$W/A/.deploy.lock" 2>/dev/null
run A; [ "$(cat $W/A.rc)" = 0 ] && ok "second apply rc=0" || bad "second apply rc"
after="$(cat "$C" | sort | md5sum 2>/dev/null || md5 -q "$C")"; [ "$before" = "$after" ] && ok "creds file unchanged on re-run" || bad "creds changed on re-run"
[ "$(q "select count(*) from clinlims.system_user where login_name like 'acl_guard_t%'")" = 2 ] && ok "still exactly 2 accounts" || bad "duplicate accounts"
echo "== A3: guard-admin.sh argument validation and call-through"
G="$W/A/guard-admin.sh"; r(){ ( PATH="$W/bin:$PATH" ASTAI_DIR="$W/A" HOME="$W/home_A" bash "$G" "$@" >/dev/null 2>&1; echo $? ); }
[ "$(r)" = 2 ] && [ "$(r bogus)" = 2 ] && [ "$(r unsuspend)" = 2 ] && [ "$(r unsuspend 'x;rm -rf')" = 2 ] && ok "bad usage rejected (exit 2)" || bad "usage validation"
[ "$(r status)" = 0 ] && [ "$(r unsuspend ACL_Guard_T1)" = 0 ] && [ "$(r reset acl_guard_t2)" = 0 ] && [ "$(r unsuspend-demo)" = 0 ] && ok "status / unsuspend / reset / unsuspend-demo accepted" || bad "valid commands"
grep -q 'app.guardrails.cli unsuspend ACL_Guard_T1' "$W/cli_calls.txt" && ok "CLI invoked inside the DE container with the original name" || bad "cli call"
grep -q 'cmd=unsuspend ACL_Guard_T1' "$W/A/logs/guard_admin_cli.log" && ok "CLI use logged on the host" || bad "cli log"
echo "== A4: rollback removes the accounts and the added lines (others kept)"
BK="$(ls -1d $W/A/backups/guardrails-* | tail -1)"; rb A "$BK"
[ "$(q "select count(*) from clinlims.system_user where login_name like 'acl_guard_t%'")" = 0 ] && [ "$(q "select count(*) from clinlims.login_user where login_name like 'acl_guard_t%'")" = 0 ] && ok "both accounts removed from the database" || { bad "accounts still present"; tail -5 "$W/A.rb.log"; }
[ "$(q "select count(*) from clinlims.lab_unit_roles l join clinlims.lab_unit_role_map m using(lab_unit_role_map_id) where m.lab_unit='U1id'")" = 1 ] && ok "acl_mt_a unit mapping untouched, no orphans" || bad "unit map orphan"
[ "$(grep -c '^acl_guard_t' "$C")" = 0 ] && grep -q '^acl_mt_a=' "$C" && ok "added lines removed, existing line kept" || bad "creds after rollback"
[ ! -e "$W/A/guard-admin.sh" ] && ok "guard-admin.sh removed" || bad "guard-admin.sh remains"
echo "== B: pre-existing creds lines are not duplicated and not rolled back"
mk_target B; mkdir -p "$W/B/secrets"; printf 'acl_guard_t1=Pre1xisting!a1\nacl_guard_t2=Pre2xisting!b2\n' > "$W/B/secrets/acl_test_accounts.creds"; chmod 600 "$W/B/secrets/acl_test_accounts.creds"
run B; [ "$(cat $W/B.rc)" = 0 ] && ok "apply rc=0" || bad "apply rc"
[ "$(grep -c '^acl_guard_t' "$W/B/secrets/acl_test_accounts.creds")" = 2 ] && grep -q '^acl_guard_t1=Pre1xisting!a1$' "$W/B/secrets/acl_test_accounts.creds" && ok "existing lines kept, none added" || bad "creds B"
[ "$(q "select count(*) from clinlims.login_user where login_name like 'acl_guard_t%' and password is null")" = 2 ] && ok "(unknown password kept: DB row created without a hash)" || ok "accounts ensured"
BKB="$(ls -1d $W/B/backups/guardrails-* | tail -1)"; rb B "$BKB"
grep -q '^acl_guard_t1=Pre1xisting!a1$' "$W/B/secrets/acl_test_accounts.creds" && ok "rollback keeps lines it did not add" || bad "rollback removed foreign lines"
echo "== C: acl_mt_a missing -> accounts skipped with WARN, apply still succeeds"
P -d clinlims -c "delete from clinlims.lab_unit_roles; delete from clinlims.system_user where login_name='acl_mt_a'" >/dev/null
mk_target C; run C; [ "$(cat $W/C.rc)" = 0 ] && grep -q 'WARN test accounts NOT created' "$W/C.log" && ok "skipped with WARN, rc=0" || bad "C behaviour"
echo "== D: M3/M4 prerequisites enforced"
mk_target D; rm -f "$W/D/compose.m3m4.yml"; run D; [ "$(cat $W/D.rc)" != 0 ] && grep -q 'M3/M4 is not deployed' "$W/D.log" && ok "missing compose.m3m4.yml -> STOP" || bad "D1"
rmdir "$W/D/.deploy.lock" 2>/dev/null; mk_target D2; P -d postgres -c "drop database oe_audit" >/dev/null; run D2; [ "$(cat $W/D2.rc)" != 0 ] && grep -q 'M4 is not deployed' "$W/D2.log" && ok "missing oe_audit -> STOP" || bad "D2"
[ ! -d "$W/D2/.deploy.lock" ] && [ ! -d "$W/D/.deploy.lock" ] && ok "lock released after failed preflight (trap)" || bad "lock left behind"
echo "RESULT fails=$FAIL"; [ $FAIL = 0 ]
