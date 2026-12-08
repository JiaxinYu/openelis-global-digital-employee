#!/usr/bin/env bash
# Roll back the guardrails deployment to the state captured in the backup dir (installed by apply.sh).  bash 3.2 compatible.
# usage: rollback-guardrails.sh [backup_dir]      (default: the newest ~/astai-trial/backups/guardrails-*)
# Restores: de_bridge.py, access-gateway sidecar + nginx includes, .env, start.sh, fe-dist/index.html (widget back to the previous build), removes the guardrails/rating overlay (DE api falls back to its image code).
# DB tables agent_meta.guard_* and agent_meta.weekly_rating* are additive and are kept (harmless when the code is rolled back; ratings are not lost); drop them by hand only if wanted.
set -u
PROFILE="${PROFILE:-@PROFILE@}"
if [ "$PROFILE" = box ]; then DC="${OE_COMPOSE:-docker compose} --env-file .env -f compose.acl.yml -f compose.m3m4.yml"; PUB="${PUBLIC_URL:-https://127.0.0.1:18443}"; DK="sudo docker"
else export PATH=/Applications/OrbStack.app/Contents/MacOS/xbin:$PATH; export DOCKER_HOST="${DOCKER_HOST:-unix://$HOME/.orbstack/run/docker.sock}"
  DC="docker-compose --env-file .env -f compose.mac.yml -f compose.acl.yml -f compose.m3m4.yml"; PUB="${PUBLIC_URL:-https://127.0.0.1:18443}"; DK=docker; fi
T="${ASTAI_DIR:-@TARGET@}"; cd "$T" || exit 1
B="${1:-$(ls -1d "$T"/backups/guardrails-* 2>/dev/null | tail -1)}"
[ -n "$B" ] && [ -d "$B" ] || { echo "[rollback] no backup dir found"; exit 1; }
say(){ echo "[rollback] $*"; }
LOCK="$T/.deploy.lock"; n=0
if [ "${GUARD_LOCK_HELD:-0}" != 1 ]; then      # apply.sh already holds the lock when it calls us for an automatic rollback
  until mkdir "$LOCK" 2>/dev/null; do n=$((n+1)); [ $n -gt 60 ] && { say "lock busy >10min, give up"; exit 1; }; sleep 10; done
  trap 'rmdir "$LOCK" 2>/dev/null' EXIT
fi
say "restoring from $B"
[ -f "$B/de_bridge.py" ] && cat "$B/de_bridge.py" > "$T/de_bridge.py"          # in place: keep the bind-mounted inode
[ -d "$B/acl-sidecar" ] && { rm -rf "$T/acl/sidecar"; cp -R "$B/acl-sidecar" "$T/acl/sidecar"; }
[ -d "$B/acl-nginx" ] && { rm -rf "$T/acl/nginx"; cp -R "$B/acl-nginx" "$T/acl/nginx"; }
[ -f "$B/.env" ] && { cp -p "$B/.env" "$T/.env"; chmod 600 "$T/.env"; }
[ -f "$B/start.sh" ] && cp -p "$B/start.sh" "$T/start.sh"
[ -f "$B/fe-index.html" ] && [ -d "$T/fe-dist" ] && cat "$B/fe-index.html" > "$T/fe-dist/index.html"    # widget: previous index.html (added hashed assets stay, unreferenced)
rm -f "$T/compose.guardrails.yml"; rm -rf "$T/guardrails"
$DC build access-gateway >/dev/null 2>&1
$DC up -d --force-recreate access-gateway digital-employee-api de-bridge >/dev/null 2>&1
$DK exec oe-full-proxy-1 sh -c "envsubst '\$OE_HTTPS_PORT' < /etc/nginx/nginx.conf.template > /etc/nginx/nginx.conf && nginx -t && nginx -s reload" 2>&1 | tail -1
sleep 8
c=$(curl -sk -m 15 -o /dev/null -w '%{http_code}' $PUB/login); say "login page HTTP $c"
[ "$c" = 200 ] && say "rollback done" || { say "rollback finished but health check failed ($c)"; exit 1; }
