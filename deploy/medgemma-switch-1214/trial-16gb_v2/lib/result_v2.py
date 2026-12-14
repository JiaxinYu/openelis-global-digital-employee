"""Writes the result JSON of deploy-medgemma-trial_v2/apply.sh (python3 -I).  Reads the OW_* environment; NEVER writes a secret
(only check names / details / timings / non-secret settings that apply.sh already printed).
v2 adds: tools (package default / effective value / where it came from), health (root /health inside the api container before / after:
"<http status> <status field>", healthy = "200 ok"), leftovers (files of an earlier v1 run found at the start, names only)."""
import json
import os

e = os.environ
chk = {}
details = {}
try:
    for line in open(e.get("OW_CHK", ""), encoding="utf-8"):
        p = line.rstrip("\n").split("\t")
        if len(p) >= 2:
            chk[p[0]] = p[1]
            details[p[0]] = p[2] if len(p) > 2 else ""
except OSError:
    pass
timings = {}
try:
    for line in open(e.get("OW_TIMES", ""), encoding="utf-8"):
        p = line.rstrip("\n").split("\t")
        if len(p) == 2 and p[1].isdigit():
            timings[p[0]] = int(p[1])
except OSError:
    pass
stops = [s for s in e.get("OW_STOPS", "").split("|||") if s]
d = {
    "package": "deploy-medgemma-trial_v2",
    "status": e.get("OW_STATUS", ""), "message": e.get("OW_MESSAGE", ""), "version": e.get("OW_VERSION", ""),
    "dry_run": e.get("OW_DRY") == "1", "time": e.get("OW_TIME", ""), "rolled_back": e.get("OW_ROLLED", "") == "yes",
    "stopped": bool(stops) and e.get("OW_STATUS", "").startswith(("stopped", "dry_run_stop")),
    "stop_reasons": stops, "steps": [s for s in e.get("OW_STEPS", "").split(";") if s], "backup": e.get("OW_BK", ""), "log": e.get("OW_LOG", ""),
    "checks": chk, "checks_failed": [k for k, v in chk.items() if v == "FAIL"], "check_details": details,
    "provider": {"before": e.get("OW_PROV_BEFORE", ""), "after": e.get("OW_PROV_AFTER", "")},
    "tools": {"package_default": e.get("OW_TOOLS_DEFAULT", ""), "effective": e.get("OW_TOOLS", ""), "source": e.get("OW_TOOLS_SRC", "")},
    "health": {"before": e.get("OW_HEALTH_BEFORE", ""), "after": e.get("OW_HEALTH_AFTER", "")},
    "leftovers": [x for x in e.get("OW_LEFTOVERS", "").split() if x],
    "connectivity": e.get("OW_CONN", ""),
    "timings_ms": timings,
    "invariants": {"acl_mfa_before": e.get("OW_MFA_BEFORE", ""), "acl_mfa_after": e.get("OW_MFA_AFTER", "")},
}
out = e["OW_OUT"]
tmp = out + ".tmp"
with open(tmp, "w", encoding="utf-8") as f:
    json.dump(d, f, indent=1, ensure_ascii=False)
os.replace(tmp, out)
