#!/usr/bin/env bash
# Roll the box test environment back (source /workspace/acl-env/acl_env.sh first).  usage: rollback_box.sh [--purge]
set -euo pipefail
: "${OE_COMPOSE:?source /workspace/acl-env/acl_env.sh first}"
TARGET=/workspace/trial-site-full; SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"; NGX=oe-full-proxy-1; NGX_CONF="$TARGET/nginx-full.conf"; START_SH=""; SMOKE_BASE="${OE_BASE:-https://127.0.0.1:18443}"
MOCK="${OE_COMPOSE/sudo docker/sudo env LLM_PROVIDER=mock LLM_MODEL=mock-v1 LLM_HTTPS_PROXY= docker}"
DC_BASE="$MOCK"; DC_ACL="$MOCK --env-file /workspace/trial-site-macmini/isolation/m1m2/box_acl.env -f $TARGET/compose.acl.yml"
PSQL="psql -X -q"; docker(){ sudo docker "$@"; }
source "$(dirname "${BASH_SOURCE[0]}")/rollback_common.sh"; do_rollback "${1:-}"
