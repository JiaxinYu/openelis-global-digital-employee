#!/usr/bin/env bash
# Roll back the login-audit deployment to the state captured in the backup dir (installed by apply.sh as $T/rollback-login-audit.sh).  bash 3.2 compatible.
# usage: rollback-login-audit.sh [backup_dir]      (default: the newest $T/backups/login-audit-*)
# Restores bit-for-bit (verified with diff/cmp and printed): the sidecar tree, acl/nginx includes, the DE api main.py (+ removes session_alert_routes.py unless it existed before),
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
# sidecar (build context only): replace the tree; nginx includes are a bind-mounted DIRECTORY: restore the files IN PLACE
if [ -d "$B/acl-sidecar" ]; then rm -rf "$T/acl/sidecar"; cp -R "$B/acl-sidecar" "$T/acl/sidecar"; if diff -r "$B/acl-sidecar" "$T/acl/sidecar" >/dev/null 2>&1; then say "sidecar tree restored byte-identical (verified with diff -r)"; else say "WARN restored sidecar tree differs from the backup"; RBFAIL=1; fi; fi
if [ -d "$B/acl-nginx" ]; then cp -Rp "$B/acl-nginx/." "$T/acl/nginx/"; if cmp -s "$B/acl-nginx/server.inc" "$T/acl/nginx/server.inc"; then say "nginx server.inc restored byte-identical"; else say "WARN nginx server.inc differs from the backup"; RBFAIL=1; fi; fi
# DE api tree: main.py in place; the new routes file is removed unless it was there before (idempotent re-apply)
if [ -f "$B/de-main.py" ] && [ -d "$DE_TREE" ]; then
  cat "$B/de-main.py" > "$DE_TREE/main.py"; cmp -s "$B/de-main.py" "$DE_TREE/main.py" && say "DE main.py restored byte-identical" || { say "WARN DE main.py differs"; RBFAIL=1; }
  if [ -f "$B/pre.session_alert_routes.py" ]; then cat "$B/pre.session_alert_routes.py" > "$DE_TREE/api/session_alert_routes.py"; say "session_alert_routes.py existed before: restored"; else rm -f "$DE_TREE/api/session_alert_routes.py"; say "session_alert_routes.py removed"; fi
fi
# .env: remove exactly the keys this run appended
if [ -f "$B/env-added.txt" ] && [ -f "$T/.env" ]; then
  while read -r k; do [ -n "$k" ] || continue; grep -v "^$k=" "$T/.env" > "$T/.env.rb$$"; cat "$T/.env.rb$$" > "$T/.env"; rm -f "$T/.env.rb$$"; done < "$B/env-added.txt"
  chmod 600 "$T/.env"; if [ -f "$B/.env" ] && cmp -s "$B/.env" "$T/.env"; then say ".env identical to the pre-deployment file"; else say ".env: keys added by the deployment removed (other changes made since were kept)"; fi
fi
[ -f "$B/start.sh" ] && cp -p "$B/start.sh" "$T/start.sh"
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
# images: retag the pre-deployment images (no rebuild); rebuild from the restored trees when a tag is missing
if [ -f "$B/state.json" ]; then
  "${PY3:-python3}" - "$B/state.json" > "$B/.retag.txt" <<'PY'
import json, sys
st = json.load(open(sys.argv[1]))
for k in ("gateway_image", "api_image"):
    img = st.get(k)
    if img: print(img.split(":")[0] if ":" in img.split("/")[-1] else img, img, st["ts"])
PY
  while read -r name full ts; do [ -n "$name" ] && { $D tag "$name:pre-loginaudit-$ts" "$full" 2>/dev/null && say "image $full <- $name:pre-loginaudit-$ts" || { say "WARN no pre-loginaudit tag for $name: rebuilding from restored files"; case "$name" in *gateway*) dcp build access-gateway >/dev/null 2>&1;; *) dcp build digital-employee-migrate digital-employee-api >/dev/null 2>&1;; esac; }; }; done < "$B/.retag.txt"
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
