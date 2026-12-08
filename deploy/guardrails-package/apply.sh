#!/usr/bin/env bash
# Guardrails + weekly-rating deployment for the Mac mini trial site.   cd ~ && tar xzf deploy-guardrails.tgz && bash deploy-guardrails/apply.sh
# bash 3.2 / BSD userland compatible.  Never prints secrets.  Env: PROFILE=mac|box (default mac)  DRY_RUN=1 (plan + read-only preflight only)
#   ASTAI_DIR (default ~/astai-trial)   GUARD_DEMO_MAX_SUSPEND_SECONDS (default 1800)  GUARD_FAIL_MODE=open|closed  RATING_ENABLED=true|false (default true)
# v1.2.0: login-endpoint suspension block (sidecar), host CLI guard-admin.sh, synthetic test accounts acl_guard_t1/t2, widget path for branding-cleanup deployed or not.
# v1.1.0 adds the weekly rating: migration 005, DE api (app/rating), bridge (generic proxy, unchanged routing), widget (prebuilt assets + index.html rename map).
set -u
PROFILE="${PROFILE:-mac}"; DRY_RUN="${DRY_RUN:-0}"
HERE="$(cd "$(dirname "$0")" && pwd)"
if [ "$PROFILE" = box ]; then
  T="${ASTAI_DIR:-/workspace/trial-site-full}"; D="sudo docker"; PUB="${PUBLIC_URL:-https://127.0.0.1:18443}"; DB=oe-full-db.openelis.org-1
else
  export PATH=/Applications/OrbStack.app/Contents/MacOS/xbin:$PATH; export DOCKER_HOST="${DOCKER_HOST:-unix://$HOME/.orbstack/run/docker.sock}"
  T="${ASTAI_DIR:-$HOME/astai-trial}"; D=docker; PUB="${PUBLIC_URL:-https://trial.astai.me}"; DB=oe-full-db.openelis.org-1
fi
TS="$(date +%Y%m%d-%H%M%S)"; BK="$T/backups/guardrails-$TS"; LOCK="$T/.deploy.lock"; RES="$T/logs/guardrails_result.json"; LOG="$T/logs/guardrails_apply_$TS.log"
STEPS=""; STATUS=running; HAVE_LOCK=0; CHANGED=0
say(){ echo "[guardrails] $*"; }
step(){ STEPS="$STEPS$1;"; say "$1"; }
write_result(){   # $1 status $2 message
  [ "$DRY_RUN" = 1 ] && return 0
  mkdir -p "$T/logs"
  printf '{"time":"%s","version":"%s","status":"%s","message":"%s","steps":"%s","backup":"%s","test_accounts":"%s"}\n' "$(date +%Y-%m-%dT%H:%M:%S%z)" "$(cat "$HERE/VERSION" 2>/dev/null)" "$1" "$2" "$STEPS" "$BK" "${ACCT_STATE:-not-run}" > "$RES"
}
rollback(){ say "FAILED ($1) -> automatic rollback"; if [ "$CHANGED" = 1 ] && [ -x "$T/rollback-guardrails.sh" ]; then GUARD_LOCK_HELD=1 bash "$T/rollback-guardrails.sh" "$BK" || say "rollback script reported errors"; write_result rolled_back "$1"; else write_result failed_nothing_changed "$1"; fi; exit 1; }
release(){ [ "$HAVE_LOCK" = 1 ] && rmdir "$LOCK" 2>/dev/null; }
trap release EXIT

DC="docker-compose --env-file .env -f compose.mac.yml -f compose.acl.yml -f compose.m3m4.yml"
[ "$PROFILE" = box ] && DC="${OE_COMPOSE:-docker compose} --env-file .env -f compose.acl.yml -f compose.m3m4.yml"

# ---- 1. lock (mkdir is atomic; wait <= 10 min)
if [ "$DRY_RUN" = 1 ]; then say "DRY_RUN=1 PROFILE=$PROFILE: no lock taken, no change will be made"
else
  mkdir -p "$T" 2>/dev/null; n=0
  until mkdir "$LOCK" 2>/dev/null; do n=$((n+1)); [ $n -gt 60 ] && { say "deploy lock busy for 10 min - giving up"; exit 1; }; sleep 10; done
  HAVE_LOCK=1; step "lock"
fi

# ---- 2. preflight (read-only)
step "preflight"
[ -d "$T" ] || { say "target dir $T missing"; exit 1; }
# M3/M4 (Digital Employee + oe_audit) must already be deployed: compose.m3m4.yml, the de_bridge.py it mounts, and the oe_audit database.  branding-cleanup is NOT required (it only selects the widget path).
for f in compose.m3m4.yml de_bridge.py; do [ -f "$T/$f" ] || { say "STOP: $T/$f missing - M3/M4 is not deployed; apply M3/M4 first"; exit 1; }; done
[ -d "$T/acl/sidecar" ] || { say "STOP: $T/acl/sidecar missing - M1/M2 gateway not installed"; exit 1; }
$D exec "$DB" psql -X -q -t -A -U admin -d postgres -c "select 1 from pg_database where datname='oe_audit'" 2>/dev/null | grep -q 1 || { say "STOP: database oe_audit missing - M4 is not deployed; apply M4 first"; exit 1; }
for f in digital-employee-app/app/guardrails/engine.py de_bridge.py sidecar/guard_client.py nginx/server.inc migrations/004_guardrails.sql migrations/005_weekly_rating.sql digital-employee-app/app/rating/store.py digital-employee-app/app/api/rating_routes.py frontend/rename_map.tsv; do [ -e "$HERE/payload/$f" ] || { say "STOP: package incomplete ($f)"; exit 1; }; done
for f in guard-admin.sh.tpl accounts/ensure_account.sql.tpl accounts/remove_account.sql.tpl payload/digital-employee-app/app/guardrails/cli.py; do [ -e "$HERE/$f" ] || { say "STOP: package incomplete ($f)"; exit 1; }; done
( cd "$HERE" && [ -f MANIFEST.sha256 ] && { shasum -a 256 -c MANIFEST.sha256 >/dev/null 2>&1 || sha256sum -c MANIFEST.sha256 >/dev/null 2>&1; } ) || { say "STOP: MANIFEST.sha256 check failed"; exit 1; }
say "preflight OK (M3/M4: compose.m3m4.yml + de_bridge.py + oe_audit database; payload integrity)"

# ---- synthetic test accounts acl_guard_t1 / acl_guard_t2 (single lab unit = the unit of acl_mt_a, non-admin, idle 15 min, password expiry +90 days; same rules as gen_accounts.py)
GUARD_ACCTS="acl_guard_t1:Guard:T1 acl_guard_t2:Guard:T2"; CREDS="$T/secrets/acl_test_accounts.creds"; ACCT_STATE="not-run"
psql_c(){ $D exec -i "$DB" psql -X -q -t -A -v ON_ERROR_STOP=1 -U admin -d clinlims "$@"; }
unit_u1(){ psql_c -c "select lrm.lab_unit from clinlims.lab_unit_roles lur join clinlims.system_user su on su.id=lur.system_user_id join clinlims.lab_unit_role_map lrm on lrm.lab_unit_role_map_id=lur.lab_unit_role_map_id where su.login_name='acl_mt_a' limit 1" 2>/dev/null | head -1 | tr -d '[:space:]'; }
gen_pw(){   # openssl rand; OE rule: upper+lower+digit (+ special and digit suffix like gen_accounts.py); never printed
  while :; do
    a=$(openssl rand -base64 48 2>/dev/null | tr -dc 'A-Za-z0-9' | head -c 14); [ ${#a} -eq 14 ] || continue
    case "$a" in *[a-z]*) ;; *) continue;; esac; case "$a" in *[A-Z]*) ;; *) continue;; esac; case "$a" in *[0-9]*) ;; *) continue;; esac
    spset='!$#%'; sp="${spset:$(( 0x$(openssl rand -hex 1) % 4 )):1}"; d=$(( 0x$(openssl rand -hex 1) % 10 ))     # (base64 has no special characters: pick from a fixed set by random index)
    [ -n "$sp" ] || continue
    printf '%s%s%s' "$a" "$sp" "$d"; return 0
  done
}
bcrypt_hash(){  # $1 password (via stdin, never in argv when avoidable) -> $2a$ hash on stdout; non-zero when no bcrypt tool exists
  if python3 -c 'import bcrypt' >/dev/null 2>&1; then printf '%s' "$1" | python3 -c 'import sys,bcrypt;print(bcrypt.hashpw(sys.stdin.buffer.read(),bcrypt.gensalt(10)).decode().replace("$2b$","$2a$"))'; return; fi
  command -v htpasswd >/dev/null 2>&1 || return 1
  h=$(printf '%s\n' "$1" | htpasswd -niBC 10 "" 2>/dev/null | tr -d '\n')
  [ -n "$h" ] || h=$(htpasswd -nbBC 10 "" "$1" 2>/dev/null | tr -d '\n')
  [ -n "$h" ] || return 1
  printf '%s' "$h" | sed -e 's/^://' -e 's/^\$2y\$/$2a$/'
}
render_acct(){  # $1 template $2 login $3 first $4 last $5 unit $6 hash-sql
  t="$(cat "$1")"; t="${t//@LOGIN@/$2}"; t="${t//@FIRST1@/${3%"${3#?}"}}"; t="${t//@LAST1@/${4%"${4#?}"}}"; t="${t//@FIRST@/$3}"; t="${t//@LAST@/$4}"; t="${t//@UNIT@/$5}"; t="${t//@HASH@/$6}"; printf '%s\n' "$t"
}
ensure_accounts(){
  u1="$(unit_u1)"
  [ -n "$u1" ] || { ACCT_STATE="skipped:acl_mt_a not found (U1 unknown)"; say "WARN test accounts NOT created: $ACCT_STATE"; return 0; }
  case "$u1" in *[!A-Za-z0-9_]*) ACCT_STATE="skipped:unexpected unit id"; say "WARN test accounts NOT created: $ACCT_STATE"; return 0;; esac
  mkdir -p "$T/secrets" || { ACCT_STATE="skipped:cannot create $T/secrets"; say "WARN $ACCT_STATE"; return 0; }
  MARK="$T/.guard_test_accounts"; touch "$MARK"; made=0; kept=0      # persistent marker (acct:<login> / cred:<login>) of what a guardrails deployment created: survives idempotent re-runs, used by rollback
  for spec in $GUARD_ACCTS; do
    login="${spec%%:*}"; rest="${spec#*:}"; fn="${rest%%:*}"; ln="${rest#*:}"; hashsql=NULL; newline=""
    if [ -f "$CREDS" ] && grep -q "^$login=" "$CREDS"; then kept=$((kept+1))
    else
      pw="$(gen_pw)"; h="$(bcrypt_hash "$pw")" || { ACCT_STATE="skipped:no bcrypt tool (python3 bcrypt / htpasswd)"; say "WARN test accounts NOT created: $ACCT_STATE"; return 0; }
      case "$h" in '$2a$'*) ;; *) ACCT_STATE="skipped:bcrypt output unexpected"; say "WARN test accounts NOT created: $ACCT_STATE"; return 0;; esac
      hashsql="'$h'"; newline="$login=$pw"
    fi
    existed="$(psql_c -c "select 1 from clinlims.login_user where login_name='$login'" 2>/dev/null | head -1 | tr -d '[:space:]')"
    if [ -n "$newline" ]; then    # credentials file first (as gen_accounts.py does): 600 before any secret is written, append only
      ( umask 077; [ -e "$CREDS" ] || : > "$CREDS"; chmod 600 "$CREDS"; printf '%s\n' "$newline" >> "$CREDS" ) && echo "cred:$login" >> "$MARK"
    fi
    if { echo "BEGIN;"; render_acct "$HERE/accounts/ensure_account.sql.tpl" "$login" "$fn" "$ln" "$u1" "$hashsql"; echo "COMMIT;"; } | psql_c >/dev/null; then
      [ -n "$existed" ] || grep -qx "acct:$login" "$MARK" || echo "acct:$login" >> "$MARK"
      made=$((made+1))
    else
      ACCT_STATE="failed:$login"; say "WARN creating $login failed (database unchanged for it)"
      [ -n "$newline" ] && { grep -v "^$login=" "$CREDS" > "$CREDS.tmp$$"; cat "$CREDS.tmp$$" > "$CREDS"; rm -f "$CREDS.tmp$$"; chmod 600 "$CREDS"; grep -vx "cred:$login" "$MARK" > "$MARK.tmp$$"; cat "$MARK.tmp$$" > "$MARK"; rm -f "$MARK.tmp$$"; }
      return 0
    fi
  done
  [ -e "$CREDS" ] && chmod 600 "$CREDS"
  ACCT_STATE="ok:ensured=$made,creds_lines_existing=$kept,unit=$u1"; say "test accounts acl_guard_t1/t2 ensured (unit $u1; credentials appended to $CREDS if new; not printed)"
}

# ---- widget (fe-dist is a bind-mounted directory: only NEW hashed asset files are added, and index.html is edited by exact file-name substitution; nothing is deleted)
FE="$T/fe-dist"; FEP="$HERE/payload/frontend"
fe_state(){   # prints: applied | ok | skip:<reason>   (read-only).  rename_map.tsv: old<TAB>new, several olds (known earlier builds) may map to one new
  [ -s "$FEP/rename_map.tsv" ] || { echo "skip:package carries no widget front-end"; return; }
  [ -f "$FE/index.html" ] || { echo "skip:$FE/index.html not found"; return; }
  n_ok=0; n_new=0
  for new in $(cut -f2 "$FEP/rename_map.tsv" | sort -u); do
    if grep -qF "$new" "$FE/index.html"; then n_new=$((n_new+1)); continue; fi
    found=0
    while IFS="$(printf '\t')" read -r old n2; do [ "$n2" = "$new" ] && grep -qF "$old" "$FE/index.html" && found=1; done < "$FEP/rename_map.tsv"
    [ $found = 1 ] && n_ok=$((n_ok+1)) || { echo "skip:index.html references neither a known old name nor $new (unknown front-end build)"; return; }
  done
  if [ $n_ok = 0 ]; then echo applied; else echo ok; fi
}
FE_STATE="$(fe_state)"; say "widget front-end state: $FE_STATE"
# branding-cleanup (favicon blank / astai-only logo / 2x launcher) live or not: informational only - the widget bundle already contains those changes and index.html is only edited by file-name substitution, so BOTH live states take the same path
if [ -f "$FE/index.html" ]; then if grep -q 'astai-branding-cleanup:begin' "$FE/index.html"; then say "branding-cleanup on target: deployed (its index.html injection and images are left untouched)"; else say "branding-cleanup on target: NOT deployed (bundle brings the astai-*-v1 images add-only; blank favicon still needs the branding package)"; fi; fi

if [ "$DRY_RUN" = 1 ]; then
  say "test accounts: acl_guard_t1/t2 would be ensured in the lab unit of acl_mt_a (looked up at apply time; DRY_RUN touches the database only for the oe_audit existence check)"
  say "PLAN: backup (incl. fe-dist/index.html) -> $BK ; migrate 004 + 005 (weekly rating) ; stage de-app/migrations under $T/guardrails ; replace de_bridge.py in place ; sidecar+nginx include update, build access-gateway ; token into .env (chmod 600) ; recreate containers ; widget assets into $FE (state: $FE_STATE; 'skip' = server side only, widget UI unchanged) ; health checks (incl. rating API) ; ensure test accounts acl_guard_t1/t2 + credential lines ($CREDS, chmod 600) ; install $T/rollback-guardrails.sh and $T/guard-admin.sh (host CLI)"
  say "DRY_RUN complete: nothing modified"; exit 0
fi
exec > >(tee -a "$LOG") 2>&1
cd "$T" || exit 1

# ---- 3. backup
step "backup"; mkdir -p "$BK" "$T/logs"
cp -p de_bridge.py "$BK/de_bridge.py" 2>/dev/null; cp -R acl/sidecar "$BK/acl-sidecar"; cp -R acl/nginx "$BK/acl-nginx"; [ -f .env ] && { cp -p .env "$BK/.env"; chmod 600 "$BK/.env"; }; [ -f start.sh ] && cp -p start.sh "$BK/start.sh"
[ -f "$FE/index.html" ] && cp -p "$FE/index.html" "$BK/fe-index.html"
cp "$HERE/accounts/remove_account.sql.tpl" "$BK/remove_account.sql.tpl"     # rollback uses this + the persistent marker $T/.guard_test_accounts
# rollback script is installed BEFORE any change so a half-applied state can always be reverted
sed -e "s|@TARGET@|$T|" -e "s|@PROFILE@|$PROFILE|" "$HERE/rollback-guardrails.sh.tpl" > "$T/rollback-guardrails.sh"; chmod 755 "$T/rollback-guardrails.sh"
CHANGED=1

# ---- 4. DB migration (additive, idempotent)
step "db-migrate"
for m in 004_guardrails.sql 005_weekly_rating.sql; do
  $D exec -i "$DB" psql -X -q -v ON_ERROR_STOP=1 -U admin -d clinlims < "$HERE/payload/migrations/$m" >/dev/null || rollback "db migration $m"
done

# ---- 4b. synthetic test accounts (non-fatal: a WARN, recorded in the result file; rollback removes what this run created)
step "test-accounts"; ensure_accounts

# ---- 5. secrets (token generated with openssl, stored chmod 600, never printed)
step "token"
if ! grep -q '^GUARD_STATUS_TOKEN=' .env 2>/dev/null; then ( umask 077; printf 'GUARD_STATUS_TOKEN=%s\n' "$(openssl rand -hex 24)" >> .env ); fi
chmod 600 .env
for kv in "GUARD_DEMO_MAX_SUSPEND_SECONDS=${GUARD_DEMO_MAX_SUSPEND_SECONDS:-1800}" "GUARD_FAIL_MODE=${GUARD_FAIL_MODE:-open}" "RATING_ENABLED=${RATING_ENABLED:-true}"; do k="${kv%%=*}"; grep -q "^$k=" .env || printf '%s\n' "$kv" >> .env; done

# ---- 6. stage files
step "stage"
rm -rf guardrails/de-app guardrails/de-migrations; mkdir -p guardrails
cp -R "$HERE/payload/digital-employee-app/app" guardrails/de-app
cp -R "$HERE/payload/migrations" guardrails/de-migrations
# overlay: keep migrations 001-003 of the installed app (payload carries all)
cat "$HERE/payload/de_bridge.py" > de_bridge.py                      # in place (bind-mounted single file keeps its inode)
cp -R "$HERE/payload/sidecar/." acl/sidecar/
cp "$HERE/payload/nginx/server.inc" "$HERE/payload/nginx/auth_request.inc" acl/nginx/
cp "$HERE/compose.guardrails.yml" compose.guardrails.yml
sed -e "s|@TARGET@|$T|" -e "s|@PROFILE@|$PROFILE|" "$HERE/guard-admin.sh.tpl" > "$T/guard-admin.sh"; chmod 755 "$T/guard-admin.sh"       # host emergency CLI
if [ -f start.sh ] && ! grep -q 'compose.guardrails.yml' start.sh; then sed -i.tmp 's|-f compose.m3m4.yml|-f compose.m3m4.yml -f compose.guardrails.yml|' start.sh; rm -f start.sh.tmp; fi
DC="$DC -f compose.guardrails.yml"

# ---- 7. build + recreate
step "build-recreate"
$DC build access-gateway >/dev/null 2>&1 || rollback "build access-gateway"
$DC up -d --force-recreate access-gateway digital-employee-api de-bridge >/dev/null 2>&1 || rollback "compose up"
$D exec oe-full-proxy-1 sh -c "envsubst '\$OE_HTTPS_PORT' < /etc/nginx/nginx.conf.template > /etc/nginx/nginx.conf && nginx -t && nginx -s reload" >/dev/null 2>&1 || rollback "nginx reload"

# ---- 7b. widget assets (bind-mounted fe-dist; no container restart needed)
step "frontend"
case "$FE_STATE" in
  ok)
    cp -R "$FEP/files/assets/." "$FE/assets/" 2>/dev/null || { mkdir -p "$FE/assets" && cp -R "$FEP/files/assets/." "$FE/assets/"; } || rollback "copy widget assets"
    mkdir -p "$FE/images" && for im in "$FEP"/files/images/*; do [ -f "$im" ] && { [ -e "$FE/images/$(basename "$im")" ] || cp "$im" "$FE/images/"; }; done   # add-only: never replaces what the branding package installed
    [ -e "$FE/manifest-astai-v1.json" ] || { [ -f "$FEP/files/manifest-astai-v1.json" ] && cp "$FEP/files/manifest-astai-v1.json" "$FE/"; }
    while IFS="$(printf '\t')" read -r old new; do
      [ -n "$old" ] || continue
      o_esc=$(printf '%s' "$old" | sed 's/[.[\*^$]/\\&/g')
      grep -qF "$old" "$FE/index.html" && { sed "s|$o_esc|$new|g" "$FE/index.html" > "$FE/index.html.new" && cat "$FE/index.html.new" > "$FE/index.html"; rm -f "$FE/index.html.new"; }
    done < "$FEP/rename_map.tsv"
    miss=0; for a in $(grep -oE 'assets/[A-Za-z0-9_.-]+\.(js|css)' "$FE/index.html" | sort -u); do [ -f "$FE/$a" ] || { say "index.html references missing $a"; miss=1; }; done
    [ $miss = 0 ] || rollback "index.html references missing widget asset"
    say "widget assets applied" ;;
  applied) say "widget assets already applied" ;;
  *) say "WARN widget UI NOT updated ($FE_STATE); weekly rating works server side only until the front-end is rebuilt" ;;
esac

# ---- 8. health checks
step "health"
ok=0; i=0
while [ $i -lt 40 ]; do
  bad=0; for c in oe-full-access-gateway-1 oe-full-digital-employee-api-1 oe-full-de-bridge-1; do
    s=$($D inspect -f '{{.State.Health.Status}}' "$c" 2>/dev/null); [ "$s" = healthy ] || bad=1; done
  [ $bad = 0 ] && { ok=1; break; }; i=$((i+1)); sleep 3
done
[ $ok = 1 ] || rollback "containers not healthy"
c=$(curl -sk -m 20 -o /dev/null -w '%{http_code}' "$PUB/login"); [ "$c" = 200 ] || rollback "public URL HTTP $c"
# guard endpoint (machine token endpoint inside the DE container; token never printed)
g=$($D exec oe-full-digital-employee-api-1 python -c "import os,urllib.request as u;r=u.Request('http://127.0.0.1:8000/internal/guard/status?login=health_probe',headers={'X-Guard-Token':os.environ['GUARD_STATUS_TOKEN']});print(u.urlopen(r,timeout=5).status)" 2>/dev/null)
[ "$g" = 200 ] || rollback "guard status endpoint ($g)"
bc=$(curl -sk -m 15 -o /dev/null -w '%{http_code}' "$PUB/api/OpenELIS-Global/rest/digital-employee/admin/guard/alerts")   # unauthenticated: must be refused, not 5xx
case "$bc" in 401|403) : ;; *) rollback "admin guard path answered $bc without auth" ;; esac
# weekly rating: (1) route reaches the bridge and is refused without a session (not 404/5xx)
rc=$(curl -sk -m 15 -o /dev/null -w '%{http_code}' "$PUB/api/OpenELIS-Global/rest/digital-employee/rating/status")
case "$rc" in 401|403) : ;; *) rollback "rating status path answered $rc without auth" ;; esac
# (2) DE api: signed, READ-ONLY admin summary of a far-future week (200 + weeks[]); writes nothing, creates no activity row
rs=$($D exec -i oe-full-digital-employee-api-1 python - <<'PY' 2>/dev/null
import json, os, urllib.request as u
from app.core.auth import sign_bridge_context
from app.core.config import Settings
h = sign_bridge_context({"user_id": "health-probe", "login_name": "health_probe_admin", "roles": ["Global Administrator"], "lab_units": [], "locale": "en", "nonce": os.urandom(8).hex()}, Settings().bridge_shared_secret)
r = u.urlopen(u.Request("http://127.0.0.1:8000/internal/v1/admin/rating/summary?from_week=2090-W01&to_week=2090-W01", headers=h), timeout=8)
print(r.status if "weeks" in json.loads(r.read()) else "bad-body")
PY
)
[ "$rs" = 200 ] || rollback "rating admin summary check ($rs)"
step "done"; STATUS=ok; write_result ok "applied"
say "OK. result: $RES ; rollback: bash $T/rollback-guardrails.sh"
