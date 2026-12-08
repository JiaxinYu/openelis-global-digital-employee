#!/usr/bin/env bash
# Guardrails + weekly-rating deployment for the Mac mini trial site.   cd ~ && tar xzf deploy-guardrails.tgz && bash deploy-guardrails/apply.sh
# bash 3.2 / BSD userland compatible.  Never prints secrets.  Env: PROFILE=mac|box (default mac)  DRY_RUN=1 (plan + read-only preflight only)
#   ASTAI_DIR (default ~/astai-trial)   GUARD_DEMO_MAX_SUSPEND_SECONDS (default 1800)  GUARD_FAIL_MODE=open|closed  RATING_ENABLED=true|false (default true)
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
for f in digital-employee-app/app/guardrails/engine.py de_bridge.py sidecar/guard_client.py nginx/server.inc migrations/004_guardrails.sql migrations/005_weekly_rating.sql digital-employee-app/app/rating/store.py digital-employee-app/app/api/rating_routes.py frontend/rename_map.tsv; do [ -e "$HERE/payload/$f" ] || { say "STOP: package incomplete ($f)"; exit 1; }; done
( cd "$HERE" && [ -f MANIFEST.sha256 ] && { shasum -a 256 -c MANIFEST.sha256 >/dev/null 2>&1 || sha256sum -c MANIFEST.sha256 >/dev/null 2>&1; } ) || { say "STOP: MANIFEST.sha256 check failed"; exit 1; }
say "preflight OK (compose.m3m4.yml, oe_audit, payload integrity)"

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
  say "PLAN: backup (incl. fe-dist/index.html) -> $BK ; migrate 004 + 005 (weekly rating) ; stage de-app/migrations under $T/guardrails ; replace de_bridge.py in place ; sidecar+nginx include update, build access-gateway ; token into .env (chmod 600) ; recreate containers ; widget assets into $FE (state: $FE_STATE; 'skip' = server side only, widget UI unchanged) ; health checks (incl. rating API) ; install $T/rollback-guardrails.sh"
  say "DRY_RUN complete: nothing modified"; exit 0
fi
exec > >(tee -a "$LOG") 2>&1
cd "$T" || exit 1

# ---- 3. backup
step "backup"; mkdir -p "$BK" "$T/logs"
cp -p de_bridge.py "$BK/de_bridge.py" 2>/dev/null; cp -R acl/sidecar "$BK/acl-sidecar"; cp -R acl/nginx "$BK/acl-nginx"; [ -f .env ] && { cp -p .env "$BK/.env"; chmod 600 "$BK/.env"; }; [ -f start.sh ] && cp -p start.sh "$BK/start.sh"
[ -f "$FE/index.html" ] && cp -p "$FE/index.html" "$BK/fe-index.html"
# rollback script is installed BEFORE any change so a half-applied state can always be reverted
sed -e "s|@TARGET@|$T|" -e "s|@PROFILE@|$PROFILE|" "$HERE/rollback-guardrails.sh.tpl" > "$T/rollback-guardrails.sh"; chmod 755 "$T/rollback-guardrails.sh"
CHANGED=1

# ---- 4. DB migration (additive, idempotent)
step "db-migrate"
for m in 004_guardrails.sql 005_weekly_rating.sql; do
  $D exec -i "$DB" psql -X -q -v ON_ERROR_STOP=1 -U admin -d clinlims < "$HERE/payload/migrations/$m" >/dev/null || rollback "db migration $m"
done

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
