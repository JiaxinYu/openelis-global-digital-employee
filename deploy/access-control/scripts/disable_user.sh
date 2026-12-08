#!/usr/bin/env bash
# Disable an OE account (leaver / role change).  usage: disable_user.sh <login_name> [reason]
#   env: ACL_PSQL   psql command into the clinlims DB as an owner/superuser (default "psql -X"; Mac: "docker exec -i oe-full-db.openelis.org-1 psql -X -U admin -d clinlims")
#        ACL_AUDIT_FILE  default <this dir>/../logs/acl/acl_audit_v1.jsonl
# What it does: login_user.account_disabled='Y' + system_user.is_active='N' (OE refuses new logins: CustomUserDetailsService.java:47-51),
# appends a hash-chained audit event.  Existing sessions: OE has NO admin-side session kill (no SessionRegistry in src/main/java),
# so the access gateway blocks the account on EVERY request (DB lookup, not cached) -> effective immediately for /api; on the user's
# next request the gateway also calls /Logout with their cookie. Without the gateway the session would live until user_time_out (15 min idle).
set -euo pipefail
L="${1:?usage: $0 <login_name> [reason]}"; REASON="${2:-unspecified}"
[[ "$L" =~ ^[A-Za-z0-9_.@-]{1,30}$ ]] || { echo "invalid login name" >&2; exit 2; }
HERE="$(cd "$(dirname "$0")" && pwd)"; AUDPY="$HERE/audit.py"; [ -f "$AUDPY" ] || AUDPY="$HERE/../sidecar/audit.py"; PSQL="${ACL_PSQL:-psql -X}"
AUD="${ACL_AUDIT_FILE:-$HERE/../logs/acl/acl_audit_v1.jsonl}"; [ -d "$HERE/../logs" ] || AUD="${ACL_AUDIT_FILE:-$HERE/../../logs/acl/acl_audit_v1.jsonl}"
n=$($PSQL -At -c "select count(*) from clinlims.login_user where login_name='$L'")
[ "$n" = 1 ] || { echo "no such login: $L" >&2; exit 3; }
$PSQL -q -v ON_ERROR_STOP=1 <<SQL
BEGIN;
UPDATE clinlims.login_user SET account_disabled='Y', last_updated=now() WHERE login_name='$L';
UPDATE clinlims.system_user SET is_active='N', lastupdated=now() WHERE login_name='$L';
COMMIT;
SQL
python3 "$AUDPY" append "$AUD" "$(python3 -c 'import json,sys,os;print(json.dumps({"source":"ADMIN_CLI","event":"ACCOUNT_DISABLED","result":"ALLOW","reason_code":sys.argv[2][:120],"who":{"login_name":sys.argv[1]},"operator":os.environ.get("USER","?")}))' "$L" "$REASON")" >/dev/null
echo "disabled: $L  (audit appended to $AUD)"
echo "note: existing sessions are blocked by the access gateway on their next request; OE itself cannot revoke a live session (worst case 15 min idle timeout without the gateway)."
