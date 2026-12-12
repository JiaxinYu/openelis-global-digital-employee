#!/bin/bash
# Polls the background apply (pid file + kill -0; no pgrep) for at most N seconds (default 600), then prints the log tail (40 lines) and a result-JSON summary (no secrets).
#   /bin/bash ~/deploy-hide-model-1212_v1/wait.sh [N]
T="${ASTAI_DIR:-$HOME/astai-trial}"; [ "${PROFILE:-mac}" = box ] && T="${ASTAI_DIR:-/workspace/trial-site-full}"
N="${1:-600}"; PIDF="$T/logs/hide_model_1212.pid"; PID="$(cat "$PIDF" 2>/dev/null)"; L="$(cat "$T/logs/hide_model_1212_latest.log" 2>/dev/null)"
if [ -n "$PID" ] && kill -0 "$PID" 2>/dev/null; then
  i=0; while kill -0 "$PID" 2>/dev/null; do [ $i -ge "$N" ] && break; sleep 5; i=$((i+5)); done
fi
if [ -n "$PID" ] && kill -0 "$PID" 2>/dev/null; then echo "[wait] STILL RUNNING pid=$PID after ${N}s"; else echo "[wait] apply finished (pid ${PID:-none})"; fi
echo "[wait] log: $L"; [ -f "$L" ] && tail -n 40 "$L"
R="$T/logs/hide_model_1212_result.json"
if [ -f "$R" ]; then
  echo "[wait] result JSON summary ($R):"
  python3 -I - "$R" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))
c = d.get("checks", {})
print(" status=%s rolled_back=%s stopped=%s version=%s" % (d.get("status"), d.get("rolled_back"), d.get("stopped"), d.get("version")))
print(" message=%s" % d.get("message"))
if d.get("stop_reasons"): print(" stop_reasons=%s" % d["stop_reasons"])
print(" checks: %d PASS / %d FAIL" % (sum(1 for v in c.values() if v == "PASS"), sum(1 for v in c.values() if v == "FAIL")))
print(" checks_failed=%s" % d.get("checks_failed"))
print(" ACL_MFA before=%s after=%s ; frontend container recreated=%s" % (d["invariants"].get("acl_mfa_before"), d["invariants"].get("acl_mfa_after"), d["front_end"].get("container_recreated")))
print(" backup=%s" % d.get("backup"))
PY
else echo "[wait] no result JSON yet ($R)"; fi
