"""v1.6.1 package: the payload allowlist must contain every rule line of the M3/M4 allowlist (so the package can never remove a rule M3/M4 added) and GET /Home all."""
import re
import subprocess
import tarfile
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PKG = ROOT / "deploy" / "guardrails-package"
REL = "deploy/access-control/sidecar/policy/rest_allowlist.conf"


def rules(text):
    out, sec = set(), ""
    for ln in text.splitlines():
        ln = re.sub(r"\s+", " ", ln.split("#", 1)[0]).strip()
        if not ln:
            continue
        if ln.startswith("["):
            sec = ln
            continue
        out.add((sec, ln))
    return out


def _m3m4_text():
    for ref in ("feat/access-control-m3m4", "caf49f4"):
        r = subprocess.run(["git", "show", f"{ref}:{REL}"], cwd=ROOT, capture_output=True, text=True)
        if r.returncode == 0:
            return r.stdout
    pytest.skip("M3/M4 ref not available in this checkout")


@pytest.fixture(scope="module")
def payload_allowlist():
    with tempfile.TemporaryDirectory() as d:
        r = subprocess.run(["bash", str(PKG / "make-package.sh"), d], cwd=ROOT, capture_output=True, text=True, env={"FE_OPTIONAL": "1", "PATH": "/usr/bin:/bin:/usr/local/bin"})
        assert r.returncode == 0, r.stderr
        tgz = Path(r.stdout.strip().splitlines()[-1])
        with tarfile.open(tgz) as t:
            yield t.extractfile("deploy-guardrails/payload/sidecar/policy/rest_allowlist.conf").read().decode()


# Deliberate, documented narrowings of an M3/M4 rule (the narrowed replacement must be present instead).
NARROWED = {("[rest]", "* LogbookResults role:Results,Reports"): ("[rest]", "* LogbookResults role:Results")}      # T33-MU-04


def test_payload_allowlist_is_superset_of_m3m4(payload_allowlist):
    have = rules(payload_allowlist)
    assert all(new in have for new in NARROWED.values())
    missing = rules(_m3m4_text()) - have - set(NARROWED)
    assert not missing, sorted(missing)[:5]


def test_payload_has_home_all(payload_allowlist):
    assert ("[nonrest]", "GET /Home all") in rules(payload_allowlist)
