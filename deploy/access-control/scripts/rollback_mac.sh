#!/usr/bin/env bash
# Roll the Mac back to the pre-ACL state (uses the newest *.bak-acl-* backups).  usage: rollback_mac.sh [--purge]
set -euo pipefail
export PATH=/Applications/OrbStack.app/Contents/MacOS/xbin:$PATH; export DOCKER_HOST="${DOCKER_HOST:-unix://$HOME/.orbstack/run/docker.sock}"
TARGET="${ASTAI_DIR:-$HOME/astai-trial}"; cd "$TARGET"; SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
NGX=oe-full-proxy-1; NGX_CONF="$TARGET/nginx-full.conf"; START_SH="$TARGET/start.sh"; SMOKE_BASE=https://127.0.0.1:18443
DC_BASE="docker-compose --env-file .env -f compose.mac.yml"; DC_ACL="$DC_BASE -f compose.acl.yml"
PSQL="docker exec -i oe-full-db.openelis.org-1 psql -X -q -U admin -d clinlims"
source "$(dirname "${BASH_SOURCE[0]}")/rollback_common.sh"; do_rollback "${1:-}"
