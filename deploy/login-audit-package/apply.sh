#!/usr/bin/env bash
# Login audit + single active session ("new login wins") deployment, v1.0.3.   cd ~ && tar xzf deploy-login-audit-v1.0.3.tgz && /bin/bash deploy-login-audit/apply.sh
# bash 3.2 / BSD userland compatible.  Never prints secrets.  Env: PROFILE=mac|box (default mac)  DRY_RUN=1 (plan + read-only preflight only)  MODE=check (or CHECK_ONLY=1: READ-ONLY report whether every hook is in place; exit 0 = in place, 1 = re-run apply.sh, 2 = cannot check)  ASTAI_DIR (default ~/astai-trial; box /workspace/trial-site-full)
#   LOGIN_ACCT=acl_guard_t1 (synthetic non-admin account used for the live login check)  ACL_SINGLE_SESSION=true|false  ACL_LOGIN_AUDIT=true|false  ACL_TRUSTED_PROXIES=<cidr,...>   (only written to .env when the key is missing)
# INCREMENTAL: only added / patched, never whole-file copies of files that other packages own:
#   sidecar    login_audit.py (new file) + marker hooks in app.py / tools/audit_tool.py (patch_app.py, exact anchors, insert-only)   -> policy/*, guard_client.py, audit*.py untouched
#   sidecar Dockerfile (v1.0.2): ONE marker line `COPY login_audit.py ./` (the image COPYs an explicit file list; without it the container dies with ModuleNotFoundError: login_audit)
#   nginx      acl/nginx/server.inc: CF-Connecting-IP on both hops + bilingual 401 session_superseded body + SameSite=Lax on the guard (ValidateLogin) location (marker blocks)
#   fe-dist    index.html: ONE new block <!-- astai-session-notice:begin/end --> before </head>; the two astai-zh-tw blocks, guardrails/rename/branding injections are not touched (zh-TW snapshot before, verified after)
#   DE api     app/api/session_alert_routes.py (new file) + 2 marker lines in app/main.py (skipped when already there); NO guardrails decision file is carried
#   DE tree hot-fix (v1.0.3) de-store-purpose: guardrails/store.py purpose="SECURITY" -> "QA" (oe_audit CHECK rejects SECURITY; the poisoned spool then blocks ALL later DE audit rows); one marker-tagged line, bit-exact removable; skipped (INFO) when upstream already fixed it.
#              Poisoned spool rows (purpose not in the allowed list) are rewritten to QA inside the api container (fix_spool_purpose.py; non-fatal).  Re-run apply after any guardrails apply (it replaces store.py): MODE=check reports it.
#   .env       only missing keys;  compose.loginaudit.yml (new overlay, stacked last);  oe_audit: NO schema change (action LOGIN / SESSION_SUPERSEDED, result ALLOW|DENY, detail.login_result)
# Re-runnable at any time (idempotent).  A guardrails package applied LATER replaces the sidecar tree / nginx includes / DE app tree: run this apply again afterwards (see docs/README_zh.md).
set -u
PROFILE="${PROFILE:-mac}"; DRY_RUN="${DRY_RUN:-0}"; LOGIN_ACCT="${LOGIN_ACCT:-acl_guard_t1}"
HERE="$(cd "$(dirname "$0")" && pwd)"; PY3="${PY3:-python3}"
# Profile variables mirror deploy/guardrails-package/apply.sh (same stack, same compose files, same env files)
if [ "$PROFILE" = box ]; then
  T="${ASTAI_DIR:-/workspace/trial-site-full}"; D="${DOCKER:-sudo docker}"; PUB="${PUBLIC_URL:-https://127.0.0.1:18443}"; DB="${DB_CT:-oe-full-db.openelis.org-1}"
  ISO="${ISO:-/workspace/trial-site-macmini/isolation}"
  BASE_FILE="${BASE_FILE:-compose.full.yml}"; COMPOSE_CMD="${COMPOSE_CMD:-sudo env LLM_PROVIDER=mock LLM_MODEL=mock-v1 LLM_HTTPS_PROXY= docker compose}"; PROJECT_ARGS="${PROJECT_ARGS:--p oe-full}"
  ENV_ARGS="${ENV_ARGS:---env-file $T/.env --env-file $ISO/m1m2/box_acl.env --env-file $ISO/m3m4/box_m3m4.env}"
  PRE_FILES="${PRE_FILES:--f compose.acl.yml -f compose.m3m4.yml -f compose.m3m4.box.yml -f compose.guardrails.yml -f compose.guardrails.box.yml}"
  DE_TREE="$T/guardrails/de-app"; BUILD_DE=0         # box: the DE app is a read-only bind mount of the staged copy written by the guardrails package
else
  export PATH=/Applications/OrbStack.app/Contents/MacOS/xbin:$PATH; export DOCKER_HOST="${DOCKER_HOST:-unix://$HOME/.orbstack/run/docker.sock}"
  T="${ASTAI_DIR:-$HOME/astai-trial}"; D="${DOCKER:-docker}"; PUB="${PUBLIC_URL:-https://trial.astai.me}"; DB="${DB_CT:-oe-full-db.openelis.org-1}"
  BASE_FILE="${BASE_FILE:-compose.mac.yml}"; COMPOSE_CMD="${COMPOSE_CMD:-docker-compose}"; PROJECT_ARGS="${PROJECT_ARGS:-}"
  ENV_ARGS="${ENV_ARGS:---env-file $T/.env}"
  PRE_FILES="${PRE_FILES:--f compose.acl.yml -f compose.m3m4.yml -f compose.guardrails.yml}"
  DE_TREE="$T/de-service/app"; BUILD_DE=1             # mac: the DE image is BUILT from ./de-service (build: section on digital-employee-migrate; api reuses that image)
fi
COMPOSE_FILES="${COMPOSE_FILES:-$PRE_FILES -f compose.loginaudit.yml}"
NGX_CT="${NGX_CT:-oe-full-proxy-1}"; GW_CT="${GW_CT:-oe-full-access-gateway-1}"; API_CT="${API_CT:-oe-full-digital-employee-api-1}"; BR_CT="${BR_CT:-oe-full-de-bridge-1}"
TS="$(date +%Y%m%d-%H%M%S)"; BK="$T/backups/login-audit-$TS"; LOCK="$T/.deploy.lock"; RES="$T/logs/login_audit_result.json"; LOG="$T/logs/login_audit_apply_$TS.log"
STORE_SKIP=0; STORE_STATE="not-run"; SPOOL_FIX="not-run"; STEPS=""; STATUS=running; HAVE_LOCK=0; CHANGED=0; ZH_WARN=""; ZH_MISSING=""; HOME_CHECK="not-run"; LOGIN_CHECK="not-run"; JSONL_VERIFY="not-run"; DB_VERIFY="not-run"; STATE_PERSIST="not-run"; ENV_ADDED=""; FE_NOTICE="not-run"; ZH_STATE="not-run"
say(){ echo "[login-audit] $*"; }
step(){ STEPS="$STEPS$1;"; say "$1"; }
write_result(){   # $1 status $2 message
  [ "$DRY_RUN" = 1 ] && return 0
  mkdir -p "$T/logs"
  printf '{"time":"%s","version":"%s","status":"%s","message":"%s","steps":"%s","backup":"%s","profile":"%s","env_added":"%s","frontend_notice":"%s","zh_tw":"%s","zh_tw_warn":"%s","home_check":"%s","login_check":"%s","jsonl_verify":"%s","db_verify":"%s","state_persist":"%s","store_purpose":"%s","spool_fix":"%s","flags":"single_session=%s login_audit=%s"}\n' \
    "$(date +%Y-%m-%dT%H:%M:%S%z)" "$(cat "$HERE/VERSION" 2>/dev/null)" "$1" "$(printf '%s' "$2" | tr -d '"\\')" "$STEPS" "$BK" "$PROFILE" "$ENV_ADDED" "$FE_NOTICE" "$ZH_STATE" "$(printf '%s' "$ZH_WARN" | tr -d '"\\')" "$HOME_CHECK" "$LOGIN_CHECK" "$JSONL_VERIFY" "$DB_VERIFY" "$STATE_PERSIST" "$STORE_STATE" "$SPOOL_FIX" \
    "$(sed -n 's/^ACL_SINGLE_SESSION=//p' "$T/.env" 2>/dev/null | tail -1)" "$(sed -n 's/^ACL_LOGIN_AUDIT=//p' "$T/.env" 2>/dev/null | tail -1)" > "$RES"
}
rollback(){ say "FAILED ($1) -> automatic rollback"; if [ "$CHANGED" = 1 ] && [ -x "$T/rollback-login-audit.sh" ]; then LA_LOCK_HELD=1 LA_RB_RESTORE_INDEX=1 bash "$T/rollback-login-audit.sh" "$BK" || say "rollback script reported errors"; write_result rolled_back "$1"; else write_result failed_nothing_changed "$1"; fi; exit 1; }
release(){ [ "$HAVE_LOCK" = 1 ] && { rm -f "$LOCK/owner"; rmdir "$LOCK" 2>/dev/null; }; return 0; }
trap release EXIT
. "$HERE/zhtw_lib.sh" || { echo "[login-audit] STOP: $HERE/zhtw_lib.sh missing"; exit 1; }
dc(){ ( cd "$T" && $COMPOSE_CMD $PROJECT_ARGS $ENV_ARGS -f "$BASE_FILE" $COMPOSE_FILES "$@" ); }
pa(){ "$PY3" "$HERE/patch_app.py" "$@"; }
BLOCK="$HERE/payload/frontend/session-notice.block.html"; FE="$T/fe-dist"
# index.html helpers (POSIX awk only): has_block, install (before the line that contains </head>), remove (only our begin..end lines)
nb(){ n="$(grep -c -F -- "$1" "$2" 2>/dev/null)"; echo "${n:-0}"; }
block_state(){   # $1 index.html -> absent | current | stale | broken
  [ -f "$1" ] || { echo nofile; return; }
  b="$(nb '<!-- astai-session-notice:begin -->' "$1")"; e="$(nb '<!-- astai-session-notice:end -->' "$1")"
  [ "$b" = 0 ] && [ "$e" = 0 ] && { echo absent; return; }
  [ "$b" = 1 ] && [ "$e" = 1 ] || { echo broken; return; }
  awk 'index($0,"<!-- astai-session-notice:begin -->"){on=1} on{print} index($0,"<!-- astai-session-notice:end -->"){on=0}' "$1" > "$W1.cur"
  if cmp -s "$W1.cur" "$BLOCK"; then echo current; else echo stale; fi; rm -f "$W1.cur"
}
block_remove(){ awk 'index($0,"<!-- astai-session-notice:begin -->"){skip=1} !skip{print} index($0,"<!-- astai-session-notice:end -->"){skip=0}' "$1" > "$1.la.new" && cat "$1.la.new" > "$1"; rm -f "$1.la.new"; }
block_install(){ awk -v blk="$BLOCK" '/<\/head>/ && !done { while ((getline l < blk) > 0) print l; done=1 } { print }' "$1" > "$1.la.new" && cat "$1.la.new" > "$1"; rm -f "$1.la.new"; }
W1="$(mktemp "${TMPDIR:-/tmp}/la.XXXXXX")"; trap 'rm -f "$W1" "$W1".*; release' EXIT

# ---- 0. MODE=check / CHECK_ONLY=1: strictly read-only (no lock, no backup, no result file, no restart, no write).  Use it after ANY guardrails apply / rollback.
if [ "${MODE:-}" = check ] || [ "${CHECK_ONLY:-0}" = 1 ]; then
  say "CHECK (read-only) profile=$PROFILE target=$T"
  [ -d "$T" ] || { say "CHECK: target dir $T missing"; exit 2; }
  command -v "$PY3" >/dev/null 2>&1 || { say "CHECK: $PY3 not found"; exit 2; }
  MISS=""
  chk_hook(){ if [ ! -f "$2" ]; then say "hook  $1: file missing ($2)"; MISS="$MISS $1"; return; fi
    out="$(pa check "$1" "$2" 2>/dev/null)"; if [ $? = 0 ]; then say "hook  $1: in place ($out)"; else say "hook  $1: NOT in place ($out)"; MISS="$MISS $1"; fi; }
  chk_file(){ if [ ! -f "$2" ]; then say "file  $1: missing"; MISS="$MISS $1"; elif cmp -s "$2" "$3"; then say "file  $1: in place (identical to this package)"; else say "file  $1: present but DIFFERS from this package (older/newer version)"; MISS="$MISS $1"; fi; }
  chk_hook sidecar-app "$T/acl/sidecar/app.py"; chk_hook audit-tool "$T/acl/sidecar/tools/audit_tool.py"; chk_hook nginx-server "$T/acl/nginx/server.inc"; chk_hook de-main "$DE_TREE/main.py"; chk_hook dockerfile "$T/acl/sidecar/Dockerfile"
  chk_hook de-store-purpose "$DE_TREE/guardrails/store.py"
  chk_file login_audit.py "$T/acl/sidecar/login_audit.py" "$HERE/payload/sidecar/login_audit.py"
  chk_file session_alert_routes.py "$DE_TREE/api/session_alert_routes.py" "$HERE/payload/de/session_alert_routes.py"
  FS="$(block_state "$FE/index.html")"; case "$FS" in current) say "front-end notice block: in place (current)" ;; *) say "front-end notice block: $FS"; MISS="$MISS fe-notice" ;; esac
  for k in ACL_SINGLE_SESSION ACL_LOGIN_AUDIT; do say "flag  $k=$(sed -n "s/^$k=//p" "$T/.env" 2>/dev/null | tail -1) (empty = key absent: compose default true)"; done
  if [ -f "$T/compose.loginaudit.yml" ] && grep -q 'compose.loginaudit.yml' "$T/start.sh" 2>/dev/null; then say "overlay compose.loginaudit.yml: present and in start.sh"; else say "overlay compose.loginaudit.yml / start.sh entry: missing"; MISS="$MISS overlay"; fi
  if [ "$($D inspect -f '{{.State.Running}}' "$GW_CT" 2>/dev/null | tail -1 | tr -d '[:space:]')" = true ]; then
    if $D exec "$GW_CT" python -c "import sys;sys.path.insert(0,'/srv/acl');import login_audit" >/dev/null 2>&1; then say "runtime: login_audit importable inside $GW_CT"; else say "runtime: login_audit NOT importable inside $GW_CT (image built before the hooks / without them)"; MISS="$MISS runtime-gateway"; fi
  else say "runtime: $GW_CT not running - runtime not checked (file state above is what counts)"; fi
  if [ "$($D inspect -f '{{.State.Running}}' "$API_CT" 2>/dev/null | tail -1 | tr -d '[:space:]')" = true ]; then
    sp="$($D exec -i "$API_CT" python - --spool-purpose --check < "$HERE/fix_spool_purpose.py" 2>/dev/null | tail -1)"
    case "$sp" in *"poisoned=0"*|"spool: none"*) say "runtime: DE oe_audit spool: $sp" ;; *poisoned=*) say "runtime: DE oe_audit spool is POISONED ($sp)"; MISS="$MISS spool-poison" ;; *) say "runtime: DE oe_audit spool not checked (${sp:-no answer})" ;; esac
  fi
  if [ -n "$MISS" ]; then say "CHECK RESULT: NOT in place:$MISS  ->  re-run: PROFILE=$PROFILE bash $HERE/apply.sh"; exit 1; fi
  say "CHECK RESULT: in place (all hooks, files, front-end block, overlay)"; exit 0
fi

# ---- 1. lock (mkdir is atomic; wait <= 10 min)
if [ "$DRY_RUN" = 1 ]; then say "DRY_RUN=1 PROFILE=$PROFILE: no lock taken, no change will be made"
else
  mkdir -p "$T" 2>/dev/null; n=0
  until mkdir "$LOCK" 2>/dev/null; do n=$((n+1)); [ $n -gt 60 ] && { say "deploy lock busy for 10 min - giving up"; exit 1; }; sleep 10; done
  HAVE_LOCK=1; echo "login-audit pid=$$ ts=$TS" > "$LOCK/owner" 2>/dev/null; step "lock"
fi

# ---- 2. preflight (read-only: patches are tried on temp COPIES)
step "preflight"
[ -d "$T" ] || { say "target dir $T missing"; exit 1; }
command -v "$PY3" >/dev/null 2>&1 || { say "STOP: $PY3 not found (needed for patch_app.py)"; exit 1; }
for f in acl/sidecar/app.py acl/sidecar/audit.py acl/sidecar/guard_client.py acl/sidecar/tools/audit_tool.py acl/sidecar/Dockerfile acl/nginx/server.inc compose.guardrails.yml; do [ -f "$T/$f" ] || { say "STOP: $T/$f missing - the guardrails package (v1.6.1 or later) must be deployed first"; exit 1; }; done
[ -f "$DE_TREE/main.py" ] && [ -d "$DE_TREE/guardrails" ] || { say "STOP: DE app tree $DE_TREE (with guardrails/) missing - guardrails package not deployed"; exit 1; }
grep -q '^GUARD_STATUS_TOKEN=' "$T/.env" 2>/dev/null || { say "STOP: $T/.env has no GUARD_STATUS_TOKEN (guardrails machine token; the session alert uses the same one)"; exit 1; }
for f in apply.sh rollback-login-audit.sh.tpl patch_app.py zhtw_lib.sh check_home_lang.py check_login_audit.py fix_spool_purpose.py compose.loginaudit.yml payload/sidecar/login_audit.py payload/de/session_alert_routes.py payload/frontend/session-notice.block.html; do [ -e "$HERE/$f" ] || { say "STOP: package incomplete ($f)"; exit 1; }; done
( cd "$HERE" && [ -f MANIFEST.sha256 ] && { shasum -a 256 -c MANIFEST.sha256 >/dev/null 2>&1 || sha256sum -c MANIFEST.sha256 >/dev/null 2>&1; } ) || { say "STOP: MANIFEST.sha256 check failed"; exit 1; }
# patch dry run on temp copies: every anchor must exist exactly once (or the hook is already present)
PSTATE=""
try_patch(){   # $1 kind $2 target file
  cp "$2" "$W1.try" && pa apply "$1" "$W1.try" >/dev/null 2>"$W1.err" || { say "STOP: cannot patch $2 ($1): $(cat "$W1.err" 2>/dev/null | tail -1) - the file differs from what the hooks expect"; rm -f "$W1.try"; exit 1; }
  [ "$1" != nginx-server ] || pa lint nginx-server "$W1.try" >/dev/null 2>"$W1.err" || { say "STOP: patched $2 fails the nginx syntax lint: $(tail -1 "$W1.err" 2>/dev/null)"; rm -f "$W1.try"; exit 1; }
  if pa check "$1" "$2" >/dev/null 2>&1; then PSTATE="$PSTATE $1=present"; else PSTATE="$PSTATE $1=to-apply"; fi; rm -f "$W1.try"
}
try_patch sidecar-app "$T/acl/sidecar/app.py"; try_patch audit-tool "$T/acl/sidecar/tools/audit_tool.py"; try_patch nginx-server "$T/acl/nginx/server.inc"; try_patch de-main "$DE_TREE/main.py"; try_patch dockerfile "$T/acl/sidecar/Dockerfile"
# de-store-purpose is a hot-fix for a guardrails bug, independent of the login audit: an unusable anchor is a WARN, never a STOP
STORE_F="$DE_TREE/guardrails/store.py"
if [ -f "$STORE_F" ]; then
  cp "$STORE_F" "$W1.try" && pa apply de-store-purpose "$W1.try" >/dev/null 2>"$W1.err" && { pa check de-store-purpose "$STORE_F" >/dev/null 2>&1 && PSTATE="$PSTATE de-store-purpose=present" || PSTATE="$PSTATE de-store-purpose=to-apply"; } || { STORE_SKIP=1; say "WARN cannot patch $STORE_F (de-store-purpose): $(tail -1 "$W1.err" 2>/dev/null) - hot-fix will be skipped, fix purpose= by hand"; PSTATE="$PSTATE de-store-purpose=anchor-missing"; }
  rm -f "$W1.try"
else STORE_SKIP=1; say "WARN $STORE_F missing: de-store-purpose hot-fix skipped"; PSTATE="$PSTATE de-store-purpose=file-missing"; fi
say "hooks:$PSTATE"
FE_STATE="$(block_state "$FE/index.html")"
case "$FE_STATE" in broken) say "STOP: $FE/index.html has an unbalanced astai-session-notice block - fix by hand"; exit 1;; esac
say "front-end notice block: $FE_STATE"; [ -f "$FE/index.html" ] && say "$(zh_describe "$FE")"
grep -q '</head>' "$FE/index.html" 2>/dev/null || { [ "$FE_STATE" = nofile ] || { say "STOP: $FE/index.html has no </head> line"; exit 1; }; }
home_ok(){ awk '/^\[nonrest\]/{s=1} s && $1=="GET" && $2=="/Home" && $3=="all"{f=1} END{exit f?0:1}' "$1"; }
if home_ok "$T/acl/sidecar/policy/rest_allowlist.conf"; then HOME_PRE=ok; else HOME_PRE=missing; say "WARN deployed allowlist has no 'GET /Home all' (not caused by this package; the policy files are not touched here)"; fi
say "preflight OK (guardrails stack present; hooks anchor-checked on copies; payload integrity)"

if [ "$DRY_RUN" = 1 ]; then
  say "PLAN: backup (sidecar tree, nginx includes, .env, start.sh, DE main.py, fe-dist/index.html, images tagged pre-loginaudit-<ts>) -> $BK ; install $T/rollback-login-audit.sh BEFORE any change"
  say "PLAN: sidecar: copy login_audit.py, patch app.py + tools/audit_tool.py (marker hooks, insert-only); Dockerfile: ONE line COPY login_audit.py ./ (marker); nginx: patch acl/nginx/server.inc (CF-Connecting-IP x2, 401 session_superseded body)"
  say "PLAN: DE api tree $DE_TREE: add api/session_alert_routes.py, patch main.py (2 marker lines; skipped when present)"
  say "PLAN: DE tree hot-fix de-store-purpose: $DE_TREE/guardrails/store.py purpose=\"SECURITY\" -> \"QA\" (one marker-tagged line; skipped with INFO when upstream already fixed); after the health check: poisoned rows of the DE oe_audit spool (purpose not in the allowed list) -> QA inside $API_CT (non-fatal)"
  say "PLAN: .env: add only missing keys (ACL_SINGLE_SESSION=true ACL_LOGIN_AUDIT=true ACL_TRUSTED_PROXIES=<loopback+private>); compose.loginaudit.yml added to the stack ($COMPOSE_FILES)"
  say "PLAN: fe-dist/index.html: $( [ "$FE_STATE" = absent ] && echo 'insert ONE block <!-- astai-session-notice:begin/end --> before </head>' || echo "block state '$FE_STATE' -> $( [ "$FE_STATE" = current ] && echo 'nothing to do' || echo 'update/skip' )" ); astai-zh-tw blocks snapshotted before and verified byte-identical after (else automatic rollback)"
  say "PLAN: $( [ "$BUILD_DE" = 1 ] && echo 'build access-gateway + digital-employee-migrate/api images' || echo 'build access-gateway' ) ; recreate access-gateway, nginx -t + reload, recreate digital-employee-api (de-bridge untouched)"
  say "PLAN: verify: containers healthy, sidecar /_acl/health, nginx -t, DE session-alert route (422 on empty body = reachable, nothing written), non-admin login ($LOGIN_ACCT, password from $T/secrets/acl_test_accounts.creds, not printed) -> LOGIN row with UA + IP + session hash, JSONL hash chain, oe_audit chain (psql audit.verify_chain() in $DB; before/after; unreachable = unverifiable, not broken), container env of the overlay, /audit writable for the sidecar user, route file visible in the DE container, /Home?lang= still reachable, zh-TW blocks unchanged; ANY failure -> automatic rollback; result JSON $RES"
  say "DRY_RUN complete: nothing modified"; exit 0
fi
exec > >(tee -a "$LOG") 2>&1
cd "$T" || exit 1

# ---- 3. backup + rollback script (installed BEFORE any change)
step "backup"; mkdir -p "$BK" "$T/logs"
cp -R acl/sidecar "$BK/acl-sidecar"; cp -R acl/nginx "$BK/acl-nginx"; [ -f .env ] && { cp -p .env "$BK/.env"; chmod 600 "$BK/.env"; }; [ -f start.sh ] && cp -p start.sh "$BK/start.sh"
[ -f "$DE_TREE/guardrails/store.py" ] && cp -p "$DE_TREE/guardrails/store.py" "$BK/de-store.py"; cp -p "$DE_TREE/main.py" "$BK/de-main.py"; [ -f "$DE_TREE/api/session_alert_routes.py" ] && cp -p "$DE_TREE/api/session_alert_routes.py" "$BK/pre.session_alert_routes.py"
[ -f "$FE/index.html" ] && cp -p "$FE/index.html" "$BK/fe-index.html"; cp "$HERE/zhtw_lib.sh" "$BK/zhtw_lib.sh"; cp "$HERE/patch_app.py" "$BK/patch_app.py"
[ -f "$FE/index.html" ] && { zh_snapshot "$FE" "$BK/zhtw" || say "WARN zh-TW snapshot failed"; }
for f in compose.loginaudit.yml check_login_audit.py check_home_lang.py; do [ -f "$f" ] && cp -p "$f" "$BK/pre.$f"; done
: > "$BK/env-added.txt"
{ echo "sidecar-app $(pa check sidecar-app acl/sidecar/app.py >/dev/null 2>&1 && echo present || echo absent)"; echo "audit-tool $(pa check audit-tool acl/sidecar/tools/audit_tool.py >/dev/null 2>&1 && echo present || echo absent)"; echo "nginx-server $(pa check nginx-server acl/nginx/server.inc >/dev/null 2>&1 && echo present || echo absent)"; echo "de-main $(pa check de-main "$DE_TREE/main.py" >/dev/null 2>&1 && echo present || echo absent)"; echo "dockerfile $(pa check dockerfile acl/sidecar/Dockerfile >/dev/null 2>&1 && echo present || echo absent)"; echo "de-store-purpose $(pa check de-store-purpose "$DE_TREE/guardrails/store.py" >/dev/null 2>&1 && echo present || echo absent)"; } > "$BK/pre.hooks"
GW_IMG="$($D inspect -f '{{.Config.Image}}' "$GW_CT" 2>/dev/null)"; API_IMG="$($D inspect -f '{{.Config.Image}}' "$API_CT" 2>/dev/null)"
for img in "$GW_IMG" "$API_IMG"; do [ -n "$img" ] && $D tag "$img" "${img%%:*}:pre-loginaudit-$TS" 2>/dev/null; done
grep -q 'compose.loginaudit.yml' start.sh 2>/dev/null && echo 1 > "$BK/pre.start-has-overlay"
printf '{"ts":"%s","gateway_image":"%s","api_image":"%s","profile":"%s","build_de":%s,"de_tree":"%s"}\n' "$TS" "$GW_IMG" "$API_IMG" "$PROFILE" "$BUILD_DE" "$DE_TREE" > "$BK/state.json"
sed -e "s|@TARGET@|$T|" -e "s|@PROFILE@|$PROFILE|" "$HERE/rollback-login-audit.sh.tpl" > "$T/rollback-login-audit.sh"; chmod 755 "$T/rollback-login-audit.sh"
CHANGED=1
# oe_audit chain BEFORE (v1.0.2): ask the DB directly - the same way the guardrails apply reaches it ($D exec <db> psql -U admin).  t = intact, f = broken (only this counts as broken),
# anything else (container/psql/function not reachable) = "unverifiable" - never blamed on this package, never reported as broken.
db_chain(){   # $1 output file -> prints ok | broken | unverifiable
  o="$($D exec "$DB" psql -X -t -A -U admin -d oe_audit -c "select ok, checked, broken_at, message from audit.verify_chain()" 2>&1)"; rc=$?; printf '%s\n' "$o" | tail -5 > "$1"
  first="$(printf '%s\n' "$o" | grep -E '^[tf]\|' | head -1 | cut -d'|' -f1)"
  if [ "$rc" = 0 ] && [ "$first" = t ]; then echo ok; elif [ "$rc" = 0 ] && [ "$first" = f ]; then echo broken; else echo unverifiable; fi
}
DB_PRE="$(db_chain "$BK/db-verify-pre.txt")"
say "oe_audit hash chain before: $DB_PRE"

# ---- 4. stage
step "stage"
cp "$HERE/payload/sidecar/login_audit.py" acl/sidecar/login_audit.py
pa apply sidecar-app acl/sidecar/app.py >/dev/null || rollback "patch sidecar app.py"
pa apply audit-tool acl/sidecar/tools/audit_tool.py >/dev/null || rollback "patch audit_tool.py"
pa apply dockerfile acl/sidecar/Dockerfile >/dev/null || rollback "patch sidecar Dockerfile (COPY login_audit.py)"
pa apply nginx-server acl/nginx/server.inc >/dev/null || rollback "patch nginx server.inc"
pa lint nginx-server acl/nginx/server.inc >/dev/null 2>&1 || rollback "nginx syntax lint of the patched server.inc"
pa check dockerfile acl/sidecar/Dockerfile >/dev/null 2>&1 || rollback "sidecar Dockerfile still does not copy login_audit.py"
mkdir -p "$DE_TREE/api"; cp "$HERE/payload/de/session_alert_routes.py" "$DE_TREE/api/session_alert_routes.py" && pa apply de-main "$DE_TREE/main.py" >/dev/null || rollback "patch DE main.py"
if [ "$STORE_SKIP" = 0 ]; then o="$(pa apply de-store-purpose "$STORE_F" 2>&1)" && say "$o" || { STORE_SKIP=1; say "WARN de-store-purpose: $o"; }; else say "de-store-purpose: skipped (see preflight WARN)"; fi
cp "$HERE/compose.loginaudit.yml" compose.loginaudit.yml; cp "$HERE/check_login_audit.py" check_login_audit.py; cp "$HERE/check_home_lang.py" check_home_lang.py
touch .env; chmod 600 .env
for kv in "ACL_SINGLE_SESSION=${ACL_SINGLE_SESSION:-true}" "ACL_LOGIN_AUDIT=${ACL_LOGIN_AUDIT:-true}" "ACL_TRUSTED_PROXIES=${ACL_TRUSTED_PROXIES:-127.0.0.0/8,::1/128,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,fc00::/7}"; do
  k="${kv%%=*}"; grep -q "^$k=" .env || { printf '%s\n' "$kv" >> .env; echo "$k" >> "$BK/env-added.txt"; ENV_ADDED="$ENV_ADDED $k"; }
done
ENV_ADDED="${ENV_ADDED# }"; say ".env keys added: ${ENV_ADDED:-none}"
if [ -f start.sh ] && ! grep -q 'compose.loginaudit.yml' start.sh; then
  if grep -q -- '-f compose.guardrails.yml' start.sh; then sed -i.tmp 's|-f compose.guardrails.yml|-f compose.guardrails.yml -f compose.loginaudit.yml|' start.sh; rm -f start.sh.tmp; else say "WARN start.sh has no '-f compose.guardrails.yml': add '-f compose.loginaudit.yml' to its compose command by hand"; fi
fi
if [ -f "$FE/index.html" ]; then
  case "$FE_STATE" in
    absent) block_install "$FE/index.html"; FE_NOTICE=installed ;;
    stale) block_remove "$FE/index.html"; block_install "$FE/index.html"; FE_NOTICE=updated ;;
    current) FE_NOTICE=already-current ;;
  esac
  say "front-end notice block: $FE_NOTICE"
else FE_NOTICE="skipped (no fe-dist/index.html)"; say "WARN $FE_NOTICE: the old browser still gets the 401 + login redirect from OE's own handling, but no notice is shown"; fi
# zh-TW locale package (v3): blocks byte-identical, chunk sha256 unchanged, importmap order (same verification as the guardrails package)
if [ -f "$FE/index.html" ]; then
  if zh_verify "$FE" "$BK/zhtw"; then
    case "$ZH_STATE" in not-present) say "zh-TW locale package: not present (nothing to preserve)" ;; *) say "zh-TW locale preserved: importmap + locale blocks byte-identical (1 begin/end each), messages-zh_TW chunk(s) unchanged" ;; esac
    [ -z "$ZH_WARN" ] || say "WARN zh-TW: $ZH_WARN"
  else rollback "zh-TW locale package damaged by the notice block step:$ZH_ERR"; fi
  [ "$(nb '<!-- astai-session-notice:begin -->' "$FE/index.html")" = 1 ] || [ "$FE_NOTICE" != installed ] || rollback "notice block not found after install"
fi

# ---- 5. build + recreate (gateway -> nginx -> DE api; de-bridge is untouched)
step "build-recreate"
dc build access-gateway >"$BK/build1.log" 2>&1 || { tail -5 "$BK/build1.log" | sed "s/^/[build] /"; rollback "build access-gateway"; }
if [ "$BUILD_DE" = 1 ]; then dc build digital-employee-migrate digital-employee-api >"$BK/build2.log" 2>&1 || rollback "build digital-employee-migrate/api image"; fi
dc up -d --no-deps --force-recreate access-gateway >"$BK/up1.log" 2>&1 || rollback "compose up access-gateway"
$D exec "$NGX_CT" sh -c "envsubst '\$OE_HTTPS_PORT' < /etc/nginx/nginx.conf.template > /etc/nginx/nginx.conf && nginx -t && nginx -s reload" >/dev/null 2>&1 || rollback "nginx -t / reload"
dc up -d --no-deps --force-recreate digital-employee-api >"$BK/up2.log" 2>&1 || rollback "compose up digital-employee-api"

# image ids AFTER this run's build/recreate: a manual rollback re-tags the pre-run images only if the running image is still the one recorded here (else another package replaced it since)
{ echo "gateway $($D inspect -f '{{.Image}}' "$GW_CT" 2>/dev/null | tail -1)"; echo "api $($D inspect -f '{{.Image}}' "$API_CT" 2>/dev/null | tail -1)"; } > "$BK/post-images.txt"
# ---- 6. verification
step "health"
# unhealthy container: keep the last 60 log lines (lines that may hold a secret are dropped: password / token / secret / DSN / key / cookie ...) in $BK/health-<ct>.log, show the tail
diag(){ f="$BK/health-$1.log"; $D logs --tail 60 "$1" 2>&1 | grep -viE 'passw|passwd|token|secret|dsn|postgres(ql)?://|api[_-]?key|authorization|cookie|bearer' > "$f" 2>/dev/null; chmod 600 "$f" 2>/dev/null
  say "container $1: state=$($D inspect -f '{{.State.Status}}/{{.State.Health.Status}}' "$1" 2>/dev/null | tail -1) ; last log lines (filtered; full filtered copy: $f):"; tail -8 "$f" | sed 's/^/    | /'; }
ok=0; i=0; HEALTH_MAX="${HEALTH_MAX:-60}"          # 60 x 3 s = 180 s
while [ $i -lt "$HEALTH_MAX" ]; do
  bad=0; for c in "$GW_CT" "$API_CT" "$BR_CT"; do s=$($D inspect -f '{{.State.Health.Status}}' "$c" 2>/dev/null); [ "$s" = healthy ] || bad=1; done
  [ $bad = 0 ] && { ok=1; break; }; i=$((i+1)); sleep 3
done
[ $ok = 1 ] || { for c in "$GW_CT" "$API_CT" "$BR_CT"; do [ "$($D inspect -f '{{.State.Health.Status}}' "$c" 2>/dev/null)" = healthy ] || diag "$c"; done; rollback "containers not healthy"; }
gh=$($D exec "$GW_CT" python -c "import urllib.request as u;print(u.urlopen('http://127.0.0.1:8080/_acl/health',timeout=5).status)" 2>/dev/null | tail -1 | tr -d '[:space:]'); [ "$gh" = 200 ] || { diag "$GW_CT"; rollback "sidecar /_acl/health ($gh)"; }
$D exec "$GW_CT" python -c "import sys;sys.path.insert(0,'/srv/acl');import login_audit" >/dev/null 2>&1 || { diag "$GW_CT"; rollback "login_audit module not importable inside $GW_CT (image not rebuilt / Dockerfile does not COPY it?)"; }
# overlay env really reached the container (compose interpolation reads .env through --env-file); expected value = the .env key if set, else the overlay default
envv="$($D exec "$GW_CT" python -c "import os
for k in ('ACL_SINGLE_SESSION','ACL_LOGIN_AUDIT'): print(k+'='+os.environ.get(k,''))
print('ACL_TRUSTED_PROXIES_set='+str(bool(os.environ.get('ACL_TRUSTED_PROXIES'))))
print('ACL_ALERT_URL_set='+str(bool(os.environ.get('ACL_ALERT_URL'))))" 2>/dev/null)"
for k in ACL_SINGLE_SESSION ACL_LOGIN_AUDIT; do want="$(sed -n "s/^$k=//p" .env 2>/dev/null | tail -1)"; want="${want:-true}"; got="$(printf '%s\n' "$envv" | sed -n "s/^$k=//p" | head -1)"
  [ "$got" = "$want" ] || rollback "overlay env did not reach $GW_CT: $k is '$got' in the container, '$want' expected (compose.loginaudit.yml not in the stack?)"; done
printf '%s\n' "$envv" | grep -q '^ACL_TRUSTED_PROXIES_set=True' && printf '%s\n' "$envv" | grep -q '^ACL_ALERT_URL_set=True' || rollback "ACL_TRUSTED_PROXIES / ACL_ALERT_URL missing inside $GW_CT"
say "overlay env inside $GW_CT: ACL_SINGLE_SESSION / ACL_LOGIN_AUDIT as in .env, ACL_TRUSTED_PROXIES + ACL_ALERT_URL set"
# state file: the sidecar runs as uid 10001 on a read-only rootfs; only the /audit bind mount is writable.  A write probe there tells whether the session state can be persisted (else: works in memory only, lost at restart)
wp="$($D exec "$GW_CT" python -c "import os
d=os.path.dirname(os.environ.get('ACL_AUDIT_FILE','/audit/x'));p=os.path.join(d,'.la_probe%d'%os.getpid())
try:
    open(p,'w').close();os.remove(p);print('w-ok uid=%d'%os.getuid())
except Exception as e:
    print('w-fail uid=%d %s'%(os.getuid(),type(e).__name__))" 2>/dev/null | tail -1)"
case "$wp" in w-ok*) STATE_PERSIST=writable; say "sidecar state dir writable ($wp)" ;; *) STATE_PERSIST="NOT-writable"; say "WARN sidecar cannot write its state dir ($wp): sessions are tracked in memory only and are lost at a restart. Fix on the host: make $T/logs/acl writable for uid 10001 (e.g. chown 10001:10001), then recreate access-gateway" ;; esac
# route file visible in the DE container (box: bind mount of $DE_TREE; mac: built image)
$D exec -w /app "$API_CT" python -c "import importlib.util as u,sys;sys.exit(0 if u.find_spec('app.api.session_alert_routes') else 1)" >/dev/null 2>&1 || { diag "$API_CT"; rollback "app/api/session_alert_routes.py not visible inside $API_CT (bind mount of $DE_TREE / image not rebuilt?)"; }
$D exec "$NGX_CT" nginx -t >/dev/null 2>&1 || rollback "nginx -t"
# DE hot-fix verification (reported, never a rollback reason: it repairs a guardrails bug and is independent of the login audit)
hs="$([ -f "$STORE_F" ] && pa check de-store-purpose "$STORE_F" 2>/dev/null | sed 's/^store-purpose=//')"
cs="$($D exec -w /app "$API_CT" python -c "t=open('app/guardrails/store.py').read();print('store-purpose-state='+('buggy' if 'purpose=\"SECURITY\"' in t else 'fixed'))" 2>/dev/null | sed -n 's/^store-purpose-state=//p' | head -1)"
case "$hs/$cs" in
  present/fixed|upstream-fixed/fixed) STORE_STATE="fixed ($hs)"; say "DE guardrails/store.py: purpose fixed (host file: $hs; inside $API_CT: fixed) - guard events can be mirrored to oe_audit" ;;
  *) STORE_STATE="NOT-fixed (host: ${hs:-n/a}, container: ${cs:-n/a})"; say "WARN DE guardrails/store.py purpose NOT fixed (host file: ${hs:-n/a}, container: ${cs:-n/a}); guard events still fail the oe_audit CHECK (purpose=SECURITY). Fix by hand or re-run after correcting the anchor" ;;
esac
# poisoned spool rows -> QA (container /tmp spool; the recreate above wipes a spool kept only in the container layer, a volume-backed or surviving file is repaired here)
sp="$($D exec -i "$API_CT" python - --spool-purpose < "$HERE/fix_spool_purpose.py" 2>&1 | tail -1)"
case "$sp" in *"fixed=0"*|"spool: none"*) SPOOL_FIX="clean"; say "DE oe_audit spool: $sp" ;; *"fixed="*) SPOOL_FIX="repaired"; say "DE oe_audit spool repaired (the next DE audit write re-sends it): $sp" ;; *) SPOOL_FIX="unknown"; say "WARN DE oe_audit spool not repaired / not checked: ${sp:-no answer}" ;; esac
c=$(curl -sk -m 20 -o /dev/null -w '%{http_code}' "$PUB/login"); [ "$c" = 200 ] || rollback "public URL HTTP $c"
# DE route is live: an EMPTY body fails validation (422) before anything is written; 404 = route missing (image not rebuilt / tree not mounted)
rr=$($D exec "$API_CT" python -c "import os,urllib.request as u,urllib.error as e
r=u.Request('http://127.0.0.1:8000/internal/guard/session-alert',data=b'{}',headers={'X-Guard-Token':os.environ['GUARD_STATUS_TOKEN'],'Content-Type':'application/json'},method='POST')
try: print(u.urlopen(r,timeout=8).status)
except e.HTTPError as x: print(x.code)" 2>/dev/null | tail -1 | tr -d '[:space:]')
[ "$rr" = 422 ] || rollback "DE session-alert route answered '$rr' (expected 422 for an empty body)"
bc=$(curl -sk -m 15 -o /dev/null -w '%{http_code}' "$PUB/api/OpenELIS-Global/rest/digital-employee/admin/guard/alerts"); case "$bc" in 401|403) : ;; *) rollback "admin guard path answered $bc without auth" ;; esac
CREDS="$T/secrets/acl_test_accounts.creds"; AUDF="$T/logs/acl/acl_audit_v1.jsonl"
step "login-check"
"$PY3" "$HERE/check_login_audit.py" --base "$PUB" --creds "$CREDS" --login "$LOGIN_ACCT" --audit-file "$AUDF" --sidecar-dir "$T/acl/sidecar" --insecure; lc=$?
case "$lc" in
  0) LOGIN_CHECK="pass"; JSONL_VERIFY="ok" ;;
  1) rollback "live login check: no proper LOGIN audit row / broken hash chain" ;;
  *) LOGIN_CHECK="skipped"; say "WARN live login check could not run (no credential / login failed): verifying the JSONL chain only"
     if "$PY3" -B "$T/acl/sidecar/audit.py" verify "$AUDF" >/dev/null 2>&1; then JSONL_VERIFY="ok"; else [ -f "$AUDF" ] && rollback "JSONL hash chain broken"; JSONL_VERIFY="no-file"; fi ;;
esac
DB_POST="$(db_chain "$BK/db-verify-post.txt")"
case "$DB_POST" in
  ok) DB_VERIFY="ok" ;;
  broken) if [ "$DB_PRE" = ok ]; then rollback "oe_audit hash chain broken after the deployment (verify_chain returned f; it was intact before)"; else DB_VERIFY="broken (before: $DB_PRE)"; say "WARN oe_audit hash chain is broken but was not known intact before this deployment ($DB_PRE): not caused by this package, see $BK/db-verify-*.txt"; fi ;;
  *) if [ "$DB_PRE" = ok ]; then rollback "oe_audit hash chain not verifiable after the deployment (it was intact before): $(head -c 200 "$BK/db-verify-post.txt" | tr '\n' ' ')"; else DB_VERIFY="unverifiable"; say "WARN oe_audit hash chain could not be verified (before: $DB_PRE, after: unverifiable): psql audit.verify_chain() in $DB not reachable - not treated as broken"; fi ;;
esac
say "hash chain: JSONL=$JSONL_VERIFY oe_audit=$DB_VERIFY"
step "home-check"
"$PY3" "$HERE/check_home_lang.py" --base "$PUB" --creds "$CREDS" --login "$LOGIN_ACCT" --insecure; hc=$?
case "$hc" in
  0) HOME_CHECK="live-pass" ;;
  1) if [ "$HOME_PRE" = ok ]; then rollback "live check: non-admin GET /Home?lang= is blocked (403 not_in_allowlist)"; else HOME_CHECK="blocked-before-too"; say "WARN GET /Home?lang= is blocked, as it already was before this deployment (allowlist lacked it)"; fi ;;
  *) HOME_CHECK="unverified"; say "WARN GET /Home?lang= could not be verified live (rc=$hc)" ;;
esac
[ "$HOME_PRE" != ok ] || home_ok acl/sidecar/policy/rest_allowlist.conf || rollback "deployed allowlist lost 'GET /Home all'"
say "Home?lang= check: $HOME_CHECK ; allowlist keeps GET /Home all"
step "done"; STATUS=ok; write_result ok "applied"
say "OK. result: $RES ; rollback: bash $T/rollback-login-audit.sh ; switch off without rollback: set ACL_SINGLE_SESSION=false / ACL_LOGIN_AUDIT=false in $T/.env and recreate access-gateway"
