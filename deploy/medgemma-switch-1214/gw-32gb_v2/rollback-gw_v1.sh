#!/bin/bash
# deploy-medgemma-gw_v1 / rollback-gw_v1.sh - back to the state before apply-gw_v1.sh: gateway stopped, its program removed; oMLX untouched.
#   /bin/bash ~/astai-medgemma-gw/rollback-gw_v1.sh            keeps gw.key and the logs (a later re-apply uses the same key)
#   /bin/bash ~/astai-medgemma-gw/rollback-gw_v1.sh --purge    removes ~/astai-medgemma-gw completely (key, logs)
# bash 3.2 compatible.  Never prints a key.   Env: GW_HOME (~/astai-medgemma-gw)  GW_PORT (11712)
set -u
GW_HOME="${GW_HOME:-$HOME/astai-medgemma-gw}"; GW_PORT="${GW_PORT:-11712}"; HERE="$(cd "$(dirname "$0")" && pwd)"
STOP="$HERE/stop-gw_v1.sh"; [ -f "$STOP" ] || STOP="$GW_HOME/stop-gw_v1.sh"
GW_HOME="$GW_HOME" GW_PORT="$GW_PORT" /bin/bash "$STOP" ${1:+"$1"}; rc=$?
rm -f "$GW_HOME/mg_gateway_v1.py" "$GW_HOME"/mg_gateway_v1.py.prev-* "$GW_HOME/mg_gateway_v1.py.tmp"
if [ "${1:-}" = "--purge" ]; then
  case "$GW_HOME" in */astai-medgemma-gw|*/astai-medgemma-gw-*) rm -rf "${GW_HOME:?}"; echo "[gw-rollback] $GW_HOME removed" ;; *) echo "[gw-rollback] GW_HOME=$GW_HOME has an unexpected name - not removed" ;; esac
fi
[ "$rc" = 0 ] && echo "ROLLBACK OK (gateway stopped, port $GW_PORT closed, oMLX untouched)" || echo "ROLLBACK FINISHED WITH ERRORS (see above)"
exit "$rc"
