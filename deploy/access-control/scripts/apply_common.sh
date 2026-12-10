#!/usr/bin/env bash
# Shared apply logic (sourced by apply_box.sh / apply_mac.sh).  Idempotent.  Never prints secrets.
# Expects: TARGET, DC (compose command), PSQL (psql into clinlims as superuser), SECRET_MODE (envfile|dotenv), NGX (nginx container),
#          NGX_CONF (path of nginx template under TARGET), BASE_IMAGE, ACL_ALLOW_DEMO, SMOKE_BASE
set -euo pipefail
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TS="$(date +%Y%m%d-%H%M%S)"
say(){ echo "[acl-apply] $*"; }

# T33-SAST-03: one `data-urlencode = "name=value"` line of a curl config read from stdin (-K -); backslash and double quote escaped, CR/LF removed
_curl_cfg_field(){ local v="${2//\\/\\\\}"; v="${v//\"/\\\"}"; v="${v//$'\n'/}"; v="${v//$'\r'/}"; printf 'data-urlencode = "%s=%s"\n' "$1" "$v"; }

bak(){ [ -f "$1" ] && cp -p "$1" "$1.bak-acl-$TS" && say "backup: $1.bak-acl-$TS"; return 0; }

stage_files(){
  mkdir -p "$TARGET/acl/sidecar" "$TARGET/acl/nginx" "$TARGET/logs/acl"
  chmod 0777 "$TARGET/logs/acl"            # sidecar (uid 10001) and the host scripts both append to the audit file
  [ -f "$TARGET/compose.acl.yml" ] && bak "$TARGET/compose.acl.yml"
  cp "$SRC/compose/compose.acl.yml" "$TARGET/compose.acl.yml"
  rm -rf "$TARGET/acl/sidecar/policy"
  cp -R "$SRC/sidecar/." "$TARGET/acl/sidecar/"
  cp "$SRC/nginx/server.inc" "$SRC/nginx/auth_request.inc" "$TARGET/acl/nginx/"
  mkdir -p "$TARGET/acl/scripts"; cp "$SRC/scripts/"*.sh "$SRC/scripts/"*.py "$TARGET/acl/scripts/" 2>/dev/null || true
  cp "$SRC/sidecar/audit.py" "$TARGET/acl/scripts/audit.py"
  say "files staged under $TARGET/acl (policy: acl/sidecar/policy/*.conf)"
}

ensure_db_role(){
  local pwfile="$TARGET/acl/.ro_pw"      # kept only to make re-runs idempotent; chmod 600
  if [ ! -s "$pwfile" ]; then ( umask 077; openssl rand -hex 24 > "$pwfile" ); fi
  chmod 600 "$pwfile"
  local pw; pw="$(cat "$pwfile")"
  { printf "\\\\set pw '%s'\n" "$pw"; cat "$SRC/sql/01_roles.sql.tpl"; } | $PSQL >/dev/null
  say "DB role oe_acl_ro ensured (password generated with openssl rand, stored chmod 600)"
  if [ "$SECRET_MODE" = dotenv ]; then
    bak "$TARGET/.env"
    setenv(){ if grep -q "^$1=" "$TARGET/.env"; then sed -i.tmp "/^$1=/d" "$TARGET/.env"; rm -f "$TARGET/.env.tmp"; fi; ( umask 077; printf '%s=%s\n' "$1" "$2" >> "$TARGET/.env" ); }
    setenv OE_ACL_RO_PASSWORD "$pw"
    grep -q '^ACL_ALLOW_DEMO=' "$TARGET/.env" || setenv ACL_ALLOW_DEMO "$ACL_ALLOW_DEMO"      # operator's existing choice wins
    grep -q '^ACL_DEMO_LOGINS=' "$TARGET/.env" || setenv ACL_DEMO_LOGINS "${ACL_DEMO_LOGINS:-astai2026}"
    chmod 600 "$TARGET/.env"
    say "OE_ACL_RO_PASSWORD / ACL_ALLOW_DEMO / ACL_DEMO_LOGINS written to .env (chmod 600; values not printed)"
  else
    ( umask 077; { printf 'OE_ACL_RO_PASSWORD=%s\n' "$pw"; printf 'ACL_ALLOW_DEMO=%s\n' "$ACL_ALLOW_DEMO"; printf 'ACL_BASE_IMAGE=%s\n' "$BASE_IMAGE"; printf 'ACL_DEMO_LOGINS=%s\n' "${ACL_DEMO_LOGINS:-astai2026}"; } > "$ACL_ENVFILE" )
    chmod 600 "$ACL_ENVFILE"; say "secrets env file: $ACL_ENVFILE"
  fi
}

patch_nginx(){
  bak "$NGX_CONF"
  python3 "$SRC/scripts/patch_nginx.py" apply "$NGX_CONF"
}

bring_up(){
  say "build + up access-gateway, recreate proxy (new volume)"
  $DC build access-gateway >/dev/null
  $DC up -d --no-deps access-gateway
  for i in $(seq 1 30); do [ "$(docker inspect -f '{{.State.Health.Status}}' "$GW" 2>/dev/null)" = healthy ] && break; sleep 2; done
  [ "$(docker inspect -f '{{.State.Health.Status}}' "$GW")" = healthy ] || { say "access-gateway NOT healthy: $(docker logs --tail 5 "$GW" 2>&1 | tail -3)"; exit 1; }
  $DC up -d --no-deps proxy
  sleep 3; reload_nginx
}

reload_nginx(){
  docker exec "$NGX" sh -c "envsubst '\$OE_HTTPS_PORT' < /etc/nginx/nginx.conf.template > /etc/nginx/nginx.conf && nginx -t && nginx -s reload" 2>&1 | tail -2
}

smoke(){
  say "smoke tests against $SMOKE_BASE"
  local fail=0 c
  chk(){ c=$(curl -sk -m 15 -o /dev/null -w '%{http_code}' "${@:2}"); if [ "$c" = "$1" ]; then say "  PASS ($c) ${*: -1}"; else say "  FAIL got $c want $1: ${*: -1}"; fail=1; fi; }
  chk 200 "$SMOKE_BASE/login"
  chk 200 "$SMOKE_BASE/api/OpenELIS-Global/session"
  chk 403 "$SMOKE_BASE/api/OpenELIS-Global/fhir/Patient"
  chk 403 -H 'Authorization: Basic eDp4' "$SMOKE_BASE/api/OpenELIS-Global/rest/menu"
  # optional logged-in check (DEMO): ACL_SMOKE_LOGIN / ACL_SMOKE_PASSWORD from the environment, or a creds file "login=pw" / "username=..\npassword=.."
  local L="${ACL_SMOKE_LOGIN:-}" P="${ACL_SMOKE_PASSWORD:-}" f
  if [ -z "$L" ]; then for f in "${ACL_SMOKE_CREDS:-$TARGET/.creds_demo}"; do
      [ -r "$f" ] || continue
      if grep -q '^username=' "$f"; then L=$(sed -n 's/^username=//p' "$f"|head -1); P=$(sed -n 's/^password=//p' "$f"|head -1)
      else L=$(head -1 "$f"|cut -d= -f1); P=$(head -1 "$f"|cut -d= -f2-); fi; done; fi
  if [ -n "$L" ] && [ -n "$P" ]; then
    local jar; jar=$(mktemp); chmod 600 "$jar"
    # T33-SAST-03: the password goes to curl on stdin (-K -), never as an argument (argv is world-readable in /proc and `ps`)
    c=$({ _curl_cfg_field loginName "$L"; _curl_cfg_field password "$P"; } | curl -sk -m 20 -K - -c "$jar" -o /dev/null -w '%{http_code}' "$SMOKE_BASE/api/OpenELIS-Global/ValidateLogin?apiCall=true")
    if [ "$c" = 200 ]; then say "  PASS (200) login as demo user"; chk 200 -b "$jar" "$SMOKE_BASE/api/OpenELIS-Global/session"; chk 200 -b "$jar" "$SMOKE_BASE/api/OpenELIS-Global/rest/menu"; chk 200 -b "$jar" "$SMOKE_BASE/"
    else say "  WARN demo login returned $c (skipped logged-in checks)"; fi
    rm -f "$jar"
  else say "  (no demo credentials supplied: logged-in smoke checks skipped)"; fi
  [ $fail = 0 ] && say "SMOKE OK" || { say "SMOKE FAILED - run rollback"; return 1; }
}
