#!/usr/bin/env bash
# Dev helper (box): re-stage sidecar/policy/nginx includes and rebuild+restart the sidecar after editing files in the repo.  Optional env: ACL_ALLOW_DEMO, ACL_MODE ...
set -euo pipefail
source /workspace/acl-env/acl_env.sh
SRC="$(cd "$(dirname "$0")/.." && pwd)"; T=/workspace/trial-site-full
cp -R "$SRC/sidecar/." "$T/acl/sidecar/"; [ -f "$T/compose.m3m4.yml" ] && cp "$SRC/compose/compose.m3m4.yml" "$T/compose.m3m4.yml"; cp "$SRC/nginx/"*.inc "$T/acl/nginx/"; cp "$SRC/compose/compose.acl.yml" "$T/compose.acl.yml"
for kv in "$@"; do k="${kv%%=*}"; v="${kv#*=}"; E=/workspace/trial-site-macmini/isolation/m1m2/box_acl.env
  grep -q "^$k=" "$E" && sed -i "s|^$k=.*|$k=$v|" "$E" || echo "$k=$v" >> "$E"
  M3F=/workspace/trial-site-macmini/isolation/m3m4/box_m3m4.env; [ -f "$M3F" ] && grep -q "^$k=" "$M3F" && sed -i "s|^$k=.*|$k=$v|" "$M3F" || true; done
MOCK="${OE_COMPOSE/sudo docker/sudo env LLM_PROVIDER=mock LLM_MODEL=mock-v1 LLM_HTTPS_PROXY= docker}"
DC="$MOCK --env-file /workspace/trial-site-macmini/isolation/m1m2/box_acl.env -f $T/compose.acl.yml"
M3E=/workspace/trial-site-macmini/isolation/m3m4/box_m3m4.env     # M3/M4 applied on the box: keep the gateway's oe_audit + identity-signing settings
if [ -f "$T/compose.m3m4.yml" ] && [ -f "$M3E" ]; then DC="$MOCK --env-file /workspace/trial-site-macmini/isolation/m1m2/box_acl.env --env-file $M3E -f $T/compose.acl.yml -f $T/compose.m3m4.yml -f $T/compose.m3m4.box.yml"; fi
$DC build access-gateway >/dev/null && $DC up -d --no-deps --force-recreate access-gateway >/dev/null
for i in $(seq 1 30); do [ "$(sudo docker inspect -f '{{.State.Health.Status}}' oe-full-access-gateway-1)" = healthy ] && break; sleep 2; done
sudo docker exec oe-full-proxy-1 sh -c "nginx -s reload" >/dev/null 2>&1 || true
echo "sidecar redeployed: $(sudo docker logs --tail 1 oe-full-access-gateway-1 2>&1)"
