#!/usr/bin/env bash
# Guardrails + weekly-rating + gray-zone LLM judge deployment (v1.6.2, FULL package) for the Mac mini trial site.   cd ~ && tar xzf deploy-guardrails-v1.6.2.tgz && /bin/bash deploy-guardrails/apply.sh
# bash 3.2 / BSD userland compatible.  Never prints secrets.  Env: PROFILE=mac|box (default mac)  DRY_RUN=1 (plan + read-only preflight only)
#   ASTAI_DIR (default ~/astai-trial)   GUARD_DEMO_MAX_SUSPEND_SECONDS (default 1800)  GUARD_FAIL_MODE=open|closed  RATING_ENABLED=true|false (default true)
#   JUDGE=off|on  gray-zone LLM judge flag written to .env (default: ON when .env has no GUARD_LLM_JUDGE line; an existing line is kept unless JUDGE is given)
# v1.6.1: (1) the gateway policy is MERGED, not overwritten: every rule line of the deployed policy that the package lacks is appended to the new file (+ WARN); GET /Home all is verified
#   file-level and with a live non-admin login (check_home_lang.py).  (2) the sidecar / bridge HTTP clients keep no cookie jar (a login no longer logs everybody else out).  (3) meta-capability
#   questions never strike.  (4) friendlier "free query unavailable" message.  (5) judge ON by default (judge-switch.sh on|off|status installed).
# v1.6.1 (zh-TW coexistence): the widget step is ADD-ONLY for assets (same name + same content = skipped, same name + different content = WARN, never overwritten) and the index.html file-name substitution skips the two astai-zh-tw marker blocks;
#   the zh-TW locale package (v3) is snapshotted before and verified after the widget step (blocks byte-identical, 1 begin/end each, messages-zh_TW chunk sha256 unchanged, importmap order, importmap keys cover the new bundle's zh chunks).  Block/chunk damage -> automatic rollback; missing importmap key -> WARN + result JSON.
# v1.2.0: login-endpoint suspension block (sidecar), host CLI guard-admin.sh, synthetic test accounts acl_guard_t1/t2, widget path for branding-cleanup deployed or not.
# v1.1.0 adds the weekly rating: migration 005, DE api (app/rating), bridge (generic proxy, unchanged routing), widget (prebuilt assets + index.html rename map).
set -u
PROFILE="${PROFILE:-mac}"; DRY_RUN="${DRY_RUN:-0}"; JUDGE="${JUDGE:-}"
JUDGE_WANT=""
case "$(printf '%s' "$JUDGE" | tr 'A-Z' 'a-z')" in
  "") JUDGE_WANT="" ;;
  on|1|true|yes) JUDGE_WANT=1 ;;
  off|0|false|no) JUDGE_WANT=0 ;;
  *) echo "[guardrails] STOP: JUDGE must be on or off (got '$JUDGE')"; exit 2 ;;
esac
HERE="$(cd "$(dirname "$0")" && pwd)"
# Profile variables mirror deploy-m3m4/deploy_all.sh (d127f79) so that both packages drive the SAME compose stack the same way.
if [ "$PROFILE" = box ]; then
  T="${ASTAI_DIR:-/workspace/trial-site-full}"; D="${DOCKER:-sudo docker}"; PUB="${PUBLIC_URL:-https://127.0.0.1:18443}"; DB="${DB_CT:-oe-full-db.openelis.org-1}"
  ISO="${ISO:-/workspace/trial-site-macmini/isolation}"
  BASE_FILE="${BASE_FILE:-compose.full.yml}"; COMPOSE_CMD="${COMPOSE_CMD:-sudo env LLM_PROVIDER=mock LLM_MODEL=mock-v1 LLM_HTTPS_PROXY= docker compose}"; PROJECT_ARGS="${PROJECT_ARGS:--p oe-full}"
  ENV_ARGS="${ENV_ARGS:---env-file $T/.env --env-file $ISO/m1m2/box_acl.env --env-file $ISO/m3m4/box_m3m4.env}"
  COMPOSE_FILES="${COMPOSE_FILES:--f compose.acl.yml -f compose.m3m4.yml -f compose.m3m4.box.yml -f compose.guardrails.yml -f compose.guardrails.box.yml}"
  BUILD_DE=0          # box: the DE app is a read-only bind mount (compose.guardrails.box.yml), no image build
else
  export PATH=/Applications/OrbStack.app/Contents/MacOS/xbin:$PATH; export DOCKER_HOST="${DOCKER_HOST:-unix://$HOME/.orbstack/run/docker.sock}"
  T="${ASTAI_DIR:-$HOME/astai-trial}"; D="${DOCKER:-docker}"; PUB="${PUBLIC_URL:-https://trial.astai.me}"; DB="${DB_CT:-oe-full-db.openelis.org-1}"
  BASE_FILE="${BASE_FILE:-compose.mac.yml}"; COMPOSE_CMD="${COMPOSE_CMD:-docker-compose}"; PROJECT_ARGS="${PROJECT_ARGS:-}"
  ENV_ARGS="${ENV_ARGS:---env-file $T/.env}"
  COMPOSE_FILES="${COMPOSE_FILES:--f compose.acl.yml -f compose.m3m4.yml -f compose.guardrails.yml}"      # same order as the live M3/M4 deployment, guardrails last
  BUILD_DE=1          # mac: the DE image is BUILT from ./de-service (the build: section lives on digital-employee-migrate, api reuses that image) - see d127f79
fi
NGX_CT="${NGX_CT:-oe-full-proxy-1}"; GW_CT="${GW_CT:-oe-full-access-gateway-1}"; API_CT="${API_CT:-oe-full-digital-employee-api-1}"; BR_CT="${BR_CT:-oe-full-de-bridge-1}"
TS="$(date +%Y%m%d-%H%M%S)"; BK="$T/backups/guardrails-$TS"; LOCK="$T/.deploy.lock"; RES="$T/logs/guardrails_result.json"; LOG="$T/logs/guardrails_apply_$TS.log"
STEPS=""; STATUS=running; HAVE_LOCK=0; CHANGED=0; JUDGE_LIVE=""; JUDGE_WARN=""; HOME_CHECK="not-run"; PRESERVED_N=0; ENV_ADDED=""; HOME_FILE=""; ZH_STATE="not-run"; ZH_WARN=""; ZH_MISSING=""; FE_CONFLICTS=""
say(){ echo "[guardrails] $*"; }
step(){ STEPS="$STEPS$1;"; say "$1"; }
write_result(){   # $1 status $2 message
  [ "$DRY_RUN" = 1 ] && return 0
  mkdir -p "$T/logs"
  printf '{"time":"%s","version":"%s","status":"%s","message":"%s","steps":"%s","backup":"%s","test_accounts":"%s","judge_flag":"%s","judge_live":"%s","judge_warn":"%s","home_allowlist":"%s","home_check":"%s","preserved_rules":%s,"zh_tw":"%s","zh_tw_warn":"%s","zh_tw_missing_importmap_keys":"%s","fe_asset_conflicts":"%s"}\n' "$(date +%Y-%m-%dT%H:%M:%S%z)" "$(cat "$HERE/VERSION" 2>/dev/null)" "$1" "$2" "$STEPS" "$BK" "${ACCT_STATE:-not-run}" "$(env_judge_flag)" "$JUDGE_LIVE" "$JUDGE_WARN" "$HOME_FILE" "$HOME_CHECK" "${PRESERVED_N:-0}" "$ZH_STATE" "$(printf '%s' "$ZH_WARN" | tr -d '"\\')" "$ZH_MISSING" "$FE_CONFLICTS" > "$RES"
}
rollback(){ say "FAILED ($1) -> automatic rollback"; if [ "$CHANGED" = 1 ] && [ -x "$T/rollback-guardrails.sh" ]; then GUARD_LOCK_HELD=1 GUARD_RB_RESTORE_INDEX="${RB_INDEX:-0}" bash "$T/rollback-guardrails.sh" "$BK" || say "rollback script reported errors"; write_result rolled_back "$1"; else write_result failed_nothing_changed "$1"; fi; exit 1; }
release(){ [ "$HAVE_LOCK" = 1 ] && { rm -f "$LOCK/owner"; rmdir "$LOCK" 2>/dev/null; }; return 0; }
trap release EXIT
. "$HERE/zhtw_lib.sh" || { echo "[guardrails] STOP: $HERE/zhtw_lib.sh missing"; exit 1; }

dc(){ ( cd "$T" && $COMPOSE_CMD $PROJECT_ARGS $ENV_ARGS -f "$BASE_FILE" $COMPOSE_FILES "$@" ); }

# ---- gateway policy helpers (POSIX awk only).  A rule line is normalised (comment cut, runs of blanks -> one blank) and keyed with its [section]; section headers are not rules.
env_judge_flag(){ v="$(sed -n 's/^GUARD_LLM_JUDGE=//p' "$T/.env" 2>/dev/null | tail -1 | tr -d '[:space:]')"; case "$v" in 1|true|on) echo 1;; "") echo unset;; *) echo 0;; esac; }
home_state(){   # $1 rest_allowlist.conf -> ok (first GET /Home rule of [nonrest] has scope all) | scope:<tier> | missing | nofile
  [ -f "$1" ] || { echo nofile; return; }
  awk 'function norm(s){ sub(/#.*/,"",s); gsub(/[ \t\r]+/," ",s); sub(/^ /,"",s); sub(/ $/,"",s); return s }
       { n=norm($0); if (n=="") next; if (substr(n,1,1)=="[") { sec=n; next } if (sec!="[nonrest]") next
         split(n,a," "); if (a[2]=="/Home" && !done) { m="," a[1] ","; if (index(m,",GET,")>0 || a[1]=="*") { done=1; print (a[3]=="all" ? "ok" : "scope:" a[3]) } } }
       END { if (!done) print "missing" }' "$1"
}
policy_missing(){   # $1 new file $2 deployed file -> the rule lines (original text, under their [section] header) that the deployed file has and the new one lacks
  awk -v newf="$1" 'function norm(s){ sub(/#.*/,"",s); gsub(/[ \t\r]+/," ",s); sub(/^ /,"",s); sub(/ $/,"",s); return s }
       FILENAME!=cur { cur=FILENAME; sec="" }
       { n=norm($0); if (n=="") next; if (substr(n,1,1)=="[") { sec=n; next }
         if (FILENAME==newf) { seen[sec "\t" n]=1; next }
         if (!((sec "\t" n) in seen)) { seen[sec "\t" n]=1; raw=$0; sub(/\r$/,"",raw); if (sec!=last) { if (sec!="") print sec; last=sec } print raw } }' "$1" "$2"
}
merge_policy(){   # $1 deployed policy dir (backup copy) $2 staged policy dir: deployed-only rules are appended to the staged files, WARN per rule
  PRESERVED_N=0; [ -d "$1" ] || return 0
  for pf in "$1"/*; do
    [ -f "$pf" ] || continue; bn="$(basename "$pf")"; nf="$2/$bn"
    if [ ! -f "$nf" ]; then cp -p "$pf" "$nf"; say "WARN policy file $bn exists on the target but not in the package: kept unchanged"; PRESERVED_N=$((PRESERVED_N+1)); continue; fi
    blk="$(policy_missing "$nf" "$pf")"
    [ -n "$blk" ] || continue
    { printf '\n# preserved from deployed policy by guardrails apply %s\n' "$TS"; printf '%s\n' "$blk"; } >> "$nf"
    printf '%s\n' "$blk" | while IFS= read -r l; do case "$l" in "["*) ;; "") ;; *) echo "[guardrails] WARN preserved deployed policy rule ($bn): $l" ;; esac; done
    PRESERVED_N=$((PRESERVED_N + $(printf '%s\n' "$blk" | grep -vc -e '^\[' -e '^$')))
  done
  return 0
}

# ---- 1. lock (mkdir is atomic; wait <= 10 min)
if [ "$DRY_RUN" = 1 ]; then say "DRY_RUN=1 PROFILE=$PROFILE: no lock taken, no change will be made"
else
  mkdir -p "$T" 2>/dev/null; n=0
  until mkdir "$LOCK" 2>/dev/null; do n=$((n+1)); [ $n -gt 60 ] && { say "deploy lock busy for 10 min - giving up"; exit 1; }; sleep 10; done
  HAVE_LOCK=1; echo "guardrails pid=$$ ts=$TS" > "$LOCK/owner" 2>/dev/null; step "lock"
fi

# ---- 2. preflight (read-only)
step "preflight"
[ -d "$T" ] || { say "target dir $T missing"; exit 1; }
# M3/M4 must already be deployed.  Markers it leaves behind (deploy-m3m4/deploy_all.sh): compose.m3m4.yml, the de_bridge.py it mounts, the oe_audit database, and logs/deploy_m3m4_result.json.
# The result JSON is the primary marker: status=success passes; a failed_* status STOPs (the latest result wins; a later dry_run_ok does not overwrite knowledge of a real deployment, so it only warns).
for f in compose.m3m4.yml de_bridge.py; do [ -f "$T/$f" ] || { say "STOP: $T/$f missing - M3/M4 is not deployed; apply M3/M4 first"; exit 1; }; done
[ -d "$T/acl/sidecar" ] || { say "STOP: $T/acl/sidecar missing - M1/M2 gateway not installed"; exit 1; }
[ "$BUILD_DE" = 1 ] && { [ -d "$T/de-service/app" ] || { say "STOP: $T/de-service/app missing (the DE image is built from it)"; exit 1; }; }
M3R="$T/logs/deploy_m3m4_result.json"; M3S=""
[ -f "$M3R" ] && M3S="$(python3 -c "import json,sys;print(json.load(open(sys.argv[1])).get('status',''))" "$M3R" 2>/dev/null)"
case "$M3S" in
  success) M3NOTE="M3/M4 result JSON status=success" ;;
  failed*) say "STOP: $M3R says status=$M3S - the last M3/M4 deployment failed; fix/redo M3/M4 first"; exit 1 ;;
  "") M3NOTE="no M3/M4 result JSON (relying on compose.m3m4.yml + oe_audit)" ;;
  *) M3NOTE="M3/M4 result JSON status=$M3S (not a final status; relying on compose.m3m4.yml + oe_audit)"; say "WARN $M3NOTE" ;;
esac
$D exec "$DB" psql -X -q -t -A -U admin -d postgres -c "select 1 from pg_database where datname='oe_audit'" 2>/dev/null | grep -q 1 || { say "STOP: database oe_audit missing - M4 is not deployed; apply M4 first"; exit 1; }
# the RUNNING DE api must already carry the M3 code (checked inside the container: works for the baked image on the Mac and for the bind-mounted tree on the box)
if [ "$DRY_RUN" != 1 ]; then $D exec "$API_CT" test -f /app/migrations/002_scoped_views.sql >/dev/null 2>&1 || { say "STOP: running DE api ($API_CT) has no migrations/002_scoped_views.sql - M3 code is not live"; exit 1; }; fi
for f in digital-employee-app/app/guardrails/engine.py de_bridge.py sidecar/guard_client.py nginx/server.inc migrations/004_guardrails.sql migrations/005_weekly_rating.sql migrations/006_scoped_micro_and_patient_views.sql digital-employee-app/app/audit/ref_hmac.py digital-employee-app/app/rating/store.py digital-employee-app/app/api/rating_routes.py digital-employee-app/app/analytics/entity_check.py frontend/rename_map.tsv; do [ -e "$HERE/payload/$f" ] || { say "STOP: package incomplete ($f)"; exit 1; }; done
for f in guard-admin.sh.tpl judge-switch.sh.tpl check_home_lang.py zhtw_lib.sh accounts/ensure_account.sql.tpl accounts/remove_account.sql.tpl payload/digital-employee-app/app/guardrails/cli.py payload/digital-employee-app/app/guardrails/meta_capability.py payload/sidecar/policy/rest_allowlist.conf payload/sidecar/policy/report_allowlist.conf; do [ -e "$HERE/$f" ] || { say "STOP: package incomplete ($f)"; exit 1; }; done
( cd "$HERE" && [ -f MANIFEST.sha256 ] && { shasum -a 256 -c MANIFEST.sha256 >/dev/null 2>&1 || sha256sum -c MANIFEST.sha256 >/dev/null 2>&1; } ) || { say "STOP: MANIFEST.sha256 check failed"; exit 1; }
if command -v python3 >/dev/null 2>&1 && [ -d "$HERE/payload/frontend/files" ]; then
  python3 "$HERE/check_widget_names.py" "$HERE/payload/frontend/files" >/dev/null || { say "STOP: widget payload contains a legacy assistant name or the removed header subtitle (python3 $HERE/check_widget_names.py $HERE/payload/frontend/files)"; exit 1; }
fi
# /Home allowlist: the locale switch of non-admin users needs `GET /Home all` (M3/M4 v4).  Show what is deployed and what the package carries; the apply MERGES the policy so the deployed line cannot get lost.
HOME_FILE="$(home_state "$T/acl/sidecar/policy/rest_allowlist.conf")"
say "/Home allowlist now (deployed $T/acl/sidecar/policy/rest_allowlist.conf): GET /Home -> $HOME_FILE ; package payload: $(home_state "$HERE/payload/sidecar/policy/rest_allowlist.conf")   (ok = scope all)"
[ "$HOME_FILE" = ok ] || say "WARN deployed allowlist has no 'GET /Home all' (state: $HOME_FILE): M3/M4 v4 is expected to be live first; the package line will be installed and verified"
say "preflight OK ($M3NOTE; compose.m3m4.yml + de_bridge.py + oe_audit database; payload integrity)"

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
  n_ok=0; n_new=0; FEX="$(zh_tmp)"; zh_strip "$FE/index.html" > "$FEX"      # names inside the zh-TW marker blocks never count (they are not ours to rename)
  for new in $(cut -f2 "$FEP/rename_map.tsv" | sort -u); do
    if grep -qF "$new" "$FEX"; then n_new=$((n_new+1)); continue; fi
    found=0
    while IFS="$(printf '\t')" read -r old n2; do [ "$n2" = "$new" ] && grep -qF "$old" "$FEX" && found=1; done < "$FEP/rename_map.tsv"
    [ $found = 1 ] && n_ok=$((n_ok+1)) || { rm -f "$FEX"; echo "skip:index.html references neither a known old name nor $new (unknown front-end build)"; return; }
  done
  rm -f "$FEX"; if [ $n_ok = 0 ]; then echo applied; else echo ok; fi
}
add_only_tree(){   # $1 source dir  $2 destination dir: a missing file is copied; same name + same content = skipped; same name + DIFFERENT content = WARN, NOT overwritten.  (POSIX cp/find/cmp; works with BSD cp and bash 3.2)
  AO_ADD=0; AO_SAME=0; AO_DIFF=0; AO_DIFFN=""; [ -d "$1" ] || return 0; mkdir -p "$2" || return 1; aol="$(zh_tmp)"
  ( cd "$1" && find . -type f | sed 's|^\./||' | sort ) > "$aol"
  while IFS= read -r f; do
    [ -n "$f" ] || continue
    if [ ! -e "$2/$f" ]; then mkdir -p "$(dirname "$2/$f")" && cp "$1/$f" "$2/$f" || { rm -f "$aol"; return 1; }; AO_ADD=$((AO_ADD+1))
    elif cmp -s "$1/$f" "$2/$f"; then AO_SAME=$((AO_SAME+1))
    else AO_DIFF=$((AO_DIFF+1)); AO_DIFFN="$AO_DIFFN $f"; say "WARN $2/$f exists with DIFFERENT content: left as is (add-only, not overwritten)"; fi
  done < "$aol"
  rm -f "$aol"; AO_DIFFN="${AO_DIFFN# }"; return 0
}
FE_STATE="$(fe_state)"; say "widget front-end state: $FE_STATE"
[ -f "$FE/index.html" ] && say "$(zh_describe "$FE")"
# branding-cleanup (favicon blank / astai-only logo / 2x launcher) live or not: informational only - the widget bundle already contains those changes and index.html is only edited by file-name substitution, so BOTH live states take the same path
if [ -f "$FE/index.html" ]; then if grep -q 'astai-branding-cleanup:begin' "$FE/index.html"; then say "branding-cleanup on target: deployed (its index.html injection and images are left untouched)"; else say "branding-cleanup on target: NOT deployed (bundle brings the astai-*-v1 images add-only; blank favicon still needs the branding package)"; fi; fi

if [ "$DRY_RUN" = 1 ]; then
  say "test accounts: acl_guard_t1/t2 would be ensured in the lab unit of acl_mt_a (looked up at apply time; DRY_RUN touches the database only for the oe_audit existence check)"
  say "PLAN: compose stack: $BASE_FILE $COMPOSE_FILES (DE image: $( [ "$BUILD_DE" = 1 ] && echo "rebuilt from ./de-service via digital-employee-migrate+api" || echo "bind-mounted staged copy, no build" ))"
  say "PLAN: backup (de-service.tgz, images tagged pre-guardrails-<ts>, incl. fe-dist/index.html) -> $BK ; migrate 004 + 005 (weekly rating) ; put DE app+migrations into the build tree ; replace de_bridge.py in place ; sidecar (policy/tools tree replaced) + nginx include update, build access-gateway ; token into .env (chmod 600) ; recreate access-gateway, nginx reload, then digital-employee-api + de-bridge ; widget assets into $FE (state: $FE_STATE; 'skip' = server side only, widget UI unchanged) ; health checks (incl. rating API) ; ensure test accounts acl_guard_t1/t2 + credential lines ($CREDS, chmod 600) ; install $T/rollback-guardrails.sh and $T/guard-admin.sh (host CLI)"
  say "PLAN (v1.6.1): stage MERGES the gateway policy: the deployed rule lines (non-comment, blanks normalised) that the package lacks are appended to the new rest_allowlist.conf / report_allowlist.conf under '# preserved from deployed policy by guardrails apply <ts>' (WARN per rule); a policy file only on the target is kept"
  say "PLAN (v1.6.1): after stage verify the DEPLOYED allowlist has 'GET /Home all' (else automatic rollback); after the health checks run check_home_lang.py: log in as acl_guard_t1 (password from $CREDS, not printed) and GET /Home?lang=zh-TW and ?lang=en on $PUB, not following redirects, must NOT be 403 not_in_allowlist (else rollback); account missing / login failed -> offline check inside $GW_CT (the sidecar rules must match GET /Home to scope all for a non-admin), cannot run -> WARN"
  say "PLAN (v1.6.1): judge flag: .env GUARD_LLM_JUDGE=$( [ "$JUDGE_WANT" = 0 ] && echo 0 || echo 1 ) if the .env has no such line (an existing line is kept unless JUDGE=on|off is given; JUDGE=${JUDGE:-<unset>}); verify /internal/guard/status judge enabled (provider azure_openai but not active -> WARN in the result JSON, no rollback); install $T/judge-switch.sh (on|off|status), $T/check_home_lang.py"
  say "PLAN (v1.6.1, zh-TW coexistence): widget assets are ADD-ONLY (same name + same content skipped; same name + different content = WARN, not overwritten); the index.html file-name substitution skips the <!-- astai-zh-tw:begin/end --> and <!-- astai-zh-tw-b:begin/end --> blocks. Before the widget step the zh-TW locale package (v3) is snapshotted (both blocks' original text, begin/end counts, importmap order, sha256 of assets/messages-zh_TW-*.js); after it: blocks byte-identical + exactly 1 begin/end each + chunk(s) still there with the same sha256 + importmap before the first module script/modulepreload, else automatic rollback (index.html restored whole); importmap keys vs the new bundle's './zh.json' import targets: a missing key is only a WARN (+ result JSON zh_tw_missing_importmap_keys; re-run apply_zh_tw.sh); no zh-TW package on the site -> 'zh-TW locale package: not present', no failure. Current: $( [ -f "$FE/index.html" ] && zh_describe "$FE" || echo "no fe-dist/index.html" )"
  say "PLAN (v1.6.2): DE program tree now includes app/analytics/entity_check.py (a user-named test/sample/patient/instrument/unit that does not exist in the user scope is answered 查無…/Not found instead of unrelated overall statistics); bind-mount (box) / build (mac) picks it up with the whole app tree"
  say "PLAN (v1.6.1): rollback restores: de_bridge.py, sidecar tree incl. policy (byte-identical, verified with cmp), nginx includes, .env keys added by this run, compose overlays / host tools that existed before, widget index.html substitutions, test accounts created by this run"
  say "DRY_RUN complete: nothing modified"; exit 0
fi
exec > >(tee -a "$LOG") 2>&1
cd "$T" || exit 1

# ---- 3. backup
step "backup"; mkdir -p "$BK" "$T/logs"
cp -p de_bridge.py "$BK/de_bridge.py" 2>/dev/null; cp -R acl/sidecar "$BK/acl-sidecar"; cp -R acl/nginx "$BK/acl-nginx"; [ -f .env ] && { cp -p .env "$BK/.env"; chmod 600 "$BK/.env"; }; [ -f start.sh ] && cp -p start.sh "$BK/start.sh"
[ -f "$FE/index.html" ] && cp -p "$FE/index.html" "$BK/fe-index.html"
cp "$HERE/zhtw_lib.sh" "$BK/zhtw_lib.sh"; [ -f "$FE/index.html" ] && { zh_snapshot "$FE" "$BK/zhtw" || say "WARN zh-TW snapshot failed"; }      # zh-TW locale package (v3) state BEFORE any change (the rollback verifies against it too)
for f in compose.guardrails.yml compose.guardrails.box.yml guard-admin.sh judge-switch.sh check_home_lang.py; do [ -f "$f" ] && cp -p "$f" "$BK/pre.$f"; done      # present before this run (idempotent re-apply): the rollback puts them back instead of deleting
[ -d guardrails ] && tar czf "$BK/pre.guardrails-dir.tgz" guardrails
: > "$BK/env-added.txt"; HOME_PRE="$(home_state "$BK/acl-sidecar/policy/rest_allowlist.conf")"; say "deployed /Home allowlist before this run: GET /Home -> $HOME_PRE"
[ -d de-service ] && tar czf "$BK/de-service.tgz" --exclude='__pycache__' de-service        # mac: the tree the DE image is built from (restored in place by the rollback)
# remember + tag the running images so the rollback can put them back without a rebuild (same scheme as deploy-m3m4: tag pre-guardrails-<ts>)
GW_IMG="$($D inspect -f '{{.Config.Image}}' "$GW_CT" 2>/dev/null)"; API_IMG="$($D inspect -f '{{.Config.Image}}' "$API_CT" 2>/dev/null)"
for img in "$GW_IMG" "$API_IMG"; do [ -n "$img" ] && $D tag "$img" "${img%%:*}:pre-guardrails-$TS" 2>/dev/null; done
printf '{"ts":"%s","gateway_image":"%s","api_image":"%s","profile":"%s","build_de":%s}\n' "$TS" "$GW_IMG" "$API_IMG" "$PROFILE" "$BUILD_DE" > "$BK/state.json"
cp "$HERE/accounts/remove_account.sql.tpl" "$BK/remove_account.sql.tpl"     # rollback uses this + the persistent marker $T/.guard_test_accounts
# rollback script is installed BEFORE any change so a half-applied state can always be reverted
sed -e "s|@TARGET@|$T|" -e "s|@PROFILE@|$PROFILE|" "$HERE/rollback-guardrails.sh.tpl" > "$T/rollback-guardrails.sh"; chmod 755 "$T/rollback-guardrails.sh"
CHANGED=1

# ---- 4. DB migration (additive, idempotent)
step "db-migrate"
for m in 004_guardrails.sql 005_weekly_rating.sql 006_scoped_micro_and_patient_views.sql; do   # 006 (R5 micro / patient_ref views) needs 002_scoped_views.sql, which every M3/M4 target already has
  $D exec -i "$DB" psql -X -q -v ON_ERROR_STOP=1 -U admin -d clinlims < "$HERE/payload/migrations/$m" >/dev/null || rollback "db migration $m"
done

# ---- 4b. synthetic test accounts (non-fatal: a WARN, recorded in the result file; rollback removes what this run created)
step "test-accounts"; ensure_accounts

# ---- 5. secrets (token generated with openssl, stored chmod 600, never printed)
step "token"
if ! grep -q '^GUARD_STATUS_TOKEN=' .env 2>/dev/null; then ( umask 077; printf 'GUARD_STATUS_TOKEN=%s\n' "$(openssl rand -hex 24)" >> .env ) && echo GUARD_STATUS_TOKEN >> "$BK/env-added.txt"; fi
# T33-BR5-1-08: audit HMAC key for the single-patient lookup, generated once if absent (never printed; deliberately NOT in env-added.txt: a rollback must not delete the key that signed audit rows)
if ! grep -Eq '^DE_AUDIT_HMAC_KEY=.{32,}' .env 2>/dev/null; then ( umask 077; grep -v '^DE_AUDIT_HMAC_KEY=' .env > .env.hk$$ 2>/dev/null; printf 'DE_AUDIT_HMAC_KEY=%s\n' "$(openssl rand -hex 32)" >> .env.hk$$; cat .env.hk$$ > .env; rm -f .env.hk$$ ); say "DE_AUDIT_HMAC_KEY generated into .env (value not shown)"; fi
chmod 600 .env
JUDGE_DEFAULT=1; [ "$JUDGE_WANT" = 0 ] && JUDGE_DEFAULT=0
for kv in "GUARD_DEMO_MAX_SUSPEND_SECONDS=${GUARD_DEMO_MAX_SUSPEND_SECONDS:-1800}" "GUARD_FAIL_MODE=${GUARD_FAIL_MODE:-open}" "RATING_ENABLED=${RATING_ENABLED:-true}" "GUARD_LLM_JUDGE=$JUDGE_DEFAULT"; do k="${kv%%=*}"; grep -q "^$k=" .env || { printf '%s\n' "$kv" >> .env; echo "$k" >> "$BK/env-added.txt"; }; done
# an explicit JUDGE=on|off also overrides an EXISTING GUARD_LLM_JUDGE line (the old line is kept in the backup dir: the rollback then restores the whole .env copy)
if [ -n "$JUDGE_WANT" ] && [ "$(env_judge_flag)" != "$JUDGE_WANT" ]; then
  sed -n 's/^GUARD_LLM_JUDGE=.*$/&/p' .env > "$BK/env-judge-old.txt"
  ( umask 077; grep -v '^GUARD_LLM_JUDGE=' .env > .env.gr$$; printf 'GUARD_LLM_JUDGE=%s\n' "$JUDGE_WANT" >> .env.gr$$; cat .env.gr$$ > .env; rm -f .env.gr$$ ); chmod 600 .env
fi
say "judge flag in .env: GUARD_LLM_JUDGE=$(env_judge_flag) (default ON; JUDGE=off or judge-switch.sh off turns it off)"

# ---- 6. stage files
step "stage"
cat "$HERE/payload/de_bridge.py" > de_bridge.py                      # in place (the Mac bind-mounted single file keeps its inode; same as deploy-m3m4)
rm -rf acl/sidecar/policy acl/sidecar/tools                           # same replace-the-tree step as deploy-m3m4 (sidecar payload = M3/M4 sidecar + guard_client/login block) ...
cp -R "$HERE/payload/sidecar/." acl/sidecar/
merge_policy "$BK/acl-sidecar/policy" acl/sidecar/policy              # ... but the deployed policy is MERGED back in (v1.6.1): rules of the live policy that the package lacks are never dropped
HOME_FILE="$(home_state acl/sidecar/policy/rest_allowlist.conf)"
[ "$HOME_FILE" = ok ] || rollback "staged allowlist has no 'GET /Home all' (state: $HOME_FILE)"
say "policy merged ($PRESERVED_N deployed rule(s) preserved); staged allowlist: GET /Home -> $HOME_FILE"
cp "$HERE/payload/nginx/server.inc" "$HERE/payload/nginx/auth_request.inc" acl/nginx/      # de_identity.inc (M3/M4) stays untouched
cp "$HERE/compose.guardrails.yml" compose.guardrails.yml
sed -e "s|@TARGET@|$T|" -e "s|@PROFILE@|$PROFILE|" "$HERE/guard-admin.sh.tpl" > "$T/guard-admin.sh"; chmod 755 "$T/guard-admin.sh"       # host emergency CLI
sed -e "s|@TARGET@|$T|" -e "s|@PROFILE@|$PROFILE|" "$HERE/judge-switch.sh.tpl" > "$T/judge-switch.sh"; chmod 755 "$T/judge-switch.sh"       # judge on|off|status
cp "$HERE/check_home_lang.py" "$T/check_home_lang.py"
if [ "$BUILD_DE" = 1 ]; then
  # Mac: DE app + migrations go INTO the build tree (like deploy-m3m4 does) and the image is rebuilt below; no bind-mount overlay
  rm -rf de-service/app.gr de-service/migrations.gr
  cp -R "$HERE/payload/digital-employee-app/app" de-service/app.gr && cp -R "$HERE/payload/migrations" de-service/migrations.gr || rollback "copy de-service tree"
  rm -rf de-service/app de-service/migrations; mv de-service/app.gr de-service/app; mv de-service/migrations.gr de-service/migrations
else
  # box: read-only bind-mount overlay (compose.guardrails.box.yml) of a staged copy, stacked AFTER compose.m3m4.box.yml
  rm -rf guardrails/de-app guardrails/de-migrations guardrails/de_bridge.py; mkdir -p guardrails
  cp -R "$HERE/payload/digital-employee-app/app" guardrails/de-app; cp -R "$HERE/payload/migrations" guardrails/de-migrations; cp "$HERE/payload/de_bridge.py" guardrails/de_bridge.py
  cp "$HERE/compose.guardrails.box.yml" compose.guardrails.box.yml
fi
if [ -f start.sh ] && ! grep -q 'compose.guardrails.yml' start.sh; then sed -i.tmp 's|-f compose.m3m4.yml|-f compose.m3m4.yml -f compose.guardrails.yml|' start.sh; rm -f start.sh.tmp; fi

# ---- 7. build + recreate (order as deploy-m3m4: gateway -> nginx -> DE api + bridge)
step "build-recreate"
dc build access-gateway >"$BK/build1.log" 2>&1 || rollback "build access-gateway"
if [ "$BUILD_DE" = 1 ]; then dc build digital-employee-migrate digital-employee-api >"$BK/build2.log" 2>&1 || rollback "build digital-employee-migrate/api image"; fi
dc up -d --no-deps --force-recreate access-gateway >"$BK/up1.log" 2>&1 || rollback "compose up access-gateway"
$D exec "$NGX_CT" sh -c "envsubst '\$OE_HTTPS_PORT' < /etc/nginx/nginx.conf.template > /etc/nginx/nginx.conf && nginx -t && nginx -s reload" >/dev/null 2>&1 || rollback "nginx reload"
dc up -d --force-recreate digital-employee-api de-bridge >"$BK/up2.log" 2>&1 || rollback "compose up digital-employee-api/de-bridge"
# the running DE image/tree must really contain the guardrails + rating code and migrations (on the Mac the build: section is on digital-employee-migrate)
j=0; while [ $j -lt 30 ]; do [ "$($D inspect -f '{{.State.Running}}' "$API_CT" 2>/dev/null)" = true ] && break; j=$((j+1)); sleep 2; done
for f in app/guardrails/engine.py app/rating/store.py migrations/004_guardrails.sql migrations/005_weekly_rating.sql migrations/002_scoped_views.sql; do
  $D exec "$API_CT" test -f "/app/$f" >/dev/null 2>&1 || rollback "running DE api has no /app/$f (image not rebuilt / mount missing)"
done

# ---- 7b. widget assets (bind-mounted fe-dist; no container restart needed)
step "frontend"
case "$FE_STATE" in
  ok)
    add_only_tree "$FEP/files/assets" "$FE/assets" || rollback "copy widget assets"
    say "widget assets: added $AO_ADD, identical (skipped) $AO_SAME, different content (NOT overwritten) $AO_DIFF"; FE_CONFLICTS="$AO_DIFFN"
    mkdir -p "$FE/images" && for im in "$FEP"/files/images/*; do [ -f "$im" ] && { [ -e "$FE/images/$(basename "$im")" ] || cp "$im" "$FE/images/"; }; done   # add-only: never replaces what the branding package installed
    [ -e "$FE/manifest-astai-v1.json" ] || { [ -f "$FEP/files/manifest-astai-v1.json" ] && cp "$FEP/files/manifest-astai-v1.json" "$FE/"; }
    : > "$BK/fe-applied.tsv"      # old<TAB>new pairs ACTUALLY substituted in this run: the rollback reverses exactly these (so an index.html injection added later, e.g. digital-mt-rename, survives a rollback)
    while IFS="$(printf '\t')" read -r old new; do
      [ -n "$old" ] || continue
      zh_strip "$FE/index.html" | grep -qF "$old" && { printf '%s\t%s\n' "$old" "$new" >> "$BK/fe-applied.tsv"; zh_subst "$old" "$new" "$FE/index.html" > "$FE/index.html.new" && cat "$FE/index.html.new" > "$FE/index.html"; rm -f "$FE/index.html.new"; }
    done < "$FEP/rename_map.tsv"
    miss=0; for a in $(zh_strip "$FE/index.html" | grep -oE 'assets/[A-Za-z0-9_.-]+\.(js|css)' | sort -u); do [ -f "$FE/$a" ] || { say "index.html references missing $a"; miss=1; }; done
    [ $miss = 0 ] || rollback "index.html references missing widget asset"
    if command -v python3 >/dev/null 2>&1; then python3 "$HERE/check_widget_names.py" "$FE" --index >"$BK/fe-name-check.json" || rollback "deployed widget still shows a legacy name / subtitle (see $BK/fe-name-check.json)"; fi
    say "widget assets applied (legacy-name + subtitle check on the deployed bundle: OK)" ;;
  applied) say "widget assets already applied" ;;
  *) say "WARN widget UI NOT updated ($FE_STATE); weekly rating works server side only until the front-end is rebuilt" ;;
esac
# ---- 7c. zh-TW locale package (v3) preserved?  (verified in every FE state, also when the widget step was skipped)
if [ -f "$FE/index.html" ]; then
  if zh_verify "$FE" "$BK/zhtw" "$FEP/files/assets"; then
    case "$ZH_STATE" in
      not-present) say "zh-TW locale package: not present (nothing to preserve)" ;;
      *) say "zh-TW locale preserved: importmap + locale blocks byte-identical (1 begin/end each), messages-zh_TW chunk(s) present with unchanged sha256, importmap before the first module script/modulepreload"
         [ -z "$ZH_WARN" ] || { say "WARN zh-TW: $ZH_WARN"; [ -z "$ZH_MISSING" ] || say "WARN zh-TW users would fall back to zh-CN for: $ZH_MISSING -> run apply_zh_tw.sh of the zh-TW locale package again (idempotent; it rescans the bundles and extends the importmap). No rollback."; } ;;
    esac
  else RB_INDEX=1; rollback "zh-TW locale package damaged by the widget step:$ZH_ERR"; fi
fi

# ---- 8. health checks
step "health"
ok=0; i=0
while [ $i -lt 40 ]; do
  bad=0; for c in "$GW_CT" "$API_CT" "$BR_CT"; do
    s=$($D inspect -f '{{.State.Health.Status}}' "$c" 2>/dev/null); [ "$s" = healthy ] || bad=1; done
  [ $bad = 0 ] && { ok=1; break; }; i=$((i+1)); sleep 3
done
[ $ok = 1 ] || rollback "containers not healthy"
c=$(curl -sk -m 20 -o /dev/null -w '%{http_code}' "$PUB/login"); [ "$c" = 200 ] || rollback "public URL HTTP $c"
# guard endpoint (machine token endpoint inside the DE container; token never printed)
g=$($D exec "$API_CT" python -c "import os,urllib.request as u;r=u.Request('http://127.0.0.1:8000/internal/guard/status?login=health_probe',headers={'X-Guard-Token':os.environ['GUARD_STATUS_TOKEN']});print(u.urlopen(r,timeout=5).status)" 2>/dev/null)
[ "$g" = 200 ] || rollback "guard status endpoint ($g)"
bc=$(curl -sk -m 15 -o /dev/null -w '%{http_code}' "$PUB/api/OpenELIS-Global/rest/digital-employee/admin/guard/alerts")   # unauthenticated: must be refused, not 5xx
case "$bc" in 401|403) : ;; *) rollback "admin guard path answered $bc without auth" ;; esac
# weekly rating: (1) route reaches the bridge and is refused without a session (not 404/5xx)
rc=$(curl -sk -m 15 -o /dev/null -w '%{http_code}' "$PUB/api/OpenELIS-Global/rest/digital-employee/rating/status")
case "$rc" in 401|403) : ;; *) rollback "rating status path answered $rc without auth" ;; esac
# (2) DE api: signed, READ-ONLY admin summary of a far-future week (200 + weeks[]); writes nothing, creates no activity row
rs=$($D exec -i "$API_CT" python - <<'PY' 2>/dev/null
import json, os, urllib.request as u
from app.core.auth import sign_bridge_context
from app.core.config import Settings
h = sign_bridge_context({"user_id": "health-probe", "login_name": "health_probe_admin", "roles": ["Global Administrator"], "lab_units": [], "locale": "en", "nonce": os.urandom(8).hex()}, Settings().bridge_shared_secret)
r = u.urlopen(u.Request("http://127.0.0.1:8000/internal/v1/admin/rating/summary?from_week=2090-W01&to_week=2090-W01", headers=h), timeout=8)
print(r.status if "weeks" in json.loads(r.read()) else "bad-body")
PY
)
[ "$rs" = 200 ] || rollback "rating admin summary check ($rs)"
# ---- 9. gateway allowlist: file level (deployed file) + LIVE non-admin check of GET /Home?lang=
step "home-check"
HOME_FILE="$(home_state "$T/acl/sidecar/policy/rest_allowlist.conf")"
[ "$HOME_FILE" = ok ] || rollback "deployed allowlist lost 'GET /Home all' (state: $HOME_FILE)"
python3 "$HERE/check_home_lang.py" --base "$PUB" --creds "$CREDS" --login acl_guard_t1 --insecure; hc=$?
case "$hc" in
  0) HOME_CHECK="live-pass" ;;
  1) rollback "live check: non-admin GET /Home?lang= is blocked by the gateway (403 not_in_allowlist)" ;;
  *) # no usable test account / login / network: offline check inside the gateway container (the REAL sidecar rule objects, non-admin role)
     oc="$($D exec "$GW_CT" python -c "import sys;sys.path.insert(0,'/srv/acl');import app as a;h=next((r for r in a.NONREST_RULES if r.match('GET','/Home')),None);print('OK' if h is not None and h.tier=='all' and not h.roles else 'BAD')" 2>/dev/null | tail -1 | tr -d '[:space:]')"
     case "$oc" in
       OK) HOME_CHECK="offline-pass"; say "live Home check skipped (rc=$hc); offline check in $GW_CT: non-admin GET /Home matches an 'all' rule: OK" ;;
       BAD) rollback "offline check: the gateway rules do not give non-admin users GET /Home" ;;
       *) HOME_CHECK="unverified"; say "WARN GET /Home?lang= could not be verified live or offline (file level check passed)" ;;
     esac ;;
esac
say "Home?lang= check: $HOME_CHECK"

# ---- 10. judge status (never a rollback reason)
step "judge-status"
JUDGE_LIVE="$($D exec "$API_CT" python -c "import os,json,urllib.request as u;r=u.Request('http://127.0.0.1:8000/internal/guard/status?login=health_probe',headers={'X-Guard-Token':os.environ['GUARD_STATUS_TOKEN']});d=json.loads(u.urlopen(r,timeout=5).read())['judge'];print('enabled=%s active=%s provider=%s' % (str(d['enabled']).lower(), str(d['active']).lower(), os.environ.get('LLM_PROVIDER','')))" 2>/dev/null | tail -1)"
case "$JUDGE_LIVE" in
  *enabled=true*active=true*) say "judge: $JUDGE_LIVE" ;;
  *enabled=true*provider=azure_openai*) JUDGE_WARN="judge enabled but NOT active with provider azure_openai"; say "WARN $JUDGE_WARN ($JUDGE_LIVE)" ;;
  *enabled=true*) say "judge: $JUDGE_LIVE (enabled; inactive is expected unless LLM_PROVIDER=azure_openai)" ;;
  *enabled=false*) if [ "$(env_judge_flag)" = 1 ]; then JUDGE_WARN=".env GUARD_LLM_JUDGE=1 but the running DE api reports the judge disabled"; say "WARN $JUDGE_WARN ($JUDGE_LIVE)"; else say "judge: $JUDGE_LIVE (switched off)"; fi ;;
  *) JUDGE_WARN="judge status unreadable"; say "WARN $JUDGE_WARN" ;;
esac
step "done"; STATUS=ok; write_result ok "applied"
say "OK. result: $RES ; rollback: bash $T/rollback-guardrails.sh ; judge: /bin/bash $T/judge-switch.sh on|off|status"
