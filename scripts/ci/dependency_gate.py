#!/usr/bin/env python3
"""Gate for the dependency-scan workflow.

Reads pip-audit / trivy / npm-audit JSON reports and exits 1 when a HIGH/CRITICAL
finding that HAS a fix available is not covered by an unexpired allowlist entry
(.security/dependency-allowlist.yaml). Findings without a fix are reported only.
Usage: dependency_gate.py [--allowlist F] [--today YYYY-MM-DD] (pip-audit|trivy|npm)=report.json|glob ...
"""
import argparse
import datetime
import glob
import json
import sys

import yaml

BLOCKING = {"HIGH", "CRITICAL"}


def load_allowlist(path, today):
    entries = (yaml.safe_load(open(path)) or {}).get("entries") or []
    active, errors = {}, []
    for e in entries:
        missing = [k for k in ("id", "tool", "package", "reason", "expires") if not e.get(k)]
        if missing:
            errors.append("allowlist entry %r lacks %s" % (e.get("id"), ",".join(missing)))
            continue
        exp = e["expires"] if isinstance(e["expires"], datetime.date) else datetime.date.fromisoformat(str(e["expires"]))
        if exp < today:
            errors.append("allowlist entry %s (%s) expired on %s" % (e["id"], e["package"], exp))
            continue
        active[(e["tool"], e["id"], e["package"])] = e
    return active, errors


def pip_audit(d):
    for dep in d.get("dependencies", []):
        for v in dep.get("vulns", []):
            # pip-audit carries no severity; any vulnerability with a fix is treated as blocking.
            yield dep["name"], v["id"], "HIGH", bool(v.get("fix_versions")), ",".join(v.get("fix_versions") or [])


def trivy(d):
    for r in d.get("Results", []):
        for v in r.get("Vulnerabilities") or []:
            yield v["PkgName"], v["VulnerabilityID"], v["Severity"], bool(v.get("FixedVersion")), v.get("FixedVersion", "")


def npm(d):
    for name, v in (d.get("vulnerabilities") or {}).items():
        fix = v.get("fixAvailable")
        ids = [x["url"].rsplit("/", 1)[-1] for x in v.get("via", []) if isinstance(x, dict) and x.get("url")] or [name]
        for i in ids:
            yield name, i, v.get("severity", "").upper(), bool(fix), ""


PARSERS = {"pip-audit": pip_audit, "trivy": trivy, "npm": npm}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--allowlist", default=".security/dependency-allowlist.yaml")
    ap.add_argument("--today", default=None)
    ap.add_argument("reports", nargs="+")
    a = ap.parse_args(argv)
    today = datetime.date.fromisoformat(a.today) if a.today else datetime.date.today()
    allow, errors = load_allowlist(a.allowlist, today)
    failures = []
    for spec in a.reports:
        tool, _, pattern = spec.partition("=")
        paths = sorted(glob.glob(pattern))
        if not paths:
            errors.append("no report matches %s" % pattern)  # a missing report must not pass silently
        for pkg, vid, sev, fixed, fixver in (x for path in paths for x in PARSERS[tool](json.load(open(path)))):
            if sev not in BLOCKING and tool != "pip-audit":
                continue
            if not fixed:
                print("REPORT-ONLY (no fix) %s %s %s %s" % (tool, sev, pkg, vid))
            elif (tool, vid, pkg) in allow:
                print("ALLOWLISTED %s %s %s: %s" % (tool, pkg, vid, allow[(tool, vid, pkg)]["reason"]))
            else:
                failures.append("%s %s %s %s (fix: %s)" % (tool, sev, pkg, vid, fixver or "available"))
    for m in errors + failures:
        print("FAIL:", m)
    print("dependency gate: %d blocking finding(s), %d allowlist error(s)" % (len(failures), len(errors)))
    return 1 if failures or errors else 0


if __name__ == "__main__":
    sys.exit(main())
