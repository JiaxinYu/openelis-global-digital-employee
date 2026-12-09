#!/usr/bin/env bash
# Roll back the login-audit deployment to the state captured in the backup dir (installed by apply.sh as $T/rollback-login-audit.sh).  bash 3.2 compatible.
# usage: rollback-login-audit.sh [backup_dir]      (default: the newest $T/backups/login-audit-*)
# Removes ONLY what this package added (v1.0.2, surgical: marker hooks in app.py / audit_tool.py / server.inc / Dockerfile / DE main.py, login_audit.py, session_alert_routes.py unless they existed before; v1.0.3: the de-store-purpose line in guardrails/store.py goes back to the original text; spool rows already repaired stay repaired) - never copies old files over live ones, so a guardrails
# apply/rollback done in between can not be mixed with stale files; compared with the backup afterwards (identical = bit-for-bit, printed).  Also: images re-tagged only if still the ones this run produced;
# compose.loginaudit.yml / check_login_audit.py / check_home_lang.py (restored or removed), start.sh, and removes exactly the .env keys this run added.
# fe-dist/index.html: manual rollback removes ONLY the <!-- astai-session-notice:begin/end --> block (everything injected by other packages stays); the automatic rollback inside apply.sh (lock held,
# nothing else touched the file) puts the whole pre-run file back.  Either way the zh-TW locale blocks are verified against the snapshot apply.sh took.
# oe_audit: this package changes no schema; the LOGIN / SESSION_SUPERSEDED rows already written stay (the audit chain is append-only and must not lose rows).  The sidecar state file
# (/audit volume: .login_sessions_v1.json, hashes only) is left in place - it is ignored by the restored sidecar and read again if the package is re-applied.
set -u
PROFILE="${PROFILE:-@PROFILE@}"
T="${ASTAI_DIR:-@TARGET@}"
if [ "$PROFILE" = box ]; then D="${DOCKER:-sudo docker}"; PUB="${PUBLIC_URL:-https://127.0.0.1:18443}"; ISO="${ISO:-/workspace/trial-site-macmini/isolation}"
  BASE_FILE="${BASE_FILE:-compose.full.yml}"; COMPOSE_CMD="${COMPOSE_CMD:-sudo env LLM_PROVIDER=mock LLM_MODEL=mock-v1 LLM_HTTPS_PROXY= docker compose}"; PROJECT_ARGS="${PROJECT_ARGS:--p oe-full}"
  ENV_ARGS="${ENV_ARGS:---env-file $T/.env --env-file $ISO/m1m2/box_acl.env --env-file $ISO/m3m4/box_m3m4.env}"
  PRE_FILES="${PRE_FILES:--f compose.acl.yml -f compose.m3m4.yml -f compose.m3m4.box.yml -f compose.guardrails.yml -f compose.guardrails.box.yml}"
else export PATH=/Applications/OrbStack.app/Contents/MacOS/xbin:$PATH; export DOCKER_HOST="${DOCKER_HOST:-unix://$HOME/.orbstack/run/docker.sock}"
  D="${DOCKER:-docker}"; PUB="${PUBLIC_URL:-https://trial.astai.me}"; BASE_FILE="${BASE_FILE:-compose.mac.yml}"; COMPOSE_CMD="${COMPOSE_CMD:-docker-compose}"; PROJECT_ARGS="${PROJECT_ARGS:-}"
  ENV_ARGS="${ENV_ARGS:---env-file $T/.env}"; PRE_FILES="${PRE_FILES:--f compose.acl.yml -f compose.m3m4.yml -f compose.guardrails.yml}"; fi
NGX_CT="${NGX_CT:-oe-full-proxy-1}"; GW_CT="${GW_CT:-oe-full-access-gateway-1}"; API_CT="${API_CT:-oe-full-digital-employee-api-1}"; BR_CT="${BR_CT:-oe-full-de-bridge-1}"
dcp(){ ( cd "$T" && $COMPOSE_CMD $PROJECT_ARGS $ENV_ARGS -f "$BASE_FILE" $PRE_FILES "$@" ); }     # the stack WITHOUT compose.loginaudit.yml (state before apply)
cd "$T" || exit 1
B="${1:-$(ls -1d "$T"/backups/login-audit-* 2>/dev/null | tail -1)}"
[ -n "$B" ] && [ -d "$B" ] || { echo "[rollback-login-audit] no backup dir found"; exit 1; }
say(){ echo "[rollback-login-audit] $*"; }
LOCK="$T/.deploy.lock"; n=0
if [ "${LA_LOCK_HELD:-0}" != 1 ]; then      # apply.sh already holds the lock when it calls us for an automatic rollback
  until mkdir "$LOCK" 2>/dev/null; do n=$((n+1)); [ $n -gt 60 ] && { say "lock busy >10min, give up"; exit 1; }; sleep 10; done
  echo "rollback-login-audit pid=$$" > "$LOCK/owner" 2>/dev/null
  trap 'rm -f "$LOCK/owner"; rmdir "$LOCK" 2>/dev/null' EXIT
fi
say "restoring from $B"; RBFAIL=0
STATE_DE_TREE="$(sed -n 's/.*"de_tree":"\([^"]*\)".*/\1/p' "$B/state.json" 2>/dev/null)"; DE_TREE="${STATE_DE_TREE:-$T/de-service/app}"
# SURGICAL (v1.0.1): nothing from the backup is copied over a live tree.  Another package (guardrails apply / rollback) may have replaced the sidecar tree, the nginx include or the DE app tree
# since this run; copying the old files back would mix versions.  So only OUR additions are taken out: the marker hook blocks (patch_app.py remove: no-op when they are not there any more),
# login_audit.py and session_alert_routes.py (unless they existed before this run).  Hooks that were already present BEFORE this run (re-apply) stay (pre.hooks).
# Afterwards the result is compared with the backup: identical = proven bit-for-bit; different = reported (an error only for the automatic rollback inside apply.sh, where nothing else can have changed it).
PA="${PY3:-python3}"; PAPY="$B/patch_app.py"; [ -f "$PAPY" ] || PAPY="$T/patch_app.py"
pre_state(){ sed -n "s/^$1 //p" "$B/pre.hooks" 2>/dev/null | tail -1; }
unhook(){   # $1 kind $2 file
  [ -f "$2" ] || { say "hook $1: $2 not there (nothing to remove)"; return; }
  if [ "$(pre_state "$1")" = present ]; then say "hook $1: was already in place before this run: kept"; return; fi
  o="$("$PA" "$PAPY" remove "$1" "$2" 2>&1)" && say "hook $1: $o" || { say "WARN hook $1: remove failed ($o) - file left unchanged"; RBFAIL=1; }
}
unhook sidecar-app "$T/acl/sidecar/app.py"; unhook audit-tool "$T/acl/sidecar/tools/audit_tool.py"; unhook nginx-server "$T/acl/nginx/server.inc"
unhook dockerfile "$T/acl/sidecar/Dockerfile"        # the marker COPY line (v1.0.2); a Dockerfile that copied login_audit.py before this run is kept (pre.hooks)
if [ -f "$B/acl-sidecar/login_audit.py" ]; then cat "$B/acl-sidecar/login_audit.py" > "$T/acl/sidecar/login_audit.py"; say "login_audit.py existed before this run: restored"; else rm -f "$T/acl/sidecar/login_audit.py"; fi
[ -d "$B/acl-sidecar/__pycache__" ] || rm -rf "$T/acl/sidecar/__pycache__"      # bytecode written by an import of our module / helper scripts
if [ -d "$B/acl-sidecar" ]; then
  if diff -r "$B/acl-sidecar" "$T/acl/sidecar" >/dev/null 2>&1; then say "sidecar tree byte-identical to the backup (verified with diff -r)"
  elif [ "${LA_LOCK_HELD:-0}" = 1 ]; then say "WARN sidecar tree differs from the backup after the automatic rollback"; RBFAIL=1
  else say "NOTE sidecar tree differs from the pre-run backup: another package changed it since this run (guardrails re-deploy/rollback?) - only our hooks/files were removed, nothing was overwritten"; fi
fi
if [ -d "$B/acl-nginx" ]; then
  if cmp -s "$B/acl-nginx/server.inc" "$T/acl/nginx/server.inc"; then say "nginx server.inc byte-identical to the backup"
  elif [ "${LA_LOCK_HELD:-0}" = 1 ]; then say "WARN nginx server.inc differs from the backup"; RBFAIL=1
  else say "NOTE nginx server.inc differs from the pre-run backup (another package changed it since): only our hook blocks were removed"; fi
fi
# DE api tree: hook out of main.py; the routes file is removed unless it was there before (idempotent re-apply)
if [ -d "$DE_TREE" ]; then
  unhook de-main "$DE_TREE/main.py"
  unhook de-store-purpose "$DE_TREE/guardrails/store.py"      # v1.0.3: the marker-tagged line goes back to the original text (bit-exact); no-op when absent/upstream-fixed.  NOTE: this re-introduces purpose="SECURITY" (the guardrails bug)
  if [ -f "$B/de-store.py" ] && [ -f "$DE_TREE/guardrails/store.py" ]; then
    if cmp -s "$B/de-store.py" "$DE_TREE/guardrails/store.py"; then say "DE guardrails/store.py byte-identical to the backup"
    elif [ "${LA_LOCK_HELD:-0}" = 1 ]; then say "WARN DE guardrails/store.py differs from the backup after the automatic rollback"; RBFAIL=1
    else say "NOTE DE guardrails/store.py differs from the pre-run backup (another package changed it since): only our marker line was reverted"; fi
  fi
  if [ -f "$B/pre.session_alert_routes.py" ]; then cat "$B/pre.session_alert_routes.py" > "$DE_TREE/api/session_alert_routes.py"; say "session_alert_routes.py existed before: restored"; else rm -f "$DE_TREE/api/session_alert_routes.py"; say "session_alert_routes.py removed"; fi
  if [ -f "$B/de-main.py" ]; then
    if cmp -s "$B/de-main.py" "$DE_TREE/main.py"; then say "DE main.py byte-identical to the backup"
    elif [ "${LA_LOCK_HELD:-0}" = 1 ]; then say "WARN DE main.py differs from the backup after the automatic rollback"; RBFAIL=1
    else say "NOTE DE main.py differs from the pre-run backup (another package changed it since): only our hook block was removed"; fi
  fi
fi
# .env: remove exactly the keys this run appended
if [ -f "$B/env-added.txt" ] && [ -f "$T/.env" ]; then
  while read -r k; do [ -n "$k" ] || continue; grep -v "^$k=" "$T/.env" > "$T/.env.rb$$"; cat "$T/.env.rb$$" > "$T/.env"; rm -f "$T/.env.rb$$"; done < "$B/env-added.txt"
  chmod 600 "$T/.env"; if [ -f "$B/.env" ] && cmp -s "$B/.env" "$T/.env"; then say ".env identical to the pre-deployment file"; else say ".env: keys added by the deployment removed (other changes made since were kept)"; fi
fi
if [ -f "$T/start.sh" ] && [ ! -f "$B/pre.start-has-overlay" ]; then sed 's| -f compose.loginaudit.yml||g' "$T/start.sh" > "$T/start.sh.rb$$" && cat "$T/start.sh.rb$$" > "$T/start.sh"; rm -f "$T/start.sh.rb$$"
  if [ -f "$B/start.sh" ] && cmp -s "$B/start.sh" "$T/start.sh"; then say "start.sh identical to the pre-run file"; else say "start.sh: overlay entry removed (other changes kept)"; fi; fi
# front end
if [ -f "$B/zhtw_lib.sh" ]; then . "$B/zhtw_lib.sh"; fi
IDX="$T/fe-dist/index.html"
if [ -f "$IDX" ]; then
  if [ "${LA_RB_RESTORE_INDEX:-0}" = 1 ] && [ -f "$B/fe-index.html" ]; then cp -p "$B/fe-index.html" "$IDX"; say "fe-dist/index.html restored whole from the pre-deployment copy (automatic rollback)"
  else
    awk 'index($0,"<!-- astai-session-notice:begin -->"){skip=1} !skip{print} index($0,"<!-- astai-session-notice:end -->"){skip=0}' "$IDX" > "$IDX.la.rb" && cat "$IDX.la.rb" > "$IDX"; rm -f "$IDX.la.rb"
    if [ -f "$B/fe-index.html" ] && cmp -s "$B/fe-index.html" "$IDX"; then say "fe-dist/index.html: notice block removed; file byte-identical to the pre-deployment copy"; else say "fe-dist/index.html: notice block removed; other changes made since the deployment were kept"; fi
  fi
  if [ -f "$B/zhtw/present" ] && type zh_verify >/dev/null 2>&1; then
    if [ "$(cat "$B/zhtw/present")" != 1 ]; then say "zh-TW locale package: was not present before (nothing to preserve)"
    elif ZH_SKIP_KEYS=1 zh_verify "$T/fe-dist" "$B/zhtw"; then say "zh-TW locale preserved after rollback: blocks byte-identical, chunk(s) unchanged"
    else say "WARN zh-TW locale package differs after rollback:$ZH_ERR"; RBFAIL=1; fi
  fi
fi
# overlay + helper files: remove, or restore the copy that existed before this run
rm -f "$T/compose.loginaudit.yml" "$T/check_login_audit.py" "$T/check_home_lang.py"
for f in compose.loginaudit.yml check_login_audit.py check_home_lang.py; do [ -f "$B/pre.$f" ] && { cp -p "$B/pre.$f" "$T/$f"; say "restored $f (existed before this run)"; }; done
[ -f "$B/pre.compose.loginaudit.yml" ] && PRE_FILES="$PRE_FILES -f compose.loginaudit.yml"
# images: retag the pre-run images only when the running image is still the one THIS run produced (post-images.txt); if another package replaced it since (guardrails apply/rollback), keep it:
# the sidecar/DE trees were cleaned above and the stack is recreated WITHOUT the overlay, so nothing of ours is needed in it and no stale image can be mixed in.  The automatic rollback inside apply.sh retags unconditionally.
if [ -f "$B/state.json" ]; then
  "${PY3:-python3}" - "$B/state.json" > "$B/.retag.txt" <<'PY'
import json, sys
st = json.load(open(sys.argv[1]))
for k in ("gateway_image", "api_image"):
    img = st.get(k)
    if img: print(k.split("_")[0], img.split(":")[0] if ":" in img.split("/")[-1] else img, img, st["ts"])
PY
  while read -r kind name full ts; do [ -n "$name" ] || continue
    post="$(sed -n "s/^$kind //p" "$B/post-images.txt" 2>/dev/null | tail -1)"
    case "$kind" in gateway) ct="$GW_CT";; *) ct="$API_CT";; esac
    cur="$($D inspect -f '{{.Image}}' "$ct" 2>/dev/null | tail -1)"
    if [ "${LA_LOCK_HELD:-0}" != 1 ] && { [ -z "$post" ] || [ "$cur" != "$post" ]; }; then say "image $full: NOT re-tagged - it is no longer the image this run produced (another package replaced it, or none was recorded); keeping the running one"; continue; fi
    $D tag "$name:pre-loginaudit-$ts" "$full" 2>/dev/null && say "image $full <- $name:pre-loginaudit-$ts" || { say "WARN no pre-loginaudit tag for $name: rebuilding from restored files"; case "$kind" in gateway) dcp build access-gateway >/dev/null 2>&1;; *) dcp build digital-employee-migrate digital-employee-api >/dev/null 2>&1;; esac; }
  done < "$B/.retag.txt"
  rm -f "$B/.retag.txt"
fi
dcp up -d --no-deps --no-build --force-recreate access-gateway >/dev/null 2>&1
$D exec "$NGX_CT" sh -c "envsubst '\$OE_HTTPS_PORT' < /etc/nginx/nginx.conf.template > /etc/nginx/nginx.conf && nginx -t && nginx -s reload" 2>&1 | tail -1
dcp up -d --no-deps --no-build --force-recreate digital-employee-api >/dev/null 2>&1
sleep 8
# self-verification
c=$(curl -sk -m 15 -o /dev/null -w '%{http_code}' "$PUB/login"); say "login page HTTP $c"
if [ -f "$T/acl/sidecar/login_audit.py" ] && [ ! -f "$B/acl-sidecar/login_audit.py" ]; then say "WARN login_audit.py still in the sidecar tree"; RBFAIL=1; fi
grep -q 'astai-session-notice' "$T/fe-dist/index.html" 2>/dev/null && say "NOTE index.html still contains the notice block marker (state before this run already had it)"
if [ "$c" = 200 ] && [ "$RBFAIL" = 0 ]; then say "rollback done (verified: sidecar tree, nginx include, DE main.py, .env, index.html, zh-TW blocks)"; exit 0; fi
say "rollback finished WITH PROBLEMS (login page $c, verification flag $RBFAIL)"; exit 1
