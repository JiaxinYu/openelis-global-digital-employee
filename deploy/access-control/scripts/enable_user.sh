#!/usr/bin/env bash
# Re-enable an account.  usage: enable_user.sh <login_name> [reason].  Same env as disable_user.sh.  Also clears account_locked.
set -euo pipefail
L="${1:?usage: $0 <login_name> [reason]}"; REASON="${2:-unspecified}"
[[ "$L" =~ ^[A-Za-z0-9_.@-]{1,30}$ ]] || { echo "invalid login name" >&2; exit 2; }
HERE="$(cd "$(dirname "$0")" && pwd)"; AUDPY="$HERE/audit.py"; [ -f "$AUDPY" ] || AUDPY="$HERE/../sidecar/audit.py"; PSQL="${ACL_PSQL:-psql -X}"
AUD="${ACL_AUDIT_FILE:-$HERE/../logs/acl/acl_audit_v1.jsonl}"; [ -d "$HERE/../logs" ] || AUD="${ACL_AUDIT_FILE:-$HERE/../../logs/acl/acl_audit_v1.jsonl}"
n=$($PSQL -At -c "select count(*) from clinlims.login_user where login_name='$L'")
[ "$n" = 1 ] || { echo "no such login: $L" >&2; exit 3; }
$PSQL -q -v ON_ERROR_STOP=1 <<SQL
BEGIN;
UPDATE clinlims.login_user SET account_disabled='N', account_locked='N', last_updated=now() WHERE login_name='$L';
UPDATE clinlims.system_user SET is_active='Y', lastupdated=now() WHERE login_name='$L';
COMMIT;
SQL
python3 "$AUDPY" append "$AUD" "$(python3 -c 'import json,sys,os;print(json.dumps({"source":"ADMIN_CLI","event":"ACCOUNT_ENABLED","result":"ALLOW","reason_code":sys.argv[2][:120],"who":{"login_name":sys.argv[1]},"operator":os.environ.get("USER","?")}))' "$L" "$REASON")" >/dev/null
echo "enabled: $L  (audit appended to $AUD)"
