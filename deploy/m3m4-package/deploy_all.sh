#!/usr/bin/env bash
# deploy_all.sh — M3 (Digital Employee runs as the logged-in user) + M4 (oe_audit audit database).  ONE command, idempotent, auto-rollback.
#
#   cd ~ && tar xzf deploy-m3m4.tgz && bash deploy-m3m4/deploy_all.sh          (Mac mini, ~/astai-trial)
#   PROFILE=box bash deploy_all.sh                                              (box simulation; see README_zh.md)
#
# Steps: (1) preflight  (2) timestamped backup  (3) apply  (4) health checks  (5) result JSON  (6) auto-rollback on failure.
# Never prints a secret: new keys come from `openssl rand`, live only in .env (chmod 600) and are never echoed.
# Bash 3.2 / BSD userland compatible (macOS).  Python used on the host: python3 standard library only.
set -uo pipefail

PKG="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PAY="$PKG/payload"
TS="$(date +%Y%m%d-%H%M%S)"
PROFILE="${PROFILE:-mac}"
DRY_RUN="${DRY_RUN:-0}"                       # 1 = preflight + backup only, then stop
SKIP_VERIFY="${SKIP_VERIFY:-0}"               # 1 = skip the A/B verification script (health checks still run)
FORCE_FAIL_AT="${FORCE_FAIL_AT:-}"            # test hook: name of a step that must fail (proves the auto-rollback)

say(){ echo "[m3m4 $(date +%H:%M:%S)] $*"; }
die(){ say "ERROR: $*"; }

# ---------------------------------------------------------------- environment / profile
if [ "$PROFILE" = "mac" ]; then
  export PATH="/Applications/OrbStack.app/Contents/MacOS/xbin:$PATH"
  export DOCKER_HOST="${DOCKER_HOST:-unix://$HOME/.orbstack/run/docker.sock}"
  ASTAI_DIR="${ASTAI_DIR:-$HOME/astai-trial}"
  DOCKER="${DOCKER:-docker}"
  BASE_FILE="${BASE_FILE:-compose.mac.yml}"
  COMPOSE_CMD="${COMPOSE_CMD:-docker-compose}"
  PROJECT_ARGS="${PROJECT_ARGS:-}"
  SECRETS_FILE="${SECRETS_FILE:-$ASTAI_DIR/.env}"
  ENV_ARGS="${ENV_ARGS:---env-file $SECRETS_FILE}"
  EXTRA_FILES_PRE="${EXTRA_FILES_PRE:--f compose.acl.yml}"
  EXTRA_FILES_POST="${EXTRA_FILES_POST:--f compose.acl.yml -f compose.m3m4.yml}"
  DB_CT="${DB_CT:-oe-full-db.openelis.org-1}"
  PSQL_ADMIN="${PSQL_ADMIN:-$DOCKER exec -i $DB_CT psql -X -q -v ON_ERROR_STOP=1 -U admin}"
  PGDUMP_CMD="${PGDUMP_CMD:-$DOCKER exec $DB_CT pg_dump -U admin -Fc}"
  PGRESTORE_CMD="${PGRESTORE_CMD:-$DOCKER exec -i $DB_CT pg_restore -U admin --clean --if-exists}"
  PUBLIC_URL="${PUBLIC_URL:-https://trial.astai.me}"
  LOCAL_BASE="${LOCAL_BASE:-https://127.0.0.1:18443}"
  PATCH_START_SH="${PATCH_START_SH:-1}"
  CRED_DEMO="${CRED_DEMO:-$ASTAI_DIR/.creds_demo}"
  TEST_CREDS="${TEST_CREDS:-$ASTAI_DIR/secrets/acl_test_accounts.creds}"   # synthetic per-person test accounts (600, created by the M1/M2 deploy)
  EXPECT_BASIC_CODE=403
elif [ "$PROFILE" = "box" ]; then
  : "${ASTAI_DIR:=/workspace/trial-site-full}"
  DOCKER="${DOCKER:-sudo docker}"
  BASE_FILE="${BASE_FILE:-compose.full.yml}"
  ISO="${ISO:-/workspace/trial-site-macmini/isolation}"
  SECRETS_FILE="${SECRETS_FILE:-$ISO/m3m4/box_m3m4.env}"
  COMPOSE_CMD="${COMPOSE_CMD:-sudo env LLM_PROVIDER=mock LLM_MODEL=mock-v1 LLM_HTTPS_PROXY= docker compose}"   # box DE api stays on the mock LLM
  PROJECT_ARGS="${PROJECT_ARGS:--p oe-full}"
  ENV_ARGS="${ENV_ARGS:---env-file $ASTAI_DIR/.env --env-file $ISO/m1m2/box_acl.env --env-file $SECRETS_FILE}"
  EXTRA_FILES_PRE="${EXTRA_FILES_PRE:--f compose.acl.yml}"
  EXTRA_FILES_POST="${EXTRA_FILES_POST:--f compose.acl.yml -f compose.m3m4.yml -f compose.m3m4.box.yml}"
  DB_CT="${DB_CT:-oe-full-db.openelis.org-1}"
  PSQL_ADMIN="${PSQL_ADMIN:-psql -X -q -v ON_ERROR_STOP=1}"          # PG* variables from /workspace/acl-env/acl_env.sh
  PGDUMP_CMD="${PGDUMP_CMD:-pg_dump -Fc}"
  PGRESTORE_CMD="${PGRESTORE_CMD:-pg_restore --clean --if-exists}"
  PUBLIC_URL="${PUBLIC_URL:-}"                                         # box has no public URL of its own
  LOCAL_BASE="${LOCAL_BASE:-https://127.0.0.1:18443}"
  PATCH_START_SH=0
  ACL_DEMO_LOGINS_DEFAULT="${ACL_DEMO_LOGINS_DEFAULT:-astai2026,acl_demo}"      # box: the synthetic DEMO copy acl_demo is a "demo" login too
  CRED_DEMO="${CRED_DEMO:-}"
  TEST_CREDS="${TEST_CREDS:-$ISO/m1m2/test_accounts.creds}"
  EXPECT_BASIC_CODE=403
else
  die "unknown PROFILE=$PROFILE"; exit 2
fi
export ASTAI_DIR
NGX_CT="${NGX_CT:-oe-full-proxy-1}"; GW_CT="${GW_CT:-oe-full-access-gateway-1}"; API_CT="${API_CT:-oe-full-digital-employee-api-1}"
BR_CT="${BR_CT:-oe-full-de-bridge-1}"; FP_CT="${FP_CT:-oe-full-front-proxy-1}"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/m3m4.XXXXXX")"; chmod 700 "$WORK"
STEPS="$WORK/steps.tsv"; : > "$STEPS"
RESULT_JSON="${RESULT_JSON:-$ASTAI_DIR/logs/deploy_m3m4_result_$TS.json}"
RESULT_LATEST="$ASTAI_DIR/logs/deploy_m3m4_result.json"
BK="$ASTAI_DIR/backups/pre-m3m4-$TS"
ROLLBACK_SH="${ROLLBACK_SH:-$ASTAI_DIR/rollback-m3m4.sh}"
STATUS="running"; ROLLED_BACK="no"; FAILED_STEP=""

dc(){ ( cd "$ASTAI_DIR" && $COMPOSE_CMD $PROJECT_ARGS $ENV_ARGS -f "$BASE_FILE" $EXTRA_FILES_POST "$@" ); }
dc_pre(){ ( cd "$ASTAI_DIR" && $COMPOSE_CMD $PROJECT_ARGS $ENV_ARGS -f "$BASE_FILE" $EXTRA_FILES_PRE "$@" ); }
psql_a(){ $PSQL_ADMIN "$@"; }
envget(){ sed -n "s/^$2=//p" "$1" 2>/dev/null | tail -1; }
rec(){ printf '%s\t%s\t%s\n' "$1" "$2" "$3" >> "$STEPS"; }       # name, ok|fail|skip|info, detail (no secrets)
pass(){ say "  PASS $1 — $2"; rec "$1" ok "$2"; }
failstep(){ say "  FAIL $1 — $2"; rec "$1" fail "$2"; [ -z "$FAILED_STEP" ] && FAILED_STEP="$1"; return 1; }
hook(){ [ "$FORCE_FAIL_AT" = "$1" ] && { failstep "$1" "forced failure (FORCE_FAIL_AT test hook)"; return 1; }; return 0; }

write_result(){
  mkdir -p "$ASTAI_DIR/logs"
  python3 - "$STEPS" "$RESULT_JSON" "$STATUS" "$ROLLED_BACK" "$FAILED_STEP" "$TS" "$PROFILE" "$BK" "$PKG" <<'PY'
import json, sys, datetime
steps_f, out, status, rb, failed, ts, profile, bk, pkg = sys.argv[1:10]
steps = []
for ln in open(steps_f, encoding="utf-8", errors="replace"):
    p = ln.rstrip("\n").split("\t", 2)
    if len(p) == 3:
        steps.append({"step": p[0], "status": p[1], "detail": p[2]})
ver = ""
try: ver = open(pkg + "/VERSION").read().strip()
except Exception: pass
doc = {"package_version": ver, "timestamp": ts, "finished_at": datetime.datetime.utcnow().isoformat() + "Z", "profile": profile, "status": status,
       "rolled_back": rb == "yes", "failed_step": failed or None, "backup_dir": bk,
       "counts": {"ok": sum(1 for s in steps if s["status"] == "ok"), "fail": sum(1 for s in steps if s["status"] == "fail"), "skip": sum(1 for s in steps if s["status"] == "skip")},
       "steps": steps, "note": "no secrets are written to this file"}
open(out, "w", encoding="utf-8").write(json.dumps(doc, ensure_ascii=False, indent=2))
PY
  cp "$RESULT_JSON" "$RESULT_LATEST" 2>/dev/null; chmod 600 "$RESULT_JSON" "$RESULT_LATEST" 2>/dev/null
}
finish(){
  write_result
  say "result: $RESULT_JSON"; cat "$RESULT_JSON"
  rm -rf "$WORK"
}

# ---------------------------------------------------------------- deploy lock (shared with other Mac mini deploys, e.g. branding)
LOCK_DIR="${LOCK_DIR:-$ASTAI_DIR/.deploy.lock}"; LOCK_WAIT_SECONDS="${LOCK_WAIT_SECONDS:-600}"; HAVE_LOCK=0
acquire_lock(){
  local waited=0
  until mkdir "$LOCK_DIR" 2>/dev/null; do
    [ $waited -ge "$LOCK_WAIT_SECONDS" ] && return 1
    [ $((waited % 60)) = 0 ] && say "deploy lock $LOCK_DIR is held by another deploy; waiting (${waited}s/${LOCK_WAIT_SECONDS}s)"
    sleep 5; waited=$((waited + 5))
  done
  HAVE_LOCK=1; echo "m3m4 pid=$$ ts=$TS" > "$LOCK_DIR/owner" 2>/dev/null; trap 'release_lock' EXIT; return 0
}
release_lock(){ [ "$HAVE_LOCK" = 1 ] && { rm -f "$LOCK_DIR/owner"; rmdir "$LOCK_DIR" 2>/dev/null; HAVE_LOCK=0; }; return 0; }

# ---------------------------------------------------------------- 1. preflight
preflight(){
  say "1/6 preflight (profile=$PROFILE dir=$ASTAI_DIR)"
  [ -d "$ASTAI_DIR" ] || { failstep preflight "directory $ASTAI_DIR not found"; return 1; }
  for f in "$BASE_FILE" nginx-full.conf; do [ -f "$ASTAI_DIR/$f" ] || { failstep preflight "$f missing in $ASTAI_DIR"; return 1; }; done
  [ -f "$SECRETS_FILE" ] || { failstep preflight "secrets file $SECRETS_FILE missing"; return 1; }
  command -v python3 >/dev/null && command -v openssl >/dev/null && command -v curl >/dev/null || { failstep preflight "python3/openssl/curl required"; return 1; }
  $DOCKER info >/dev/null 2>&1 || { failstep preflight "docker not reachable"; return 1; }
  for c in "$DB_CT" "$NGX_CT" "$GW_CT" "$API_CT" "$BR_CT"; do
    [ "$($DOCKER inspect -f '{{.State.Running}}' "$c" 2>/dev/null)" = "true" ] || { failstep preflight "container $c is not running"; return 1; }
  done
  [ -d "$PAY" ] || { failstep preflight "payload dir missing next to deploy_all.sh"; return 1; }
  if [ -f "$PKG/MANIFEST.sha256" ]; then
    ( cd "$PKG" && python3 - <<'PY' ) || { failstep preflight "payload does not match MANIFEST.sha256"; return 1; }
import hashlib, sys
bad = 0
for ln in open("MANIFEST.sha256"):
    h, _, p = ln.strip().partition("  ")
    if not p: continue
    try:
        if hashlib.sha256(open(p, "rb").read()).hexdigest() != h: print("MISMATCH", p); bad += 1
    except Exception as e: print("MISSING", p); bad += 1
sys.exit(1 if bad else 0)
PY
  fi
  pass preflight "docker, containers, payload ok"
}

# ---------------------------------------------------------------- 2. backup + rollback script
backup(){
  say "2/6 backup -> $BK"
  ( umask 077; mkdir -p "$BK" ) && chmod 700 "$BK" || { failstep backup "cannot create $BK"; return 1; }
  ( umask 077
    cd "$ASTAI_DIR"
    for f in compose*.yml nginx-full.conf .env start.sh de_bridge.py; do [ -f "$f" ] && cp -p "$f" "$BK/$f"; done
    [ "$SECRETS_FILE" != "$ASTAI_DIR/.env" ] && [ -f "$SECRETS_FILE" ] && cp -p "$SECRETS_FILE" "$BK/secrets_file.env"
    [ -d de-service ] && tar czf "$BK/de-service.tgz" --exclude='__pycache__' de-service
    [ -d acl ] && tar czf "$BK/acl.tgz" --exclude='__pycache__' acl
    [ -f logs/acl/acl_audit_v1.jsonl ] && cp -p logs/acl/acl_audit_v1.jsonl "$BK/acl_audit_v1.jsonl"
    true ) || { failstep backup "file backup failed"; return 1; }
  ( umask 077; $PGDUMP_CMD clinlims > "$BK/clinlims.dump" ) 2>"$WORK/dump.err"; local rc=$?
  [ $rc = 0 ] && [ -s "$BK/clinlims.dump" ] || { failstep backup "pg_dump clinlims failed: $(head -c 200 "$WORK/dump.err")"; return 1; }
  local had_audit; had_audit="$(psql_a -d postgres -At -c "select 1 from pg_database where datname='oe_audit'" 2>/dev/null)"
  if [ "$had_audit" = "1" ]; then ( umask 077; $PGDUMP_CMD oe_audit > "$BK/oe_audit.dump" ) 2>/dev/null; fi
  chmod -R go-rwx "$BK"; find "$BK" -type d -exec chmod 700 {} \; ; find "$BK" -type f -exec chmod 600 {} \;
  # remember image ids so the rollback can retag them
  local gw_img api_img
  gw_img="$($DOCKER inspect -f '{{.Config.Image}}' "$GW_CT" 2>/dev/null)"; api_img="$($DOCKER inspect -f '{{.Config.Image}}' "$API_CT" 2>/dev/null)"
  for img in "$gw_img" "$api_img"; do
    [ -n "$img" ] && $DOCKER tag "$img" "${img%%:*}:pre-m3m4-$TS" 2>/dev/null
  done
  local ngx_id; ngx_id="$($DOCKER inspect -f '{{.Id}}' "$NGX_CT" 2>/dev/null)"
  python3 - "$BK/state.json" "$TS" "$gw_img" "$api_img" "$had_audit" "$ngx_id" "$([ -f "$ASTAI_DIR/compose.m3m4.yml" ] && echo yes || echo no)" <<'PY'
import json, sys
p, ts, gw, api, had, ngx, had_ov = sys.argv[1:8]
json.dump({"ts": ts, "gateway_image": gw, "api_image": api, "oe_audit_existed": had == "1", "proxy_container_id": ngx, "m3m4_override_existed": had_ov == "yes"}, open(p, "w"))
PY
  chmod 600 "$BK/state.json"
  make_rollback_script || return 1
  pass backup "files, clinlims.dump$( [ "$had_audit" = 1 ] && echo ', oe_audit.dump' ), images tagged pre-m3m4-$TS (perm 700/600)"
}

make_rollback_script(){
  [ -f "$PKG/rollback_m3m4.sh.tpl" ] || { failstep backup "rollback template missing"; return 1; }
  python3 - "$PKG/rollback_m3m4.sh.tpl" "$ROLLBACK_SH" "$BK" "$ASTAI_DIR" "$PROFILE" "$COMPOSE_CMD" "$PROJECT_ARGS" "$ENV_ARGS" "$BASE_FILE" "$EXTRA_FILES_PRE" "$EXTRA_FILES_POST" \
    "$DOCKER" "$PSQL_ADMIN" "$NGX_CT" "$GW_CT" "$API_CT" "$BR_CT" "$FP_CT" "$DB_CT" "$LOCAL_BASE" "$PATCH_START_SH" "$PGRESTORE_CMD" <<'PY'
import sys, shlex
tpl, out = sys.argv[1], sys.argv[2]
keys = ["BK", "ASTAI_DIR", "PROFILE", "COMPOSE_CMD", "PROJECT_ARGS", "ENV_ARGS", "BASE_FILE", "EXTRA_FILES_PRE", "EXTRA_FILES_POST", "DOCKER", "PSQL_ADMIN",
        "NGX_CT", "GW_CT", "API_CT", "BR_CT", "FP_CT", "DB_CT", "LOCAL_BASE", "PATCH_START_SH", "PGRESTORE_CMD"]
vals = sys.argv[3:3 + len(keys)]
hdr = "".join(f"{k}={shlex.quote(v)}\n" for k, v in zip(keys, vals))
s = open(tpl).read().replace("#@@CONFIG@@", hdr)
open(out, "w").write(s)
PY
  chmod 700 "$ROLLBACK_SH"
}

# ---------------------------------------------------------------- 3. apply
ensure_key(){   # ensure_key KEY : append KEY=<openssl rand> to the secrets file if absent (never overwrites, never prints the value)
  if grep -q "^$1=" "$SECRETS_FILE" 2>/dev/null && [ -n "$(envget "$SECRETS_FILE" "$1")" ]; then return 0; fi
  ( umask 077; printf '%s=%s\n' "$1" "$(openssl rand -hex 24)" >> "$SECRETS_FILE" ); chmod 600 "$SECRETS_FILE"; KEYS_ADDED="$KEYS_ADDED $1"
}

apply_keys(){
  KEYS_ADDED=""
  for k in OE_AUDIT_OWNER_PASSWORD OE_AUDIT_GW_PASSWORD OE_AUDIT_DE_PASSWORD OE_AUDIT_READER_PASSWORD ACL_GATEWAY_HMAC_KEY; do ensure_key "$k"; done
  grep -q '^ACL_ALLOW_DEMO=' "$SECRETS_FILE" || { ( umask 077; echo "ACL_ALLOW_DEMO=${ACL_ALLOW_DEMO_DEFAULT:-true}" >> "$SECRETS_FILE" ); KEYS_ADDED="$KEYS_ADDED ACL_ALLOW_DEMO"; }
  grep -q '^ACL_DEMO_LOGINS=' "$SECRETS_FILE" || { ( umask 077; echo "ACL_DEMO_LOGINS=${ACL_DEMO_LOGINS_DEFAULT:-astai2026}" >> "$SECRETS_FILE" ); KEYS_ADDED="$KEYS_ADDED ACL_DEMO_LOGINS"; }
  chmod 600 "$SECRETS_FILE"
  pass keys "new keys added (names only):${KEYS_ADDED:- none (all already present, not overwritten)}"
}

apply_sql(){
  hook sql || return 1
  local o g d r
  o="$(envget "$SECRETS_FILE" OE_AUDIT_OWNER_PASSWORD)"; g="$(envget "$SECRETS_FILE" OE_AUDIT_GW_PASSWORD)"
  d="$(envget "$SECRETS_FILE" OE_AUDIT_DE_PASSWORD)"; r="$(envget "$SECRETS_FILE" OE_AUDIT_READER_PASSWORD)"
  { printf "\\\\set pw_owner '%s'\n\\\\set pw_gw '%s'\n\\\\set pw_de '%s'\n\\\\set pw_reader '%s'\n" "$o" "$g" "$d" "$r"; cat "$PAY/sql/m4_00_roles_db.sql.tpl"; } \
    | psql_a -d postgres >/dev/null 2>"$WORK/sql1.err" || { failstep sql "oe_audit roles/database: $(head -c 300 "$WORK/sql1.err")"; return 1; }
  psql_a -d oe_audit < "$PAY/sql/m4_10_schema.sql" >/dev/null 2>"$WORK/sql2.err" || { failstep sql "oe_audit schema: $(head -c 300 "$WORK/sql2.err")"; return 1; }
  for f in 001_agent_meta_and_roles.sql 002_scoped_views.sql 003_bridge_nonces.sql 006_scoped_micro_and_patient_views.sql; do
    [ "$f" = 001_agent_meta_and_roles.sql ] && continue          # 001 is applied by the DE migrate service as before; only 002/003/006 are new (006 = R5 micro / patient_ref views, needs 002)
    psql_a -d clinlims < "$PAY/de-service/migrations/$f" >/dev/null 2>"$WORK/sql3.err" || { failstep sql "clinlims $f: $(head -c 300 "$WORK/sql3.err")"; return 1; }
  done
  # OWC1-01: the DEMO account is bound to ONE lab unit (ACL_DEMO_UNIT, enforced by the gateway, the DE api and its own OE unit assignment); it is NEVER a whole-hospital login,
  # so de_scope.all_scope_logins is always emptied (admins are always "all" inside the views).
  local allow sqlf="$WORK/demo.sql"
  allow="$(envget "$SECRETS_FILE" ACL_ALLOW_DEMO)"
  echo "DELETE FROM de_scope.all_scope_logins;" > "$sqlf"
  psql_a -d clinlims < "$sqlf" >/dev/null 2>"$WORK/sql4.err" || { failstep sql "demo scope sync: $(head -c 300 "$WORK/sql4.err")"; return 1; }
  pass sql "oe_audit (roles, db, schema), de_scope views + roles, bridge_nonces; all_scope_logins synced (ACL_ALLOW_DEMO=$allow)"
}

apply_files(){
  hook files || return 1
  cd "$ASTAI_DIR" || return 1
  # DE api source (app + migrations): replace atomically-ish; the previous tree is in $BK/de-service.tgz
  if [ -d de-service ]; then
    rm -rf de-service/app.m3m4 de-service/migrations.m3m4
    cp -R "$PAY/de-service/app" de-service/app.m3m4 && cp -R "$PAY/de-service/migrations" de-service/migrations.m3m4 || { failstep files "copy de-service failed"; return 1; }
    rm -rf de-service/app de-service/migrations; mv de-service/app.m3m4 de-service/app; mv de-service/migrations.m3m4 de-service/migrations
    for f in requirements.txt Dockerfile entrypoint.sh; do [ -f "de-service/$f" ] || cp "$PAY/de-service/$f" "de-service/$f"; done
  fi
  # de_bridge.py is a single-file bind mount: write IN PLACE (same inode) so the running mount sees it after the restart
  if [ -f de_bridge.py ] && [ "$PROFILE" = mac ]; then cat "$PAY/de_bridge.py" > de_bridge.py; fi
  mkdir -p acl/sidecar acl/nginx acl/scripts logs/acl
  rm -rf acl/sidecar/policy acl/sidecar/tools
  cp -R "$PAY/acl/sidecar/." acl/sidecar/
  cp "$PAY/acl/nginx/"*.inc acl/nginx/
  cp "$PAY/acl/scripts/"* acl/scripts/ 2>/dev/null
  cp "$PAY/acl/sidecar/audit.py" acl/scripts/audit.py
  cp "$PAY/compose.m3m4.yml" compose.m3m4.yml
  [ "$PROFILE" = box ] && cp "$PAY/compose.m3m4.box.yml" compose.m3m4.box.yml
  chmod 0777 logs/acl
  if [ "$PATCH_START_SH" = 1 ] && [ -f start.sh ] && ! grep -q 'compose.m3m4.yml' start.sh; then
    sed -i.tmp 's|-f compose.acl.yml|-f compose.acl.yml -f compose.m3m4.yml|' start.sh; rm -f start.sh.tmp
    grep -q 'compose.m3m4.yml' start.sh || { failstep files "start.sh C= line could not be patched (edit by hand: add -f compose.m3m4.yml)"; return 1; }
  fi
  pass files "de-service app+migrations, de_bridge.py, acl/ (sidecar, tools, nginx includes), compose.m3m4.yml$( [ "$PATCH_START_SH" = 1 ] && echo ', start.sh' )"
}

apply_build_up(){
  hook build || return 1
  say "  build access-gateway$( [ "$PROFILE" = mac ] && echo ' + digital-employee-api' )"
  dc build access-gateway >"$WORK/build1.log" 2>&1 || { failstep build "access-gateway build: $(tail -3 "$WORK/build1.log" | tr '\n' ' ')"; return 1; }
  if [ "$PROFILE" = mac ]; then dc build digital-employee-migrate digital-employee-api >"$WORK/build2.log" 2>&1 || { failstep build "digital-employee-api build: $(tail -3 "$WORK/build2.log" | tr '\n' ' ')"; return 1; }; fi
  # order: sidecar (emits signed identity + writes oe_audit) -> nginx (copies it to the bridge) -> DE api + bridge (require it)
  hook up || return 1
  dc up -d --no-deps --force-recreate access-gateway >"$WORK/up1.log" 2>&1 || { failstep up "access-gateway: $(tail -3 "$WORK/up1.log" | tr '\n' ' ')"; return 1; }
  local i; for i in $(seq 1 30); do [ "$($DOCKER inspect -f '{{.State.Health.Status}}' "$GW_CT" 2>/dev/null)" = healthy ] && break; sleep 2; done
  [ "$($DOCKER inspect -f '{{.State.Health.Status}}' "$GW_CT" 2>/dev/null)" = healthy ] || { failstep up "access-gateway not healthy"; return 1; }
  # the new includes must be visible inside the proxy container (directory bind mount); if the mount went stale, recreate the proxy
  if ! $DOCKER exec "$NGX_CT" test -f /etc/nginx/acl/de_identity.inc >/dev/null 2>&1; then
    say "  proxy cannot see acl/nginx/de_identity.inc -> recreating proxy"; dc up -d --no-deps --force-recreate proxy >"$WORK/up0.log" 2>&1 || { failstep up "proxy recreate: $(tail -3 "$WORK/up0.log" | tr '\n' ' ')"; return 1; }
    sleep 4
  fi
  python3 "$PAY/acl/scripts/patch_nginx.py" apply "$ASTAI_DIR/nginx-full.conf" >/dev/null || { failstep nginx "patch_nginx.py failed"; return 1; }
  nginx_reload || { failstep nginx "nginx -t / reload failed"; return 1; }
  dc up -d --force-recreate digital-employee-api de-bridge >"$WORK/up2.log" 2>&1 || { failstep up "digital-employee-api/de-bridge: $(tail -3 "$WORK/up2.log" | tr '\n' ' ')"; return 1; }
  for i in $(seq 1 45); do
    [ "$($DOCKER inspect -f '{{.State.Health.Status}}' "$API_CT" 2>/dev/null)" = healthy ] && [ "$($DOCKER inspect -f '{{.State.Health.Status}}' "$BR_CT" 2>/dev/null)" = healthy ] && break; sleep 2
  done
  # the running DE image must really contain the M3 code (on the Mac the build: section lives on digital-employee-migrate, not -api)
  $DOCKER exec "$API_CT" test -f /app/migrations/002_scoped_views.sql >/dev/null 2>&1 || { failstep de_image "digital-employee-api image has no migrations/002_scoped_views.sql (image not rebuilt)"; return 1; }
  # migrate (001 -> 002 -> 003) runs as a dependency; re-apply 002 explicitly so oe_agent_ro ends with no direct clinlims grants whatever order compose used
  psql_a -d clinlims < "$PAY/de-service/migrations/002_scoped_views.sql" >/dev/null 2>"$WORK/sql5.err" || { failstep sql "re-apply 002 after up: $(head -c 300 "$WORK/sql5.err")"; return 1; }
  # if the proxy container was recreated by compose, cloudflared->front-proxy->nginx needs a front-proxy restart (known issue)
  local ngx_now; ngx_now="$($DOCKER inspect -f '{{.Id}}' "$NGX_CT" 2>/dev/null)"
  if [ "$ngx_now" != "$(python3 -c "import json;print(json.load(open('$BK/state.json'))['proxy_container_id'])")" ]; then
    $DOCKER restart "$FP_CT" >/dev/null 2>&1 && say "  proxy container changed -> restarted $FP_CT"
  fi
  pass up "access-gateway, nginx reload, digital-employee-api, de-bridge (recreated)"
}

nginx_reload(){
  $DOCKER exec "$NGX_CT" sh -c "envsubst '\$OE_HTTPS_PORT' < /etc/nginx/nginx.conf.template > /etc/nginx/nginx.conf && nginx -t && nginx -s reload" >"$WORK/ngx.log" 2>&1
}

apply_migrate_jsonl(){
  hook migrate || return 1
  local f="$ASTAI_DIR/logs/acl/acl_audit_v1.jsonl"
  if [ ! -f "$f" ]; then pass migrate "no JSONL file yet (nothing to import)"; return 0; fi
  local out; out="$($DOCKER exec "$GW_CT" python /srv/acl/tools/audit_tool.py migrate-jsonl --dsn-env ACL_AUDIT_DB_URL --jsonl /audit/acl_audit_v1.jsonl 2>&1)" \
    || { failstep migrate "JSONL migration failed: $(echo "$out" | tail -2 | tr '\n' ' ' | head -c 300)"; return 1; }
  pass migrate "$(echo "$out" | tail -1 | head -c 200)"
}

# ---------------------------------------------------------------- 4. health checks
http_code(){ curl -sk -m 20 -A 'Mozilla/5.0 (Macintosh) AppleWebKit/537.36 Chrome/124 Safari/537.36' -o /dev/null -w '%{http_code}' "$@" 2>/dev/null; }

health(){
  say "4/6 health checks"
  local ok=0 c
  for ct in "$GW_CT" "$API_CT" "$BR_CT" "$NGX_CT" "$DB_CT"; do
    local st; st="$($DOCKER inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$ct" 2>/dev/null)"
    case "$st" in healthy|running) pass "container:$ct" "$st";; *) failstep "container:$ct" "state=$st"; ok=1;; esac
  done
  c="$(http_code "$LOCAL_BASE/login")"; [ "$c" = 200 ] && pass login_local "GET /login = 200 (local nginx)" || { failstep login_local "GET /login = $c"; ok=1; }
  if [ -n "$PUBLIC_URL" ]; then
    c="$(http_code "$PUBLIC_URL/login")"; [ "$c" = 200 ] && pass login_public "GET $PUBLIC_URL/login = 200" || { failstep login_public "GET $PUBLIC_URL/login = $c"; ok=1; }
    c="$(http_code -H 'Authorization: Basic eDp4' "$PUBLIC_URL/api/OpenELIS-Global/rest/menu")"; [ "$c" = "$EXPECT_BASIC_CODE" ] && pass basic_public "HTTP Basic probe on public URL = $c" || { failstep basic_public "Basic probe = $c (want $EXPECT_BASIC_CODE)"; ok=1; }
  fi
  c="$(http_code -H 'Authorization: Basic eDp4' "$LOCAL_BASE/api/OpenELIS-Global/rest/menu")"; [ "$c" = "$EXPECT_BASIC_CODE" ] && pass basic_local "HTTP Basic probe (local) = $c" || { failstep basic_local "Basic probe = $c"; ok=1; }
  c="$(http_code "$LOCAL_BASE/api/OpenELIS-Global/fhir/Patient")"; [ "$c" = 403 ] && pass fhir_closed "/fhir = 403" || { failstep fhir_closed "/fhir = $c"; ok=1; }
  # unauthenticated DE call must be refused by the bridge (401), never reach the DE api
  c="$(http_code "$LOCAL_BASE/api/OpenELIS-Global/rest/digital-employee/context")"; [ "$c" = 401 ] && pass de_anon "DE context without login = 401" || { failstep de_anon "DE anonymous = $c"; ok=1; }
  # DE api health (inside its container)
  $DOCKER exec "$API_CT" python -c "import urllib.request,sys;sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health',timeout=5).status==200 else 1)" >/dev/null 2>&1 \
    && pass de_health "DE api /health = 200" || { failstep de_health "DE api /health failed"; ok=1; }
  # M3 env flags actually in the DE container
  local ev; ev="$($DOCKER exec "$API_CT" sh -c 'echo "$DE_ALLOW_FREE_SQL|$DE_SCOPED_ROLE|$BRIDGE_REQUIRE_NONCE"' 2>/dev/null)"
  [ "$ev" = "false|oe_de_scoped|true" ] || [ "$ev" = "False|oe_de_scoped|true" ] && pass de_flags "free SQL off, scoped role on, nonce required" || { failstep de_flags "unexpected DE flags: $ev"; ok=1; }
  # oe_audit: write one event through the gateway role, verify the chain (database function AND the python tool via the reader role)
  $DOCKER exec "$GW_CT" python /srv/acl/tools/audit_tool.py selftest --dsn-env ACL_AUDIT_DB_URL >/dev/null 2>&1 && pass audit_write "event appended as oe_audit_gw" || { failstep audit_write "append as oe_audit_gw failed"; ok=1; }
  local vr; vr="$(psql_a -d oe_audit -At -F '|' -c "select ok, message from audit.verify_chain()" 2>/dev/null | head -1)"
  case "$vr" in t\|OK*|true\|OK*) pass audit_chain "$(echo "$vr" | cut -d'|' -f2 | head -c 120)";; *) failstep audit_chain "verify_chain: $vr"; ok=1;; esac
  if [ -x "$ASTAI_DIR/acl/scripts/audit_admin.sh" ]; then
    local pv; pv="$(DOCKER="$DOCKER" ASTAI_DIR="$ASTAI_DIR" SECRETS_FILE="$SECRETS_FILE" GW_CT="$GW_CT" DB_CT="$DB_CT" "$ASTAI_DIR/acl/scripts/audit_admin.sh" verify 2>&1 | tail -1 | head -c 160)"
    case "$pv" in OK*) pass audit_verify_tool "python verify (reader role): $pv";; *) failstep audit_verify_tool "audit_admin verify: $pv"; ok=1;; esac
  fi
  # privilege checks: nobody except the owner may modify / delete / truncate oe_audit
  local bad=""
  for role in oe_audit_de oe_audit_gw oe_audit_reader clinlims oe_agent_ro oe_agent_app oe_acl_ro; do
    for stmt in "UPDATE audit.events SET action='x'" "DELETE FROM audit.events" "TRUNCATE audit.events" "SELECT count(*) FROM audit.events"; do
      if psql_a -d oe_audit -c "BEGIN; SET ROLE $role; $stmt; ROLLBACK;" >/dev/null 2>&1; then bad="$bad $role:${stmt%% *}"; fi
    done
  done
  if psql_a -d oe_audit -c "BEGIN; SET ROLE oe_audit_owner; DELETE FROM audit.events WHERE seq>0; ROLLBACK;" >/dev/null 2>&1; then bad="$bad owner:DELETE"; fi
  if psql_a -d oe_audit -c "BEGIN; SET ROLE oe_audit_owner; UPDATE audit.events SET action='x'; ROLLBACK;" >/dev/null 2>&1; then bad="$bad owner:UPDATE"; fi
  [ -z "$bad" ] && pass audit_privileges "UPDATE/DELETE/TRUNCATE/SELECT refused for DE, gateway, reader, clinlims, oe_agent_*, oe_acl_ro; owner is blocked by the append-only trigger" \
                || { failstep audit_privileges "UNEXPECTEDLY ALLOWED:$bad"; ok=1; }
  # oe_agent_ro must have lost every direct clinlims table privilege (schema_to_xml / table reads cannot leak)
  local n; n="$(psql_a -d clinlims -At -c "select count(*) from information_schema.role_table_grants where grantee='oe_agent_ro' and table_schema='clinlims'" 2>/dev/null)"
  [ "$n" = "0" ] && pass ro_no_tables "oe_agent_ro has 0 direct clinlims table grants" || { failstep ro_no_tables "oe_agent_ro still has $n clinlims grants"; ok=1; }
  return $ok
}

verify_ab(){
  [ "$SKIP_VERIFY" = 1 ] && { rec verify_ab skip "SKIP_VERIFY=1"; return 0; }
  say "  A/B + replay + forged-header verification (verify_mac.py)"
  local vj="$ASTAI_DIR/logs/verify_m3m4_$TS.json"
  ( cd "$ASTAI_DIR" && python3 "$PAY/verify_mac.py" --base "$LOCAL_BASE" --out "$vj" --docker "$DOCKER" --api-ct "$API_CT" --bridge-ct "$BR_CT" --gw-ct "$GW_CT" \
      --psql "$PSQL_ADMIN" --creds "$TEST_CREDS" --demo-creds "$CRED_DEMO" --secrets-file "$SECRETS_FILE" --llm-calls "${VERIFY_LLM_CALLS:-2}" ) >"$WORK/verify.out" 2>&1
  local rc=$?
  tail -25 "$WORK/verify.out"
  local summary; summary="$(python3 -c "import json;d=json.load(open('$vj'));print('%d PASS / %d FAIL / %d SKIP'%(d['pass'],d['fail'],d['skip']))" 2>/dev/null)"
  if [ $rc = 0 ]; then pass verify_ab "verify_mac.py: $summary (see $vj)"; else failstep verify_ab "verify_mac.py: ${summary:-crashed} (see $vj)"; return 1; fi
}

# ---------------------------------------------------------------- 5b. backup rotation (retention v2 1214; non-fatal)
# Only after a SUCCESSFUL run and only when rotate_db_backups_v1.sh ships next to this script.  Deletes clinlims*.dump older than the retention
# period in $ASTAI_DIR/backups/pre-*/ (never oe_audit dumps, never config backups).  Days: the service's effective value (administrator override)
# through DE_RETENTION_CMD, else DB_BACKUP_RETENTION_DAYS (environment / .env), else 7.  A rotation failure never fails or rolls back the deploy.
rotate_backups(){
  local rs="$PKG/rotate_db_backups_v1.sh"
  [ -f "$rs" ] || { rec rotate_backups skip "rotate_db_backups_v1.sh not in the package"; return 0; }
  local cmd="${DE_RETENTION_CMD:-$DOCKER exec $API_CT python -m app.maintenance.backup_retention --get}"
  DE_RETENTION_CMD="$cmd" ASTAI_DIR="$ASTAI_DIR" bash "$rs" --dir "$ASTAI_DIR/backups" >"$WORK/rotate.out" 2>&1; local rc=$?
  if [ $rc = 0 ]; then
    rec rotate_backups ok "$(grep '^rotate-db-backups: deleted=' "$WORK/rotate.out" | tail -1 | head -c 200)"
  else
    rec rotate_backups info "backup rotation failed (exit $rc); the deployment is not affected: $(tail -2 "$WORK/rotate.out" | tr '\n' ' ' | head -c 200)"
  fi
  say "  backup rotation: $(tail -2 "$WORK/rotate.out" | head -1 | head -c 200)"
  return 0
}

# ---------------------------------------------------------------- 6. rollback
do_rollback(){
  say "6/6 FAILURE at step '$FAILED_STEP' -> automatic rollback"
  if [ -x "$ROLLBACK_SH" ]; then
    "$ROLLBACK_SH" --auto >"$WORK/rollback.out" 2>&1 && { ROLLED_BACK="yes"; rec rollback ok "automatic rollback completed (oe_audit data kept)"; } || { rec rollback fail "rollback script returned an error: $(tail -2 "$WORK/rollback.out" | tr '\n' ' ' | head -c 300)"; }
    tail -15 "$WORK/rollback.out"
  else rec rollback fail "rollback script missing: $ROLLBACK_SH"; fi
}

# ---------------------------------------------------------------- main
main(){
  say "deploy_all.sh  package=$(cat "$PKG/VERSION" 2>/dev/null)  profile=$PROFILE  ts=$TS"
  if acquire_lock; then rec deploy_lock ok "acquired $LOCK_DIR"; else STATUS="failed_lock_timeout"; rec deploy_lock fail "lock $LOCK_DIR still held after ${LOCK_WAIT_SECONDS}s; nothing changed"; finish; return 1; fi
  preflight || { STATUS="failed_before_changes"; finish; return 1; }
  backup || { STATUS="failed_before_changes"; finish; return 1; }
  if [ "$DRY_RUN" = 1 ]; then STATUS="dry_run_ok"; rec dry_run info "backup done, nothing applied"; finish; return 0; fi
  say "3/6 apply"
  if apply_keys && apply_sql && apply_files && apply_build_up && apply_migrate_jsonl; then
    if health && verify_ab; then
      STATUS="success"; say "5/6 all checks passed"; rotate_backups || true; finish; return 0
    fi
  fi
  STATUS="failed_rolled_back"; do_rollback
  finish; return 1
}
main "$@"
exit $?
