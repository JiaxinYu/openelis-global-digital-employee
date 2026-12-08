#!/usr/bin/env bash
# Roll back the guardrails deployment to the state captured in the backup dir (installed by apply.sh).  bash 3.2 compatible.
# usage: rollback-guardrails.sh [backup_dir]      (default: the newest ~/astai-trial/backups/guardrails-*)
# Restores: de_bridge.py, access-gateway sidecar + nginx includes, .env, start.sh, fe-dist/index.html (widget back to the previous build), removes the guardrails/rating overlay (DE api falls back to its image code), removes guard-admin.sh, and removes the test accounts acl_guard_t1/t2 (+ their credential lines) that this deployment created.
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
rm -f "$T/compose.guardrails.yml" "$T/guard-admin.sh"; rm -rf "$T/guardrails"
# test accounts acl_guard_t1/t2 created by THIS deployment (marker files in the backup dir) and the credential lines it appended.  ROLLBACK_GUARD_ACCOUNTS=all removes both accounts + lines regardless.
CREDS="$T/secrets/acl_test_accounts.creds"; PSQLC="$DK exec -i oe-full-db.openelis.org-1 psql -X -q -t -A -v ON_ERROR_STOP=1 -U admin -d clinlims"
MARK="$T/.guard_test_accounts"
GA="$(sed -n 's/^acct://p' "$MARK" 2>/dev/null)"; GL="$(sed -n 's/^cred://p' "$MARK" 2>/dev/null)"
[ "${ROLLBACK_GUARD_ACCOUNTS:-}" = all ] && { GA="acl_guard_t1 acl_guard_t2"; GL="acl_guard_t1 acl_guard_t2"; }
for lg in $GA; do case "$lg" in acl_guard_t1|acl_guard_t2) ;; *) continue;; esac
  if [ -f "$B/remove_account.sql.tpl" ]; then t="$(cat "$B/remove_account.sql.tpl")"; t="${t//@LOGIN@/$lg}"; printf '%s\n' "$t" | $PSQLC >/dev/null 2>&1 && say "test account $lg removed (or disabled if it has history)" || say "WARN could not remove test account $lg"; fi
done
[ -n "$GA" ] && [ ! -f "$B/remove_account.sql.tpl" ] && say "WARN no remove_account.sql.tpl in $B: test accounts kept"
for lg in $GL; do case "$lg" in acl_guard_t1|acl_guard_t2) ;; *) continue;; esac
  if [ -f "$CREDS" ]; then grep -v "^$lg=" "$CREDS" > "$CREDS.tmp$$"; cat "$CREDS.tmp$$" > "$CREDS"; rm -f "$CREDS.tmp$$"; chmod 600 "$CREDS"; say "credential line for $lg removed"; fi
done
[ -n "$GA$GL" ] && rm -f "$MARK"
$DC build access-gateway >/dev/null 2>&1
$DC up -d --force-recreate access-gateway digital-employee-api de-bridge >/dev/null 2>&1
$DK exec oe-full-proxy-1 sh -c "envsubst '\$OE_HTTPS_PORT' < /etc/nginx/nginx.conf.template > /etc/nginx/nginx.conf && nginx -t && nginx -s reload" 2>&1 | tail -1
sleep 8
c=$(curl -sk -m 15 -o /dev/null -w '%{http_code}' $PUB/login); say "login page HTTP $c"
[ "$c" = 200 ] && say "rollback done" || { say "rollback finished but health check failed ($c)"; exit 1; }
