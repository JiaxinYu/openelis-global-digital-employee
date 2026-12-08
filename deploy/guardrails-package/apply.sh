#!/usr/bin/env bash
# Guardrails deployment for the Mac mini trial site.   cd ~ && tar xzf deploy-guardrails.tgz && bash deploy-guardrails/apply.sh
# bash 3.2 / BSD userland compatible.  Never prints secrets.  Env: PROFILE=mac|box (default mac)  DRY_RUN=1 (plan + read-only preflight only)
#   ASTAI_DIR (default ~/astai-trial)   GUARD_DEMO_MAX_SUSPEND_SECONDS (default 1800)  GUARD_FAIL_MODE=open|closed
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
  printf '{"time":"%s","version":"%s","status":"%s","message":"%s","steps":"%s","backup":"%s"}\n' "$(date +%Y-%m-%dT%H:%M:%S%z)" "$(cat "$HERE/VERSION" 2>/dev/null)" "$1" "$2" "$STEPS" "$BK" > "$RES"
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
for f in compose.m3m4.yml; do [ -f "$T/$f" ] || { say "STOP: $T/$f missing - apply M3/M4 first"; exit 1; }; done
[ -d "$T/acl/sidecar" ] || { say "STOP: $T/acl/sidecar missing - M1/M2 gateway not installed"; exit 1; }
$D exec "$DB" psql -X -q -t -A -U admin -d postgres -c "select 1 from pg_database where datname='oe_audit'" 2>/dev/null | grep -q 1 || { say "STOP: database oe_audit missing - apply M4 first"; exit 1; }
for f in digital-employee-app/app/guardrails/engine.py de_bridge.py sidecar/guard_client.py nginx/server.inc migrations/004_guardrails.sql; do [ -e "$HERE/payload/$f" ] || { say "STOP: package incomplete ($f)"; exit 1; }; done
( cd "$HERE" && [ -f MANIFEST.sha256 ] && { shasum -a 256 -c MANIFEST.sha256 >/dev/null 2>&1 || sha256sum -c MANIFEST.sha256 >/dev/null 2>&1; } ) || { say "STOP: MANIFEST.sha256 check failed"; exit 1; }
say "preflight OK (compose.m3m4.yml, oe_audit, payload integrity)"

if [ "$DRY_RUN" = 1 ]; then
  say "PLAN: backup -> $BK ; migrate 004 ; stage de-app/migrations under $T/guardrails ; replace de_bridge.py in place ; sidecar+nginx include update, build access-gateway ; token into .env (chmod 600) ; recreate containers ; health checks ; install $T/rollback-guardrails.sh"
  say "DRY_RUN complete: nothing modified"; exit 0
fi
exec > >(tee -a "$LOG") 2>&1
cd "$T" || exit 1

# ---- 3. backup
step "backup"; mkdir -p "$BK" "$T/logs"
cp -p de_bridge.py "$BK/de_bridge.py" 2>/dev/null; cp -R acl/sidecar "$BK/acl-sidecar"; cp -R acl/nginx "$BK/acl-nginx"; [ -f .env ] && { cp -p .env "$BK/.env"; chmod 600 "$BK/.env"; }; [ -f start.sh ] && cp -p start.sh "$BK/start.sh"
# rollback script is installed BEFORE any change so a half-applied state can always be reverted
sed "s|@TARGET@|$T|" "$HERE/rollback-guardrails.sh.tpl" > "$T/rollback-guardrails.sh"; chmod 755 "$T/rollback-guardrails.sh"
CHANGED=1

# ---- 4. DB migration (additive, idempotent)
step "db-migrate"
$D exec -i "$DB" psql -X -q -v ON_ERROR_STOP=1 -U admin -d clinlims < "$HERE/payload/migrations/004_guardrails.sql" >/dev/null || rollback "db migration"

# ---- 5. secrets (token generated with openssl, stored chmod 600, never printed)
step "token"
if ! grep -q '^GUARD_STATUS_TOKEN=' .env 2>/dev/null; then ( umask 077; printf 'GUARD_STATUS_TOKEN=%s\n' "$(openssl rand -hex 24)" >> .env ); fi
chmod 600 .env
for kv in "GUARD_DEMO_MAX_SUSPEND_SECONDS=${GUARD_DEMO_MAX_SUSPEND_SECONDS:-1800}" "GUARD_FAIL_MODE=${GUARD_FAIL_MODE:-open}"; do k="${kv%%=*}"; grep -q "^$k=" .env || printf '%s\n' "$kv" >> .env; done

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
if [ -f start.sh ] && ! grep -q 'compose.guardrails.yml' start.sh; then sed -i.tmp 's|-f compose.m3m4.yml|-f compose.m3m4.yml -f compose.guardrails.yml|' start.sh; rm -f start.sh.tmp; fi
DC="$DC -f compose.guardrails.yml"

# ---- 7. build + recreate
step "build-recreate"
$DC build access-gateway >/dev/null 2>&1 || rollback "build access-gateway"
$DC up -d --force-recreate access-gateway digital-employee-api de-bridge >/dev/null 2>&1 || rollback "compose up"
docker exec oe-full-proxy-1 sh -c "envsubst '\$OE_HTTPS_PORT' < /etc/nginx/nginx.conf.template > /etc/nginx/nginx.conf && nginx -t && nginx -s reload" >/dev/null 2>&1 || rollback "nginx reload"

# ---- 8. health checks
step "health"
ok=0; i=0
while [ $i -lt 40 ]; do
  bad=0; for c in oe-full-access-gateway-1 oe-full-digital-employee-api-1 oe-full-de-bridge-1; do
    s=$(docker inspect -f '{{.State.Health.Status}}' "$c" 2>/dev/null); [ "$s" = healthy ] || bad=1; done
  [ $bad = 0 ] && { ok=1; break; }; i=$((i+1)); sleep 3
done
[ $ok = 1 ] || rollback "containers not healthy"
c=$(curl -sk -m 20 -o /dev/null -w '%{http_code}' "$PUB/login"); [ "$c" = 200 ] || rollback "public URL HTTP $c"
# guard endpoint (machine token endpoint inside the DE container; token never printed)
g=$(docker exec oe-full-digital-employee-api-1 python -c "import os,urllib.request as u;r=u.Request('http://127.0.0.1:8000/internal/guard/status?login=health_probe',headers={'X-Guard-Token':os.environ['GUARD_STATUS_TOKEN']});print(u.urlopen(r,timeout=5).status)" 2>/dev/null)
[ "$g" = 200 ] || rollback "guard status endpoint ($g)"
bc=$(curl -sk -m 15 -o /dev/null -w '%{http_code}' "$PUB/api/OpenELIS-Global/rest/digital-employee/admin/guard/alerts")   # unauthenticated: must be refused, not 5xx
case "$bc" in 401|403) : ;; *) rollback "admin guard path answered $bc without auth" ;; esac
step "done"; STATUS=ok; write_result ok "applied"
say "OK. result: $RES ; rollback: bash $T/rollback-guardrails.sh"
