#!/usr/bin/env bash
# Generate ACL_MFA_KEY (base64 of 32 random bytes) into a compose env file when it is missing or empty.  Prints only "set" / "already set" - never the value.
#   usage: gen_mfa_key.sh <env-file>        (bash 3.2 compatible: runs on the box and on the Mac mini)
set -eu
F="${1:?usage: gen_mfa_key.sh <env-file>}"
umask 077
[ -e "$F" ] || { : > "$F"; }
if grep -Eq '^ACL_MFA_KEY=.+' "$F"; then echo "ACL_MFA_KEY already set"; exit 0; fi
KEY="$(python3 -c 'import base64,os;print(base64.b64encode(os.urandom(32)).decode())')"
TMP="$(mktemp "${F}.XXXXXX")"
grep -Ev '^ACL_MFA_KEY=' "$F" > "$TMP" || true            # drop an empty ACL_MFA_KEY= placeholder line (grep -v exits 1 when nothing is left)
printf 'ACL_MFA_KEY=%s\n' "$KEY" >> "$TMP"
chmod 600 "$TMP"; mv "$TMP" "$F"
unset KEY
echo "ACL_MFA_KEY set"
