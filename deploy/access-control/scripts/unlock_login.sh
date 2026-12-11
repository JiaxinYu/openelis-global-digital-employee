#!/usr/bin/env bash
# OWC1-03: lift a login lockout from the host (emergency path when no other administrator can sign in).
#   usage: unlock_login.sh <login> [gateway-container-name]      (default container: access-gateway of the running compose project; override with GW_CONTAINER)
# The guard token is read INSIDE the container (never printed, never on a command line); the endpoint is only reachable inside the compose network.
set -eu
LOGIN="${1:?usage: unlock_login.sh <login> [gateway-container]}"
GW="${2:-${GW_CONTAINER:-$(docker ps --format '{{.Names}}' | grep -E '(^|[-_])access-gateway([-_]|$)' | head -n1)}}"
[ -n "$GW" ] || { echo "access-gateway container not found (set GW_CONTAINER)" >&2; exit 2; }
docker exec -i "$GW" python3 - "$LOGIN" <<'PY'
import json, os, sys, urllib.request
tok = os.environ.get("GUARD_STATUS_TOKEN") or open(os.environ["GUARD_STATUS_TOKEN_FILE"]).read().strip()
port = os.environ.get("ACL_PORT", "8080")
req = urllib.request.Request("http://127.0.0.1:%s/_acl/lockout/unlock" % port, data=json.dumps({"login": sys.argv[1], "by": "host-cli"}).encode(),
                             headers={"X-Guard-Token": tok, "Content-Type": "application/json"})
print(urllib.request.urlopen(req, timeout=5).read().decode())
PY
