"""Sidecar Dockerfile hook (v1.0.2): the image COPYs an explicit file list; login_audit.py must be in it, otherwise the container dies with ModuleNotFoundError at start."""
from __future__ import annotations

import ast
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PATCH = ROOT / "deploy" / "login-audit-package" / "patch_app.py"
BASE = Path(__file__).resolve().parent / "fixtures" / "base_v161"
SIDECAR = ROOT / "deploy" / "access-control" / "sidecar"


def run(*a):
    return subprocess.run([sys.executable, str(PATCH), *a], capture_output=True, text=True)


def copied_names(dockerfile: Path):
    """Names (relative to the build context root) the Dockerfile COPYs; a directory source covers everything below it, '.' everything."""
    names = set()
    for ln in dockerfile.read_text().splitlines():
        t = ln.split()
        if len(t) >= 3 and t[0].upper() == "COPY":
            names.update(x for x in t[1:-1] if not x.startswith("--"))
    return names


def local_imports(py: Path, ctx: Path):
    mods = set()
    for n in ast.walk(ast.parse(py.read_text())):
        if isinstance(n, ast.Import):
            mods.update(a.name.split(".")[0] for a in n.names)
        elif isinstance(n, ast.ImportFrom) and n.module and n.level == 0:
            mods.add(n.module.split(".")[0])
    return {m for m in mods if (ctx / (m + ".py")).exists()}


def test_repo_image_contains_every_local_import_of_app_py():
    names = copied_names(SIDECAR / "Dockerfile")
    for m in local_imports(SIDECAR / "app.py", SIDECAR) | local_imports(SIDECAR / "login_audit.py", SIDECAR):
        assert m + ".py" in names or "." in names, "%s.py is imported by the sidecar but not COPYed by the Dockerfile" % m


def test_unpatched_v161_dockerfile_misses_login_audit_and_check_says_so(tmp_path):
    f = tmp_path / "Dockerfile"; shutil.copy(BASE / "Dockerfile", f)
    assert "login_audit.py" not in copied_names(f)                     # the regression: this is what the box had
    r = run("check", "dockerfile", str(f)); assert r.returncode == 1 and "copy=absent" in r.stdout


def test_apply_is_marker_wrapped_idempotent_and_remove_is_bit_exact(tmp_path):
    f = tmp_path / "Dockerfile"; shutil.copy(BASE / "Dockerfile", f)
    assert run("apply", "dockerfile", str(f)).returncode == 0
    txt = f.read_text()
    assert "# [login-audit:begin copy]\nCOPY login_audit.py ./\n# [login-audit:end copy]\n" in txt and "login_audit.py" in copied_names(f)
    assert run("check", "dockerfile", str(f)).returncode == 0
    before = f.read_bytes(); assert "no change" in run("apply", "dockerfile", str(f)).stdout and f.read_bytes() == before
    assert run("remove", "dockerfile", str(f)).returncode == 0 and f.read_bytes() == (BASE / "Dockerfile").read_bytes()


def test_plain_line_or_wildcard_copy_counts_as_present_and_is_never_touched(tmp_path):
    for body in ("COPY app.py audit.py audit_db.py guard_client.py ./\nCOPY login_audit.py ./\n", "FROM x\nCOPY . ./\n", "FROM x\nCOPY *.py ./\n", "FROM x\nCOPY --chown=1:1 login_audit.py /srv/acl/\n"):
        f = tmp_path / "Dockerfile"; f.write_text(body)
        assert run("check", "dockerfile", str(f)).returncode == 0
        assert "no change" in run("apply", "dockerfile", str(f)).stdout and f.read_text() == body
        assert run("remove", "dockerfile", str(f)).returncode == 0 and f.read_text() == body


def test_changed_copy_line_fails_without_touching_the_file(tmp_path):
    f = tmp_path / "Dockerfile"; f.write_text("FROM x\nCOPY app.py audit.py ./\n"); b = f.read_bytes()
    r = run("apply", "dockerfile", str(f)); assert r.returncode != 0 and f.read_bytes() == b


def test_repo_dockerfile_equals_patched_base_minus_markers():
    assert (SIDECAR / "Dockerfile").read_text() == (BASE / "Dockerfile").read_text().replace("guard_client.py ./\n", "guard_client.py ./\nCOPY login_audit.py ./\n")


def test_nginx_lint_accepts_patched_include_and_rejects_broken_ones(tmp_path):
    f = tmp_path / "server.inc"; shutil.copy(BASE / "server.inc", f)
    assert run("apply", "nginx-server", str(f)).returncode == 0 and run("lint", "nginx-server", str(f)).returncode == 0
    assert run("lint", "nginx-server", str(ROOT / "deploy/access-control/nginx/server.inc")).returncode == 0
    for bad in ("location / {\n return 401 'x;\n", "location / {\n proxy_pass http://a\n}\n", "location / {\n return 401 'x';\n", "}\n"):
        f.write_text(bad); assert run("lint", "nginx-server", str(f)).returncode == 1, bad
    f.write_text("location / {\n return 401 '{\"a\":\"b;}\"}';\n}\n"); assert run("lint", "nginx-server", str(f)).returncode == 0     # ; and } inside a quoted string are not syntax
