#!/usr/bin/env bash
# Emergency guard administration from the host (installed by deploy-guardrails apply.sh; no OE login needed).
#   bash ~/astai-trial/guard-admin.sh unsuspend <user>     lift the current suspension (strike count kept)
#   bash ~/astai-trial/guard-admin.sh reset <user>         lift the suspension AND zero the strike count
#   bash ~/astai-trial/guard-admin.sh unsuspend-demo       lift + zero every DEMO login
#   bash ~/astai-trial/guard-admin.sh status               list every account that has strikes / suspensions
# It runs the guardrails store inside the Digital Employee api container (python -m app.guardrails.cli): the database is changed directly and a hash-chained
# guard_event (actor "cli:<host user>") + the oe_audit mirror are written, exactly like the admin API.  User names are matched ignoring case.  bash 3.2 compatible.
set -u
PROFILE="${PROFILE:-@PROFILE@}"; T="${ASTAI_DIR:-@TARGET@}"
if [ "$PROFILE" = box ]; then D="sudo docker"; DC="${OE_COMPOSE:-docker compose} --env-file .env -f compose.acl.yml -f compose.m3m4.yml -f compose.guardrails.yml"
else export PATH=/Applications/OrbStack.app/Contents/MacOS/xbin:$PATH; export DOCKER_HOST="${DOCKER_HOST:-unix://$HOME/.orbstack/run/docker.sock}"; D=docker
  DC="docker-compose --env-file .env -f compose.mac.yml -f compose.acl.yml -f compose.m3m4.yml -f compose.guardrails.yml"; fi
usage(){ echo "usage: guard-admin.sh unsuspend <user> | reset <user> | unsuspend-demo | status" >&2; exit 2; }
cmd="${1:-}"
case "$cmd" in
  unsuspend|reset) [ $# -eq 2 ] || usage; case "$2" in ""|*[!A-Za-z0-9_.@-]*) echo "invalid user name" >&2; usage;; esac; [ ${#2} -le 128 ] || usage ;;
  unsuspend-demo|status) [ $# -eq 1 ] || usage ;;
  *) usage ;;
esac
ACTOR="$(id -un 2>/dev/null | tr -cd 'A-Za-z0-9_.@-')"; [ -n "$ACTOR" ] || ACTOR=host
mkdir -p "$T/logs" 2>/dev/null; echo "$(date +%Y-%m-%dT%H:%M:%S%z) actor=$ACTOR cmd=$*" >> "$T/logs/guard_admin_cli.log" 2>/dev/null
CT=oe-full-digital-employee-api-1
if [ "$($D inspect -f '{{.State.Running}}' "$CT" 2>/dev/null)" = true ]; then
  $D exec -i -e GUARD_CLI_ACTOR="$ACTOR" "$CT" python -m app.guardrails.cli "$@"
else
  echo "[guard-admin] $CT is not running: using a one-off container" >&2
  cd "$T" || exit 1
  $DC run --rm --no-deps -T -e GUARD_CLI_ACTOR="$ACTOR" digital-employee-api python -m app.guardrails.cli "$@"
fi
