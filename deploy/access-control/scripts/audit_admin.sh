#!/usr/bin/env bash
# audit_admin.sh — run the oe_audit tools without ever putting a password on a command line.
#   audit_admin.sh verify                         re-compute the whole hash chain (role oe_audit_reader)       exit 0 = intact
#   audit_admin.sh export [--from ISO] [--to ISO] [--login L] [--patient-id N] [--format jsonl|csv] [--out FILE] [--limit N]
#                                                 (role oe_audit_reader; reading is itself written to the audit trail; --out = file on THIS host, chmod 600, ePHI!)
#   audit_admin.sh retention [--years N] [--purge --confirm PURGE-CONFIRMED]   (role oe_audit_owner; DEFAULT = DRY RUN; never deletes < 6 years)
#   audit_admin.sh backup [--encrypt-pass-file F] pg_dump of oe_audit -> backups/oe_audit-<ts>.dump (chmod 600; AES-256 encrypted when a pass file is given)
# Environment: ASTAI_DIR (default: two levels above this script), SECRETS_FILE (default $ASTAI_DIR/.env), DOCKER (default docker), GW_CT, DB_CT.
set -euo pipefail
if [ -d /Applications/OrbStack.app ]; then export PATH="/Applications/OrbStack.app/Contents/MacOS/xbin:$PATH"; export DOCKER_HOST="${DOCKER_HOST:-unix://$HOME/.orbstack/run/docker.sock}"; fi
ASTAI_DIR="${ASTAI_DIR:-$(cd "$(dirname "$0")/../.." && pwd)}"; SECRETS_FILE="${SECRETS_FILE:-$ASTAI_DIR/.env}"
DOCKER="${DOCKER:-docker}"; GW_CT="${GW_CT:-oe-full-access-gateway-1}"; DB_CT="${DB_CT:-oe-full-db.openelis.org-1}"
cmd="${1:-}"; shift || true
envget(){ sed -n "s/^$1=//p" "$SECRETS_FILE" | tail -1; }
case "$cmd" in
  verify|export) U=oe_audit_reader; P="$(envget OE_AUDIT_READER_PASSWORD)";;
  retention) U=oe_audit_owner; P="$(envget OE_AUDIT_OWNER_PASSWORD)";;
  backup) ;;
  *) sed -n 2,9p "$0"; exit 2;;
esac
if [ "$cmd" = backup ]; then
  TS="$(date +%Y%m%d-%H%M%S)"; OUT="$ASTAI_DIR/backups/oe_audit-$TS.dump"; mkdir -p "$ASTAI_DIR/backups"; chmod 700 "$ASTAI_DIR/backups"
  PASSFILE=""; [ "${1:-}" = "--encrypt-pass-file" ] && PASSFILE="$2"
  ( umask 077
    if [ -n "$PASSFILE" ]; then $DOCKER exec "$DB_CT" pg_dump -U admin -Fc oe_audit | openssl enc -aes-256-cbc -pbkdf2 -salt -pass "file:$PASSFILE" > "$OUT.enc"; OUT="$OUT.enc"
    else $DOCKER exec "$DB_CT" pg_dump -U admin -Fc oe_audit > "$OUT"; fi )
  chmod 600 "$OUT"; echo "backup: $OUT (chmod 600; contains patient ids = ePHI$( [ -n "$PASSFILE" ] && echo ', AES-256 encrypted' ))"; exit 0
fi
HOST_OUT=""; ARGS=()
while [ $# -gt 0 ]; do case "$1" in --out) HOST_OUT="$2"; shift 2;; *) ARGS+=("$1"); shift;; esac; done
ENVF="$(mktemp)"; trap 'rm -f "$ENVF"' EXIT; chmod 600 "$ENVF"
printf 'AUDIT_DSN=postgresql://%s:%s@db.openelis.org:5432/oe_audit\n' "$U" "$P" > "$ENVF"      # file, not argv: not visible in `ps`
if [ -n "$HOST_OUT" ]; then ( umask 077; $DOCKER exec --env-file "$ENVF" "$GW_CT" python /srv/acl/tools/audit_tool.py "$cmd" ${ARGS[@]+"${ARGS[@]}"} > "$HOST_OUT" ); chmod 600 "$HOST_OUT"; echo "written $HOST_OUT (chmod 600)"
else $DOCKER exec --env-file "$ENVF" "$GW_CT" python /srv/acl/tools/audit_tool.py "$cmd" ${ARGS[@]+"${ARGS[@]}"}; fi
