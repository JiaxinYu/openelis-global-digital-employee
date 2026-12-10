"""fix2 NF-7 (P-11): the ACL guard location (it serves ValidateLogin) must emit SameSite=Lax on Set-Cookie, with nginx-1.15 syntax only."""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PATCH = ROOT / "deploy" / "login-audit-package" / "patch_app.py"
BASE = Path(__file__).resolve().parent / "fixtures" / "base_v161" / "server.inc"
INC = ROOT / "deploy" / "access-control" / "nginx" / "server.inc"
RX = re.compile(r'^\s*proxy_cookie_path\s+~\^\(\.\*\)\$\s+"\$1;\s*SameSite=Lax"\s*;', re.M)


def _guard_block(text: str) -> str:
    i = text.index("location ~ ^/api/OpenELIS-Global/(rest/")
    return text[i:text.index("\n}", i)]


def test_repo_guard_location_sets_samesite_lax():
    block = _guard_block(INC.read_text(encoding="utf-8"))
    assert "ValidateLogin" in block and RX.search(block)


def test_no_proxy_cookie_flags_directive():
    assert not any("proxy_cookie_flags" in l.split("#", 1)[0] for l in INC.read_text(encoding="utf-8").splitlines())


def test_base_is_unchanged_and_patcher_adds_then_removes_samesite(tmp_path):
    assert "SameSite" not in BASE.read_text(encoding="utf-8")          # the v1.6.1 base keeps its meaning; only the patcher output carries the new line
    f = tmp_path / "server.inc"; shutil.copy(BASE, f)
    run = lambda *a: subprocess.run([sys.executable, str(PATCH), *a, "nginx-server", str(f)], capture_output=True, text=True)
    assert run("apply").returncode == 0 and RX.search(_guard_block(f.read_text(encoding="utf-8")))
    assert run("lint").returncode == 0
    assert run("remove").returncode == 0 and f.read_bytes() == BASE.read_bytes()
