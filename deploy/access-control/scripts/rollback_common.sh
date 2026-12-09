#!/usr/bin/env bash
# Shared rollback: restore nginx template (IN PLACE), start.sh, drop the sidecar, recreate proxy without the acl mount, re-render + reload nginx.
# Leaves the DB role oe_acl_ro, files under acl/, logs/acl (audit evidence) and .env untouched unless --purge is given.
set -euo pipefail
say(){ echo "[acl-rollback] $*"; }
latest(){ ls -1t "$1".bak-acl-* 2>/dev/null | head -1; }
restore_inplace(){ local f="$1" b; b="$(latest "$f")"; [ -n "$b" ] || { say "no backup for $f (skipped)"; return 0; }; cat "$b" > "$f"; say "restored $f from $b"; }
do_rollback(){
  restore_inplace "$NGX_CONF"
  [ -n "${START_SH:-}" ] && restore_inplace "$START_SH"
  python3 "$SRC/scripts/patch_nginx.py" remove "$NGX_CONF" >/dev/null 2>&1 || true      # also strips markers if the backup was itself patched
  $DC_ACL stop access-gateway >/dev/null 2>&1 || true; $DC_ACL rm -f access-gateway >/dev/null 2>&1 || true
  $DC_BASE up -d --no-deps proxy
  sleep 3; docker exec "$NGX" sh -c "envsubst '\$OE_HTTPS_PORT' < /etc/nginx/nginx.conf.template > /etc/nginx/nginx.conf && nginx -t && nginx -s reload" 2>&1 | tail -1
  if [ "${1:-}" = "--purge" ]; then rm -f "$TARGET/compose.acl.yml"; rm -rf "$TARGET/acl"; $PSQL -c "DROP OWNED BY oe_acl_ro; DROP ROLE IF EXISTS oe_acl_ro;" >/dev/null 2>&1 && say "role dropped"; fi
  c=$(curl -sk -m 15 -o /dev/null -w '%{http_code}' "$SMOKE_BASE/api/OpenELIS-Global/rest/menu" -H 'Authorization: Basic eDp4' || true)
  say "after rollback: Basic-auth probe returns $c (401 = OE's own behaviour; 403 would mean the gateway is still active)"
}
