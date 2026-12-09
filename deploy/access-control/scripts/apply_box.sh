#!/usr/bin/env bash
# Apply the access gateway to the box test environment (compose project oe-full under /workspace/trial-site-full).
# Needs:  source /workspace/acl-env/acl_env.sh   (exports PG*, OE_BASE, OE_COMPOSE - no values are printed)
set -euo pipefail
: "${OE_COMPOSE:?source /workspace/acl-env/acl_env.sh first}"
TARGET=/workspace/trial-site-full
ISO=/workspace/trial-site-macmini/isolation/m1m2
ACL_ENVFILE="$ISO/box_acl.env"
ACL_ALLOW_DEMO="${ACL_ALLOW_DEMO:-true}"; ACL_DEMO_LOGINS="${ACL_DEMO_LOGINS:-astai2026,acl_demo}"; export ACL_DEMO_LOGINS
BASE_IMAGE="${BASE_IMAGE:-openelis-global-digital-employee-digital-employee-api:latest}"   # box is offline: reuse an image that already has httpx+psycopg
MOCK="${OE_COMPOSE/sudo docker/sudo env LLM_PROVIDER=mock LLM_MODEL=mock-v1 LLM_HTTPS_PROXY= docker}"   # keep the DE api on the mock LLM (no external calls)
SECRET_MODE=envfile; NGX=oe-full-proxy-1; GW=oe-full-access-gateway-1; NGX_CONF="$TARGET/nginx-full.conf"; SMOKE_BASE="${OE_BASE:-https://127.0.0.1:18443}"
# smoke login uses the synthetic acl_demo account (never the real DEMO creds file)
ACL_SMOKE_LOGIN=acl_demo; ACL_SMOKE_PASSWORD="$(sed -n 's/^acl_demo=//p' "$ISO/test_accounts.creds")"; ACL_SMOKE_CREDS=/nonexistent; export ACL_SMOKE_LOGIN ACL_SMOKE_PASSWORD ACL_SMOKE_CREDS
source "$(dirname "${BASH_SOURCE[0]}")/apply_common.sh"
docker(){ sudo docker "$@"; }
DC="${MOCK} --env-file $ACL_ENVFILE -f $TARGET/compose.acl.yml"
PSQL="psql -X -q -v ON_ERROR_STOP=1"
stage_files; ensure_db_role
# the compose override must come AFTER compose.full.yml: OE_COMPOSE already ends with "-f .../compose.full.yml"
DC="${MOCK} --env-file $ACL_ENVFILE -f $TARGET/compose.acl.yml"
export ACL_ALLOW_DEMO BASE_IMAGE
patch_nginx; bring_up; smoke
