import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GATE = ROOT / "scripts" / "ci" / "dependency_gate.py"
LIST = ROOT / ".security" / "dependency-allowlist.yaml"


def run(tmp, allow, today="2026-12-11", **reports):
    args = [sys.executable, str(GATE), "--allowlist", str(allow), "--today", today]
    for tool, data in reports.items():
        p = tmp / (tool + ".json")
        p.write_text(json.dumps(data))
        args.append("%s=%s" % (tool.replace("_", "-"), p))
    return subprocess.run(args, capture_output=True, text=True)


def trivy(sev, fixed):
    return {"Results": [{"Vulnerabilities": [{"PkgName": "libx", "VulnerabilityID": "CVE-2099-1", "Severity": sev, "FixedVersion": fixed}]}]}


def allow_file(tmp, expires):
    f = tmp / "a.yaml"
    f.write_text("entries:\n- {id: CVE-2099-1, tool: trivy, package: libx, reason: test, expires: %s}\n" % expires)
    return f


def test_repo_allowlist_is_valid_and_empty_run_passes(tmp_path):
    r = run(tmp_path, LIST, trivy={"Results": []})
    assert r.returncode == 0, r.stdout


def test_fixable_high_fails_and_unfixable_or_medium_pass(tmp_path):
    assert run(tmp_path, LIST, trivy=trivy("HIGH", "1.2")).returncode == 1
    assert run(tmp_path, LIST, trivy=trivy("CRITICAL", "1.2")).returncode == 1
    assert run(tmp_path, LIST, trivy=trivy("HIGH", "")).returncode == 0
    assert run(tmp_path, LIST, trivy=trivy("MEDIUM", "1.2")).returncode == 0


def test_allowlist_covers_until_expiry_then_fails(tmp_path):
    assert run(tmp_path, allow_file(tmp_path, "2027-01-01"), trivy=trivy("HIGH", "1.2")).returncode == 0
    r = run(tmp_path, allow_file(tmp_path, "2026-12-01"), trivy=trivy("HIGH", "1.2"))
    assert r.returncode == 1 and "expired" in r.stdout


def test_pip_audit_and_npm_reports(tmp_path):
    pa = {"dependencies": [{"name": "foo", "version": "1", "vulns": [{"id": "PYSEC-1", "fix_versions": ["2"]}]}]}
    assert run(tmp_path, LIST, pip_audit=pa).returncode == 1
    nm = {"vulnerabilities": {"bar": {"severity": "high", "fixAvailable": True, "via": [{"url": "https://github.com/advisories/GHSA-aaaa"}]}}}
    assert run(tmp_path, LIST, npm=nm).returncode == 1
    nm["vulnerabilities"]["bar"]["severity"] = "moderate"
    assert run(tmp_path, LIST, npm=nm).returncode == 0
