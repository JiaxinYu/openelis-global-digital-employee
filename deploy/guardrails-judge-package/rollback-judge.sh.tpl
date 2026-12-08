#!/bin/bash
# Roll the gray-zone judge package (v1.6.0) back to guardrails v1.5.1: restore the replaced DE app files and compose.guardrails.yml from backups/pre-judge-<ts>/, delete the files the package added,
# remove the GUARD_LLM_JUDGE line (or restore its previous value) from .env, restore/rebuild the DE image, recreate ONLY the DE api, then VERIFY: every restored file sha256 == BASE_v1.5.1.sha256, added files
# gone, version marker gone.  macOS bash 3.2 compatible.   usage: rollback-judge.sh [backup_dir]   (default: newest backups/pre-judge-*)
set -u
PROFILE="${PROFILE:-@PROFILE@}"; T="${ASTAI_DIR:-@TARGET@}"
if [ "$PROFILE" = box ]; then D="${DOCKER:-sudo docker}"; PUB="${PUBLIC_URL:-https://127.0.0.1:18443}"; ISO="${ISO:-/workspace/trial-site-macmini/isolation}"
  BASE_FILE="${BASE_FILE:-compose.full.yml}"; COMPOSE_CMD="${COMPOSE_CMD:-sudo env LLM_PROVIDER=mock LLM_MODEL=mock-v1 LLM_HTTPS_PROXY= docker compose}"; PROJECT_ARGS="${PROJECT_ARGS:--p oe-full}"
  ENV_ARGS="${ENV_ARGS:---env-file $T/.env --env-file $ISO/m1m2/box_acl.env --env-file $ISO/m3m4/box_m3m4.env}"
  COMPOSE_FILES="${COMPOSE_FILES:--f compose.acl.yml -f compose.m3m4.yml -f compose.m3m4.box.yml -f compose.guardrails.yml -f compose.guardrails.box.yml}"; APPREL="guardrails/de-app"
else export PATH=/Applications/OrbStack.app/Contents/MacOS/xbin:$PATH; export DOCKER_HOST="${DOCKER_HOST:-unix://$HOME/.orbstack/run/docker.sock}"
  D="${DOCKER:-docker}"; PUB="${PUBLIC_URL:-https://trial.astai.me}"; BASE_FILE="${BASE_FILE:-compose.mac.yml}"; COMPOSE_CMD="${COMPOSE_CMD:-docker-compose}"; PROJECT_ARGS="${PROJECT_ARGS:-}"
  ENV_ARGS="${ENV_ARGS:---env-file $T/.env}"; COMPOSE_FILES="${COMPOSE_FILES:--f compose.acl.yml -f compose.m3m4.yml -f compose.guardrails.yml}"; APPREL="de-service/app"; fi
APPDIR="$T/$APPREL"; API_CT="${API_CT:-oe-full-digital-employee-api-1}"; HEALTH_TRIES="${HEALTH_TRIES:-40}"; HEALTH_SLEEP="${HEALTH_SLEEP:-3}"
say(){ echo "[rollback-judge] $*"; }
sha(){ if command -v shasum >/dev/null 2>&1; then shasum -a 256 "$1" | cut -d' ' -f1; else sha256sum "$1" | cut -d' ' -f1; fi; }
tgt(){ case "$1" in app/*) echo "$APPDIR/${1#app/}";; *) echo "$T/$1";; esac; }
dc(){ ( cd "$T" && $COMPOSE_CMD $PROJECT_ARGS $ENV_ARGS -f "$BASE_FILE" $COMPOSE_FILES "$@" ); }
cd "$T" || exit 1
B="${1:-$(ls -1d "$T"/backups/pre-judge-* 2>/dev/null | tail -1)}"
[ -n "$B" ] && [ -d "$B/files" ] && [ -f "$B/FILES.list" ] && [ -f "$B/BASE_v1.5.1.sha256" ] || { say "no usable backup dir (backups/pre-judge-*)"; exit 1; }
LOCK="$T/.deploy.lock"; n=0
if [ "${GUARD_LOCK_HELD:-0}" != 1 ]; then
  until mkdir "$LOCK" 2>/dev/null; do n=$((n+1)); [ $n -gt 60 ] && { say "lock busy >10min, give up"; exit 1; }; sleep 10; done
  echo "rollback-judge pid=$$" > "$LOCK/owner" 2>/dev/null; trap 'rm -f "$LOCK/owner"; rmdir "$LOCK" 2>/dev/null' EXIT
fi
say "restoring from $B"
while read -r kind rel; do
  [ -n "$kind" ] || continue
  f="$(tgt "$rel")"
  if [ "$kind" = R ]; then mkdir -p "$(dirname "$f")"; cat "$B/files/$rel" > "$f"; else rm -f "$f"; fi
done < "$B/FILES.list"
find "$APPDIR" -name __pycache__ -type d -prune -exec rm -rf {} + 2>/dev/null
# .env: only the GUARD_LLM_JUDGE line is touched
( umask 077; grep -v '^GUARD_LLM_JUDGE=' "$T/.env" > "$T/.env.rb.$$" 2>/dev/null; [ -f "$B/flag.had" ] && printf 'GUARD_LLM_JUDGE=%s\n' "$(cat "$B/flag.prev")" >> "$T/.env.rb.$$"; cat "$T/.env.rb.$$" > "$T/.env"; rm -f "$T/.env.rb.$$" ); chmod 600 "$T/.env"
rm -f "$T/judge-switch.sh" "$T/.guardrails_judge_version"
# image (mac): put the pre-judge image back under its name (retag, no rebuild); rebuild from the restored tree when the tag is missing
if [ -f "$B/state.json" ] && [ -f "$B/state.json" ]; then
  img="$(sed -n 's/.*"api_image":"\([^"]*\)".*/\1/p' "$B/state.json")"; ts="$(sed -n 's/.*"ts":"\([^"]*\)".*/\1/p' "$B/state.json")"; bd="$(sed -n 's/.*"build_de":\([0-9]\).*/\1/p' "$B/state.json")"
  if [ -n "$img" ] && [ "$bd" = 1 ]; then
    name="${img%%:*}"
    if $D tag "$name:pre-judge-$ts" "$img" 2>/dev/null; then say "image $img <- $name:pre-judge-$ts"; else say "WARN no pre-judge tag: rebuilding the DE image from the restored tree"; dc build digital-employee-migrate digital-employee-api >/dev/null 2>&1; fi
  fi
fi
dc up -d --no-deps --no-build --force-recreate digital-employee-api >/dev/null 2>&1
# ---- verify: back to v1.5.1 (files sha256, added files gone, marker gone, result JSON of v1.5.1 untouched)
bad=0; nchk=0
while read -r sum rel; do
  [ -n "$sum" ] || continue; f="$(tgt "$rel")"; nchk=$((nchk+1))
  if [ -f "$f" ] && [ "$(sha "$f")" = "$sum" ]; then :; else say "VERIFY FAILED: $rel does not match the v1.5.1 sha256"; bad=$((bad+1)); fi
done < "$B/BASE_v1.5.1.sha256"
while read -r kind rel; do [ "$kind" = A ] && { [ -e "$(tgt "$rel")" ] && { say "VERIFY FAILED: added file still present: $rel"; bad=$((bad+1)); }; }; done < "$B/FILES.list"
[ -e "$T/.guardrails_judge_version" ] && { say "VERIFY FAILED: version marker still present"; bad=$((bad+1)); }
grep -q '^GUARD_LLM_JUDGE=' "$T/.env" && [ ! -f "$B/flag.had" ] && { say "VERIFY FAILED: GUARD_LLM_JUDGE still in .env"; bad=$((bad+1)); }
if [ -f "$T/logs/guardrails_result.json" ]; then grep -q '"version":"1.5.1"' "$T/logs/guardrails_result.json" && say "logs/guardrails_result.json still reports guardrails 1.5.1" || say "WARN logs/guardrails_result.json does not report 1.5.1 (not written by this package; informational)"; fi
if [ $bad -ne 0 ]; then say "VERIFICATION FAILED ($bad problem(s))"; exit 1; fi
say "verified: $nchk replaced file(s) sha256-identical to v1.5.1, added files removed, marker removed -> guardrails v1.5.1 state"
i=0; while [ $i -lt "$HEALTH_TRIES" ]; do [ "$($D inspect -f '{{.State.Health.Status}}' "$API_CT" 2>/dev/null)" = healthy ] && break; i=$((i+1)); sleep "$HEALTH_SLEEP"; done
c=$(curl -sk -m 15 -o /dev/null -w '%{http_code}' "$PUB/login"); say "login page HTTP $c"
[ "$c" = 200 ] && say "rollback done" || { say "rollback finished but health check failed ($c)"; exit 1; }
