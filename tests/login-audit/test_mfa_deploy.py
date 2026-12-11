"""MFA / admin delay deploy wiring: compose env pass-through, key helper script, reset script, front-end redirect installer, nginx routing, packaging.  No network, synthetic files only."""
from __future__ import annotations

import os
import re
import stat
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
D = ROOT / "deploy"
NEW_ENV = ["ACL_ADMIN_DELAY", "ACL_ADMIN_DELAY_BASE_S", "ACL_ADMIN_DELAY_MAX_S", "ACL_MFA", "ACL_MFA_KEY", "ACL_MFA_ISSUER", "ACL_MFA_REQUIRED_ROLES", "ACL_MFA_EXEMPT_LOGINS",
           "ACL_MFA_MAX_FAILS", "ACL_MFA_DELAY_BASE_S", "ACL_MFA_DELAY_MAX_S"]


@pytest.mark.parametrize("f", ["access-control/compose/compose.acl.yml", "login-audit-package/compose.loginaudit.yml"])
def test_compose_passes_every_new_variable_with_safe_defaults(f):
    t = (D / f).read_text()
    for v in NEW_ENV:
        assert re.search(r"- %s=\$\{%s:-" % (v, v), t), (f, v)
    assert "ACL_MFA=${ACL_MFA:-off}" in t and "ACL_MFA_KEY=${ACL_MFA_KEY:-}" in t          # off by default, no key baked in
    assert "ACL_ADMIN_DELAY=${ACL_ADMIN_DELAY:-true}" in t


def test_env_snippet_has_placeholders_only():
    t = (D / "access-control" / "mfa_env_snippet.txt").read_text()
    for v in NEW_ENV: assert re.search(r"^%s=" % v, t, re.M), v
    assert re.search(r"^ACL_MFA_KEY=$", t, re.M) and re.search(r"^ACL_MFA=off$", t, re.M)


def test_sidecar_image_ships_mfa_and_its_libraries():
    df = (D / "access-control/sidecar/Dockerfile").read_text()
    assert "COPY mfa.py" in df and "cryptography" in df and "segno" in df
    req = (D / "access-control/sidecar/requirements.txt").read_text()
    assert re.search(r"^segno==\d", req, re.M) and re.search(r"^cryptography", req, re.M)


def test_sidecar_dockerfile_runs_pip_as_root_and_ends_non_root():
    lines = [ln.strip() for ln in (D / "access-control/sidecar/Dockerfile").read_text().splitlines()]
    users = [i for i, ln in enumerate(lines) if ln.startswith("USER ")]
    pip = next(i for i, ln in enumerate(lines) if ln.startswith("RUN ") and "pip install" in ln)
    frm = next(i for i, ln in enumerate(lines) if ln.startswith("FROM "))
    assert lines[users[0]] == "USER root" and frm < users[0] < pip
    assert lines[users[-1]] == "USER 10001:10001" and users[-1] > pip


def test_nginx_routes_the_mfa_pages_and_answers_mfa_required():
    for f in (D / "access-control/nginx/server.inc", D / "trial-full/nginx-stable/ref/server.inc"):
        t = f.read_text()
        assert "location ^~ /api/OpenELIS-Global/gw-mfa" in t and "reason\":\"mfa_required" in t
        assert t.index("gw-mfa") < t.index("location ~ ^/api/OpenELIS-Global/(rest/")        # ^~ prefix wins; placed before the guard proxy location anyway


def run(*a, **kw):
    return subprocess.run(list(map(str, a)), capture_output=True, text=True, **kw)


def test_gen_mfa_key_creates_once_never_prints_the_value_and_keeps_other_lines(tmp_path):
    f = tmp_path / "t.cfg"; f.write_text("FOO=1\nACL_MFA_KEY=\nBAR=2\n")
    r = run(D / "trial-full/gen_mfa_key.sh", f)
    key = re.search(r"^ACL_MFA_KEY=(\S+)$", f.read_text(), re.M).group(1)
    assert r.returncode == 0 and r.stdout.strip() == "ACL_MFA_KEY set" and key not in r.stdout + r.stderr
    assert len(__import__("base64").b64decode(key)) == 32 and stat.S_IMODE(f.stat().st_mode) == 0o600
    assert "FOO=1" in f.read_text() and "BAR=2" in f.read_text() and f.read_text().count("ACL_MFA_KEY=") == 1
    r2 = run(D / "trial-full/gen_mfa_key.sh", f)
    assert r2.stdout.strip() == "ACL_MFA_KEY already set" and key in f.read_text()             # idempotent: the key is not rotated
    g = tmp_path / "new.cfg"; assert run(D / "trial-full/gen_mfa_key.sh", g).returncode == 0 and g.read_text().startswith("ACL_MFA_KEY=")


def test_redirect_installer_is_idempotent_and_reversible(tmp_path):
    (tmp_path / "index.html").write_text("<html><head><title>x</title></head><body>b</body></html>\n")
    s = D / "access-control/scripts/install_mfa_redirect.sh"
    assert run(s, "install", tmp_path).returncode == 0 and run(s, "install", tmp_path).returncode == 0
    t = (tmp_path / "index.html").read_text()
    assert t.count("astai-mfa-redirect:begin") == 1 and t.index("astai-mfa-redirect:begin") < t.index("</head>") and "gw-mfa/" in t
    assert "http://" not in t and "https://" not in t                                          # no external request
    assert run(s, "remove", tmp_path).returncode == 0
    assert (tmp_path / "index.html").read_text() == "<html><head><title>x</title></head><body>b</body></html>\n"


@pytest.mark.parametrize("script", ["access-control/scripts/reset_mfa.sh", "access-control/scripts/install_mfa_redirect.sh", "trial-full/gen_mfa_key.sh"])
def test_new_scripts_parse_with_bash_and_have_no_gnu_only_constructs(script):
    assert run("bash", "-n", D / script).returncode == 0
    body = (D / script).read_text()
    assert "tail --pid" not in body and "readlink -f" not in body and "sed -i" not in body


def test_reset_script_never_puts_the_token_on_a_command_line():
    t = (D / "access-control/scripts/reset_mfa.sh").read_text()
    assert "X-Guard-Token" in t and "GUARD_STATUS_TOKEN_FILE" in t and "/_acl/mfa/reset" in t and "echo \"$TOKEN" not in t


def test_docs_cover_admin_delay_and_mfa():
    t = (D / "access-control/README_zh.md").read_text()
    for needle in ("OWC3-04", "ACL_ADMIN_DELAY_BASE_S", "ACL_MFA_KEY", "reset_mfa.sh", "LOGIN_THROTTLE", "MFA_ENROLLED", "殘餘"):
        assert needle in t, needle
    assert "gen_mfa_key.sh" in (D / "trial-macmini/README.md").read_text()
