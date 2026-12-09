"""patch_app.py: insert-only anchor patches.  The patched files in the repo == patcher(v1.6.1 base); remove restores the base bit-exactly; idempotent; a missing anchor changes nothing."""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PATCH = ROOT / "deploy" / "login-audit-package" / "patch_app.py"
BASE = Path(__file__).resolve().parent / "fixtures" / "base_v161"
CASES = [("sidecar-app", "app.py", "deploy/access-control/sidecar/app.py"), ("audit-tool", "audit_tool.py", "deploy/access-control/sidecar/tools/audit_tool.py"),
         ("de-main", "main.py", "services/digital-employee/app/main.py"), ("nginx-server", "server.inc", "deploy/access-control/nginx/server.inc")]


def run(*a):
    return subprocess.run([sys.executable, str(PATCH), *a], capture_output=True, text=True)


@pytest.mark.parametrize("kind,name,repo", CASES)
def test_repo_file_is_patcher_output_of_the_v161_base(tmp_path, kind, name, repo):
    f = tmp_path / name; shutil.copy(BASE / name, f)
    assert run("apply", kind, str(f)).returncode == 0
    assert f.read_bytes() == (ROOT / repo).read_bytes()
    assert run("check", kind, str(f)).returncode == 0
    before = f.read_bytes(); r = run("apply", kind, str(f)); assert "no change" in r.stdout and f.read_bytes() == before         # idempotent
    assert run("remove", kind, str(f)).returncode == 0 and f.read_bytes() == (BASE / name).read_bytes()                              # bit-exact removal
    assert run("check", kind, str(f)).returncode == 1


@pytest.mark.parametrize("kind,name,repo", CASES)
def test_changed_anchor_fails_without_touching_the_file(tmp_path, kind, name, repo):
    f = tmp_path / name; txt = (BASE / name).read_text(encoding="utf-8")
    anchor = {"sidecar-app": "import guard_client\n", "audit-tool": "def map_legacy(ev):", "de-main": "app.include_router(guard_machine_router)", "nginx-server": "location @acl_401 {"}[kind]
    # break exactly one anchor of the kind (the first patch whose anchor text contains the marker word)
    broken = txt.replace({"sidecar-app": "import guard_client\n", "audit-tool": '    skip = {"who", "source"', "de-main": "from app.api.guard_routes import", "nginx-server": "    return 401 '"}[kind], "# changed upstream\n", 1)
    f.write_text(broken, encoding="utf-8")
    r = run("apply", kind, str(f))
    assert r.returncode != 0 and "anchor" in (r.stderr + r.stdout) and f.read_text(encoding="utf-8") == broken


def test_patch_survives_a_guardrails_style_change_elsewhere_in_the_file(tmp_path):
    """a later guardrails package changes other parts of app.py: the hooks still apply (that is why this is not a whole-file copy)"""
    f = tmp_path / "app.py"; txt = (BASE / "app.py").read_text(encoding="utf-8") + "\n# appended by a later package\n"
    f.write_text(txt, encoding="utf-8")
    assert run("apply", "sidecar-app", str(f)).returncode == 0 and "# appended by a later package" in f.read_text(encoding="utf-8")
    assert run("remove", "sidecar-app", str(f)).returncode == 0 and f.read_text(encoding="utf-8") == txt
