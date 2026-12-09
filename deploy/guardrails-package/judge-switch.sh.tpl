#!/bin/bash
# Switch the gray-zone LLM judge on/off (installed by deploy-guardrails apply.sh; changes ONLY the GUARD_LLM_JUDGE line of .env and recreates the DE api container; no code is touched).  macOS bash 3.2 compatible.
# Since v1.6.1 the judge is ON by default after a deployment; it only acts when LLM_PROVIDER=azure_openai (active=true).  Judge failures (Azure content filter 400, 429, timeout) fall back to the rule result.
#   /bin/bash ~/astai-trial/judge-switch.sh on | off | status
set -u
PROFILE="${PROFILE:-@PROFILE@}"; T="${ASTAI_DIR:-@TARGET@}"
if [ "$PROFILE" = box ]; then D="${DOCKER:-sudo docker}"; PUB="${PUBLIC_URL:-https://127.0.0.1:18443}"; ISO="${ISO:-/workspace/trial-site-macmini/isolation}"
  BASE_FILE="${BASE_FILE:-compose.full.yml}"; COMPOSE_CMD="${COMPOSE_CMD:-sudo env LLM_PROVIDER=mock LLM_MODEL=mock-v1 LLM_HTTPS_PROXY= docker compose}"; PROJECT_ARGS="${PROJECT_ARGS:--p oe-full}"
  ENV_ARGS="${ENV_ARGS:---env-file $T/.env --env-file $ISO/m1m2/box_acl.env --env-file $ISO/m3m4/box_m3m4.env}"
  COMPOSE_FILES="${COMPOSE_FILES:--f compose.acl.yml -f compose.m3m4.yml -f compose.m3m4.box.yml -f compose.guardrails.yml -f compose.guardrails.box.yml}"
else export PATH=/Applications/OrbStack.app/Contents/MacOS/xbin:$PATH; export DOCKER_HOST="${DOCKER_HOST:-unix://$HOME/.orbstack/run/docker.sock}"
  D="${DOCKER:-docker}"; PUB="${PUBLIC_URL:-https://trial.astai.me}"; BASE_FILE="${BASE_FILE:-compose.mac.yml}"; COMPOSE_CMD="${COMPOSE_CMD:-docker-compose}"; PROJECT_ARGS="${PROJECT_ARGS:-}"
  ENV_ARGS="${ENV_ARGS:---env-file $T/.env}"; COMPOSE_FILES="${COMPOSE_FILES:--f compose.acl.yml -f compose.m3m4.yml -f compose.guardrails.yml}"; fi
API_CT="${API_CT:-oe-full-digital-employee-api-1}"; HEALTH_TRIES="${HEALTH_TRIES:-40}"; HEALTH_SLEEP="${HEALTH_SLEEP:-3}"
say(){ echo "[judge-switch] $*"; }
usage(){ echo "usage: judge-switch.sh on | off | status" >&2; exit 2; }
[ $# -eq 1 ] || usage
cur_flag(){ v="$(sed -n 's/^GUARD_LLM_JUDGE=//p' "$T/.env" 2>/dev/null | tail -1 | tr -d '[:space:]')"; case "$v" in 1|true|on) echo 1;; *) echo 0;; esac; }
live(){ $D exec "$API_CT" python -c "import os,json,urllib.request as u;r=u.Request('http://127.0.0.1:8000/internal/guard/status?login=health_probe',headers={'X-Guard-Token':os.environ['GUARD_STATUS_TOKEN']});d=json.loads(u.urlopen(r,timeout=5).read())['judge'];print('enabled=%s active=%s' % (str(d['enabled']).lower(), str(d['active']).lower()))" 2>/dev/null; }
[ -f "$T/compose.guardrails.yml" ] || { say "guardrails is not installed (no $T/compose.guardrails.yml)"; exit 1; }
case "$1" in
  status) say ".env GUARD_LLM_JUDGE=$(cur_flag) ; live: $(live)"; exit 0 ;;
  on) WANT=1 ;; off) WANT=0 ;; *) usage ;;
esac
set_flag(){ ( umask 077; grep -v '^GUARD_LLM_JUDGE=' "$T/.env" > "$T/.env.judge.$$" 2>/dev/null; printf 'GUARD_LLM_JUDGE=%s\n' "$1" >> "$T/.env.judge.$$"; cat "$T/.env.judge.$$" > "$T/.env"; rm -f "$T/.env.judge.$$" ); chmod 600 "$T/.env"; }
restart(){ ( cd "$T" && $COMPOSE_CMD $PROJECT_ARGS $ENV_ARGS -f "$BASE_FILE" $COMPOSE_FILES up -d --no-deps --no-build --force-recreate digital-employee-api >/dev/null 2>&1 ); }
check(){ i=0; while [ $i -lt "$HEALTH_TRIES" ]; do [ "$($D inspect -f '{{.State.Health.Status}}' "$API_CT" 2>/dev/null)" = healthy ] && break; i=$((i+1)); sleep "$HEALTH_SLEEP"; done
  [ "$i" -lt "$HEALTH_TRIES" ] || return 1
  case "$1:$(live)" in 1:enabled=true*|0:enabled=false*) return 0;; *) return 1;; esac; }
LOCK="$T/.deploy.lock"; n=0
until mkdir "$LOCK" 2>/dev/null; do n=$((n+1)); [ $n -gt 60 ] && { say "deploy lock busy for 10 min - giving up"; exit 1; }; sleep 10; done
echo "judge-switch pid=$$" > "$LOCK/owner" 2>/dev/null; trap 'rm -f "$LOCK/owner"; rmdir "$LOCK" 2>/dev/null' EXIT
prev="$(cur_flag)"
if [ "$prev" = "$WANT" ] && [ "${FORCE:-0}" != 1 ]; then say "flag already $WANT (live: $(live)); nothing to do (FORCE=1 recreates the container anyway)"; exit 0; fi
set_flag "$WANT"
if restart && check "$WANT"; then say "judge $1: OK (live: $(live))"; [ "$WANT" = 1 ] && say "note: the judge only runs when LLM_PROVIDER=azure_openai in the DE container (live: see 'active=' above)"; exit 0; fi
say "FAILED: restoring GUARD_LLM_JUDGE=$prev"; set_flag "$prev"; restart; exit 1
