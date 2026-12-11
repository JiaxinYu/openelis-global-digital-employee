#!/usr/bin/env bash
# MFA: reset a user's second factor from the host (lost phone AND lost recovery codes).  The user enrolls again at the next sign-in.
#   usage: reset_mfa.sh <login> [gateway-container-name]      (default container: access-gateway of the running compose project; override with GW_CONTAINER)
# The guard token is read INSIDE the container (never printed, never on a command line); the endpoint is only reachable inside the compose network.
set -eu
LOGIN="${1:?usage: reset_mfa.sh <login> [gateway-container]}"
GW="${2:-${GW_CONTAINER:-$(docker ps --format '{{.Names}}' | grep -E '(^|[-_])access-gateway([-_]|$)' | head -n1)}}"
[ -n "$GW" ] || { echo "access-gateway container not found (set GW_CONTAINER)" >&2; exit 2; }
docker exec -i "$GW" python3 - "$LOGIN" <<'PY'
import json, os, sys, urllib.request
tok = os.environ.get("GUARD_STATUS_TOKEN") or open(os.environ["GUARD_STATUS_TOKEN_FILE"]).read().strip()
port = os.environ.get("ACL_PORT", "8080")
req = urllib.request.Request("http://127.0.0.1:%s/_acl/mfa/reset" % port, data=json.dumps({"login": sys.argv[1], "by": "host-cli"}).encode(),
                             headers={"X-Guard-Token": tok, "Content-Type": "application/json"})
print(urllib.request.urlopen(req, timeout=5).read().decode())
PY
