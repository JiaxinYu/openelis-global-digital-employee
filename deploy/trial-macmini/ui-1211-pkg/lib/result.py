"""Writes the result JSON of apply.sh (python3 -I).  Reads the OW_* environment; NEVER writes a secret (only check names / details that apply.sh already printed)."""
import json, os, time
e = os.environ
chk = {}; details = {}
try:
    for line in open(e.get("OW_CHK", ""), encoding="utf-8"):
        p = line.rstrip("\n").split("\t")
        if len(p) >= 2:
            chk[p[0]] = p[1]; details[p[0]] = p[2] if len(p) > 2 else ""
except OSError:
    pass
stops = [s for s in e.get("OW_STOPS", "").split("|||") if s]
d = {
    "status": e.get("OW_STATUS", ""), "message": e.get("OW_MESSAGE", ""), "version": e.get("OW_VERSION", ""), "profile": e.get("OW_PROFILE", ""),
    "dry_run": e.get("OW_DRY") == "1", "time": e.get("OW_TIME", ""), "rolled_back": e.get("OW_ROLLED", "") == "yes", "stopped": bool(stops) and e.get("OW_STATUS", "").startswith(("stopped", "dry_run_stop")),
    "stop_reasons": stops, "steps": [s for s in e.get("OW_STEPS", "").split(";") if s], "backup": e.get("OW_BK", ""), "log": e.get("OW_LOG", ""),
    "checks": chk, "checks_failed": [k for k, v in chk.items() if v == "FAIL"], "check_details": details,
    "front_end": {"served_dir": e.get("OW_FE_DIR", ""), "container_recreated": e.get("OW_FE_RECREATED", "")},
    "invariants": {"acl_mfa_before": e.get("OW_MFA_BEFORE", ""), "acl_mfa_after": e.get("OW_MFA_AFTER", "")},
    "chains": {"oe_audit_rows_pre": e.get("OW_CHAIN_PRE", ""), "oe_audit_rows_post": e.get("OW_CHAIN_POST", "")},
}
out = e["OW_OUT"]
tmp = out + ".tmp"
with open(tmp, "w", encoding="utf-8") as f:
    json.dump(d, f, indent=1, ensure_ascii=False)
os.replace(tmp, out)
