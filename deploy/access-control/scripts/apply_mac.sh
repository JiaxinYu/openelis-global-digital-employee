#!/usr/bin/env bash
# Apply the access gateway on the Mac mini (public trial site).  Run in ~/astai-trial (or ASTAI_DIR=...), from a copy of deploy/access-control/.
#   bash <path>/deploy/access-control/scripts/apply_mac.sh          (idempotent; backups *.bak-acl-<time>; nothing secret is printed)
set -euo pipefail
export PATH=/Applications/OrbStack.app/Contents/MacOS/xbin:$PATH
export DOCKER_HOST="${DOCKER_HOST:-unix://$HOME/.orbstack/run/docker.sock}"
TARGET="${ASTAI_DIR:-$HOME/astai-trial}"; cd "$TARGET"
ACL_ALLOW_DEMO="${ACL_ALLOW_DEMO:-true}"          # the public trial site IS the demo environment; set false on any real-data environment
BASE_IMAGE="${BASE_IMAGE:-python:3.12-slim}"
SECRET_MODE=dotenv; NGX=oe-full-proxy-1; GW=oe-full-access-gateway-1; NGX_CONF="$TARGET/nginx-full.conf"; SMOKE_BASE="${SMOKE_BASE:-https://127.0.0.1:18443}"
DC="docker-compose --env-file .env -f compose.mac.yml -f compose.acl.yml"
PSQL="docker exec -i oe-full-db.openelis.org-1 psql -X -q -v ON_ERROR_STOP=1 -U admin -d clinlims"
source "$(dirname "${BASH_SOURCE[0]}")/apply_common.sh"
export ACL_ALLOW_DEMO BASE_IMAGE
# preflight: things that must survive untouched
G_BEFORE=$(grep -c 'location /auth/google/' "$NGX_CONF" || true); GS_BEFORE=$(grep -c 'google-auth' compose.mac.yml || true)
docker exec oe-full-db.openelis.org-1 pg_isready -q -U clinlims || { echo "DB container not ready"; exit 1; }
stage_files; ensure_db_role
if [ -f start.sh ] && ! grep -q 'compose.acl.yml' start.sh; then     # launchd's start.sh must bring the sidecar up too, otherwise a reboot leaves nginx without its auth target
  bak start.sh; sed -i.tmp 's|-f compose.mac.yml"|-f compose.mac.yml -f compose.acl.yml"|' start.sh; rm -f start.sh.tmp; grep -q 'compose.acl.yml' start.sh && say "start.sh now uses compose.acl.yml" || say "WARNING: could not patch start.sh C= line - edit it by hand"
fi
patch_nginx; bring_up
G_AFTER=$(grep -c 'location /auth/google/' "$NGX_CONF" || true); GS_AFTER=$(grep -c 'google-auth' compose.mac.yml || true)
[ "$G_BEFORE" = "$G_AFTER" ] && [ "$GS_BEFORE" = "$GS_AFTER" ] && say "kept: location /auth/google/ ($G_AFTER) and google-auth service refs ($GS_AFTER)" || { say "ERROR: google-auth config changed!"; exit 1; }
smoke
say "done. rollback: scripts/rollback_mac.sh ; disable a user: ACL_PSQL=\"docker exec -i oe-full-db.openelis.org-1 psql -X -U admin -d clinlims\" ACL_AUDIT_FILE=\$PWD/logs/acl/acl_audit_v1.jsonl acl/scripts/disable_user.sh <login>"
