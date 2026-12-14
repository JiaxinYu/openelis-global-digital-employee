"""retention v2 1214: deploy/trial-full/rotate_db_backups_v1.sh (DB backup ROTATION on the host) + its deploy_all.sh hook + compose log rotation.

Runs the real bash script on a synthetic tree in tmp_path (files aged with os.utime).  No docker, no network, no real dump: every file is a few
bytes of synthetic text.  Bash 3.2 compatibility is checked statically (no GNU-only constructs) because the CI host runs a newer bash."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "deploy" / "trial-full" / "rotate_db_backups_v1.sh"
DEPLOY_ALL = REPO / "deploy" / "m3m4-package" / "deploy_all.sh"
BUILD_PKG = REPO / "deploy" / "m3m4-package" / "build_package.sh"
ROLLBACK_TPL = REPO / "deploy" / "m3m4-package" / "rollback_m3m4.sh.tpl"
CONTENT = "SYNTHETIC-DUMP-CONTENT-ZQX1214"            # never printed by the script
SECRET_LINE = "SYN_OTHER_SECRET=ZQXSECRET1214"         # another .env key: never printed


def write(p: Path, age_days: float, data: str = CONTENT) -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(data + "\n", encoding="utf-8")
    t = time.time() - age_days * 86400
    os.utime(p, (t, t))
    return p


def run(astai: Path, *args: str, env_extra=None, dir_arg=True):
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(astai.parent), "ASTAI_DIR": str(astai), "LC_ALL": "C"}
    env.update(env_extra or {})
    argv = ["bash", str(SCRIPT)] + (["--dir", str(astai / "backups")] if dir_arg else []) + list(args)
    return subprocess.run(argv, env=env, capture_output=True, text=True, timeout=60)


@pytest.fixture()
def tree(tmp_path):
    a = tmp_path / "astai"
    b = a / "backups"
    old, new = b / "pre-m3m4-20261101-101010", b / "pre-m3m4-20261213-101010"
    f = {
        "old_dump": write(old / "clinlims.dump", 10),
        "old_audit_in_pre": write(old / "oe_audit.dump", 10),
        "old_compose": write(old / "compose.mac.yml", 10),
        "old_env": write(old / ".env", 10, "SYN_KEY=synthetic"),
        "old_tgz": write(old / "de-service.tgz", 10),
        "old_state": write(old / "state.json", 10, "{}"),
        "old_nested": write(old / "sub" / "clinlims.dump", 10),             # deeper than one level: not a deploy_all backup
        "new_dump": write(new / "clinlims.dump", 0.5),
        "top_old_enc": write(b / "clinlims-manual-20261101.dump.enc", 20),
        "top_audit": write(b / "oe_audit-20261101-101010.dump", 400),
        "top_audit_enc": write(b / "oe_audit-20261101-101010.dump.enc", 400),
        "other_dir": write(b / "other" / "clinlims.dump", 10),               # not a pre-* directory
        "near_name": write(b / "pre-m3m4-20261101-101010" / "clinlims.dump.bak", 10),
        "outside": write(tmp_path / "outside" / "clinlims.dump", 30),
        "outside_dir_dump": write(tmp_path / "outside2" / "clinlims.dump", 30),
        "rollback": write(a / "rollback-m3m4.sh", 30, "#!/bin/sh"),
    }
    os.symlink(tmp_path / "outside2", b / "pre-evil")                         # a pre-* symlink leaving the backups dir
    os.symlink(f["outside"], old / "clinlims-link.dump")                       # a dump symlink pointing outside
    return {"astai": a, "backups": b, "files": f, "tmp": tmp_path}


def exists(p: Path) -> bool:
    return os.path.lexists(p)


# ====================================================================================================================== behaviour
def test_deletes_only_old_clinlims_dumps(tree):
    r = run(tree["astai"], "--days", "7")
    assert r.returncode == 0, r.stderr
    f = tree["files"]
    assert not exists(f["old_dump"]) and not exists(f["top_old_enc"])
    for k in ("old_audit_in_pre", "old_compose", "old_env", "old_tgz", "old_state", "old_nested", "new_dump", "top_audit", "top_audit_enc", "other_dir",
              "near_name", "outside", "outside_dir_dump", "rollback"):
        assert exists(f[k]), k
    assert os.path.islink(tree["backups"] / "pre-m3m4-20261101-101010" / "clinlims-link.dump") and os.path.islink(tree["backups"] / "pre-evil")
    out = r.stdout
    assert "deleted: pre-m3m4-20261101-101010/clinlims.dump" in out and "deleted: clinlims-manual-20261101.dump.enc" in out
    assert "deleted=2 would_delete=0 kept=1 refused_symlinks=2 failed=0" in out
    assert "refused symlink (not followed): pre-evil" in out and "refused symlink (not followed): pre-m3m4-20261101-101010/clinlims-link.dump" in out
    assert "restore-db" in out and "oe_audit" in out and "source: --days" in out
    assert CONTENT not in out + r.stderr


def test_dry_run_deletes_nothing_then_real_run_is_idempotent(tree):
    before = sorted(str(p) for p in tree["tmp"].rglob("*"))
    r = run(tree["astai"], "--days", "7", "--dry-run")
    assert r.returncode == 0 and sorted(str(p) for p in tree["tmp"].rglob("*")) == before
    assert "would delete: pre-m3m4-20261101-101010/clinlims.dump" in r.stdout and "deleted=0 would_delete=2" in r.stdout
    assert run(tree["astai"], "--days", "7").returncode == 0
    again = run(tree["astai"], "--days", "7")
    assert again.returncode == 0 and "deleted=0 would_delete=0 kept=1" in again.stdout


def test_json_output(tree):
    r = run(tree["astai"], "--days", "7", "--json")
    assert r.returncode == 0, r.stderr
    d = json.loads(r.stdout)
    assert d["status"] == "ok" and d["days"] == 7 and d["days_source"] == "--days" and d["dry_run"] is False
    assert sorted(d["deleted"]) == ["clinlims-manual-20261101.dump.enc", "pre-m3m4-20261101-101010/clinlims.dump"]
    assert (d["deleted_count"], d["would_delete_count"], d["kept"], d["refused_symlinks"], d["failed"]) == (2, 0, 1, 2, 0)
    assert d["dir"] == os.path.realpath(tree["backups"]) and "restore-db" in d["note"]
    dry = json.loads(run(tree["astai"], "--days", "1", "--dry-run", "--json").stdout)
    # the 2 old dumps are gone; the 12-hour-old dump is not older than 1 day
    assert dry["dry_run"] is True and dry["would_delete"] == [] and dry["would_delete_count"] == 0 and dry["deleted"] == [] and dry["kept"] == 1
    assert exists(tree["files"]["new_dump"])


def test_one_day_boundary(tmp_path):
    a = tmp_path / "astai"
    young = write(a / "backups" / "pre-m3m4-a" / "clinlims.dump", 1 - 1 / 24)          # 23 h
    old = write(a / "backups" / "pre-m3m4-b" / "clinlims.dump", 1 + 1 / 24)            # 25 h
    r = run(a, "--days", "1")
    assert r.returncode == 0 and exists(young) and not exists(old)


@pytest.mark.parametrize("bad", ["0", "366", "abc", "7.5", "-1", "", "1e2", "0x10", " ", "3651"])
def test_bad_days_exit_2_and_nothing_deleted(tree, bad):
    r = run(tree["astai"], "--days", bad)
    assert r.returncode == 2 and exists(tree["files"]["old_dump"]), (bad, r.stdout, r.stderr)


def test_bad_arguments_and_unsafe_dirs(tree, tmp_path):
    assert run(tree["astai"], "--bogus").returncode == 2
    assert run(tree["astai"], "--days").returncode == 2
    assert run(tree["astai"], "--dir", dir_arg=False).returncode == 2
    afile = write(tmp_path / "plainfile", 0)
    assert run(tree["astai"], "--dir", str(afile), dir_arg=False).returncode == 2
    r = run(tree["astai"], "--dir", "/", "--days", "1", "--dry-run", dir_arg=False)
    assert r.returncode == 2 and "refusing" in r.stderr
    missing = run(tree["astai"], "--dir", str(tmp_path / "nope"), dir_arg=False)
    assert missing.returncode == 0 and "nothing to rotate" in missing.stdout
    assert json.loads(run(tree["astai"], "--dir", str(tmp_path / "nope"), "--json", dir_arg=False).stdout)["status"] == "no_backup_dir"
    assert exists(tree["files"]["old_dump"])


def test_default_dir_is_astai_backups(tree):
    r = run(tree["astai"], "--days", "7", dir_arg=False)
    assert r.returncode == 0 and not exists(tree["files"]["old_dump"])


# ====================================================================================================================== days resolution
def _one(tmp_path, age):
    a = tmp_path / "astai"
    return a, write(a / "backups" / "pre-m3m4-x" / "clinlims.dump", age)


def test_default_is_7_days(tmp_path):
    a, f = _one(tmp_path, 5)
    r = run(a)
    assert r.returncode == 0 and exists(f) and "days=7 (source: default)" in r.stdout
    os.utime(f, (time.time() - 8 * 86400,) * 2)
    assert run(a).returncode == 0 and not exists(f)


def test_env_file_value_only_that_key_is_read(tmp_path):
    a, f = _one(tmp_path, 5)
    (a / ".env").write_text(f"# synthetic\n{SECRET_LINE}\nexport DB_BACKUP_RETENTION_DAYS=\"3\"   # comment\nOTHER=1\n", encoding="utf-8")
    r = run(a)
    assert r.returncode == 0 and not exists(f) and "days=3 (source: env-file)" in r.stdout
    assert "ZQXSECRET1214" not in r.stdout + r.stderr and "SYN_OTHER_SECRET" not in r.stdout + r.stderr
    (a / ".env").write_text(f"{SECRET_LINE}\nDB_BACKUP_RETENTION_DAYS=abc\n", encoding="utf-8")
    bad = run(a)
    assert bad.returncode == 2 and "ZQXSECRET1214" not in bad.stdout + bad.stderr


def test_environment_beats_env_file(tmp_path):
    a, f = _one(tmp_path, 5)
    (a / ".env").write_text("DB_BACKUP_RETENTION_DAYS=3\n", encoding="utf-8")
    r = run(a, env_extra={"DB_BACKUP_RETENTION_DAYS": "30"})
    assert r.returncode == 0 and exists(f) and "days=30 (source: env)" in r.stdout
    assert run(a, env_extra={"DB_BACKUP_RETENTION_DAYS": "0"}).returncode == 2 and exists(f)


def _stub(tmp_path, body: str) -> str:
    p = tmp_path / "stub_retention_cmd.sh"
    p.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
    p.chmod(0o755)
    return f"sh {p}"


def test_service_value_through_de_retention_cmd_beats_env(tmp_path):
    a, f = _one(tmp_path, 5)
    cmd = _stub(tmp_path, "echo 'some log line' >&2; echo 2")
    r = run(a, env_extra={"DB_BACKUP_RETENTION_DAYS": "30", "DE_RETENTION_CMD": cmd})
    assert r.returncode == 0 and not exists(f) and "days=2 (source: service)" in r.stdout and "some log line" not in r.stdout + r.stderr


@pytest.mark.parametrize("body", ["exit 1", "echo junk", "echo 0", "echo 400", "echo 7; exit 3", "echo ''"])
def test_failing_or_junk_de_retention_cmd_falls_through(tmp_path, body):
    a, f = _one(tmp_path, 5)
    r = run(a, env_extra={"DB_BACKUP_RETENTION_DAYS": "4", "DE_RETENTION_CMD": _stub(tmp_path, body)})
    assert r.returncode == 0 and not exists(f) and "days=4 (source: env)" in r.stdout and "DE_RETENTION_CMD gave no usable value" in r.stderr


def test_days_argument_beats_everything(tmp_path):
    a, f = _one(tmp_path, 5)
    r = run(a, "--days", "10", env_extra={"DB_BACKUP_RETENTION_DAYS": "1", "DE_RETENTION_CMD": _stub(tmp_path, "echo 1")})
    assert r.returncode == 0 and exists(f) and "days=10 (source: --days)" in r.stdout


def test_runs_from_a_zsh_login_shell_as_bash_script(tree):
    zsh = shutil.which("zsh")
    if not zsh:
        pytest.skip("zsh not installed")
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(tree["tmp"]), "ASTAI_DIR": str(tree["astai"])}
    r = subprocess.run([zsh, "-l", "-c", f"bash {SCRIPT} --days 7 --dry-run"], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and "would_delete=2" in r.stdout


# ====================================================================================================================== static: portability + hook
def test_script_is_bash_3_2_and_bsd_compatible():
    src = SCRIPT.read_text(encoding="utf-8")
    code = "\n".join(ln for ln in src.splitlines() if not ln.lstrip().startswith("#"))
    for bad in (r"declare\s+-A", r"\bmapfile\b", r"\breadarray\b", r"\$\{\w+,,", r"\$\{\w+\^\^", r"\[\[\s+-v", r"-delete\b", r"\bstat\s+-c", r"\bdate\s+-d",
                r"\bsed\s+-i", r"readlink\s+-f", r"xargs\s+-r", r"grep\s+-P", r"\bfind\s+-L", r"-printf\b", r"\blocal\s+-n", r"(^|[;&|]\s*)source\s", r"^\s*\.\s"):
        assert not re.search(bad, code, re.M), bad
    assert "-type f" in code and "-maxdepth 1" in code and "oe_audit" in src
    r = subprocess.run(["bash", "-n", str(SCRIPT)], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr


def test_deploy_all_hook_is_non_fatal_and_only_after_success():
    src = DEPLOY_ALL.read_text(encoding="utf-8")
    assert subprocess.run(["bash", "-n", str(DEPLOY_ALL)], capture_output=True, timeout=30).returncode == 0
    assert subprocess.run(["bash", "-n", str(BUILD_PKG)], capture_output=True, timeout=30).returncode == 0
    # call sites = rotate_backups used as a command (not the definition, not `rec rotate_backups ...` record lines, not comments)
    calls = [ln for ln in src.splitlines()
             if not ln.lstrip().startswith("#") and re.search(r"(^|[;&|]|then|else|do)\s*rotate_backups\s*(\|\||;|&&|$)", ln)]
    assert len(calls) == 1 and 'STATUS="success"' in calls[0] and "rotate_backups || true; finish" in calls[0], calls
    fn = src[src.index("rotate_backups(){"):src.index("# ---------------------------------------------------------------- 6. rollback")]
    assert '[ -f "$rs" ] ||' in fn and "return 0" in fn and "failstep" not in fn and "do_rollback" not in fn
    assert not re.search(r"(^|[;&|{]\s*)exit\b", fn, re.M)                  # never exits the deploy
    assert "--dir \"$ASTAI_DIR/backups\"" in fn and "app.maintenance.backup_retention --get" in fn
    assert fn.index("rotate_db_backups_v1.sh") < fn.index("bash \"$rs\"")
    b = BUILD_PKG.read_text(encoding="utf-8")
    assert 'cp "$REPO/deploy/trial-full/rotate_db_backups_v1.sh" "$P/"' in b and "README_zh.md rotate_db_backups_v1.sh payload" in b
    t = ROLLBACK_TPL.read_text(encoding="utf-8")
    assert "clinlims.dump is missing" in t


# ====================================================================================================================== compose: log rotation, env passthrough, no WAL
COMPOSE = [REPO / "docker-compose.digital-employee.yml", REPO / "deploy" / "trial-macmini" / "compose.mac.yml", REPO / "deploy" / "trial-full" / "compose.full.yml"]


@pytest.mark.parametrize("path", COMPOSE, ids=lambda p: p.name)
def test_compose_de_api_log_rotation_and_retention_env(path):
    yaml = pytest.importorskip("yaml")
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    svc = doc["services"]
    api = svc["digital-employee-api"]
    assert api["logging"] == {"driver": "json-file", "options": {"max-size": "${DE_LOG_MAX_SIZE:-10m}", "max-file": "${DE_LOG_MAX_FILE:-3}"}}
    assert [n for n, s in svc.items() if isinstance(s, dict) and "logging" in s] == ["digital-employee-api"]       # no other service changed
    env = api["environment"]
    for line in ("DB_BACKUP_RETENTION_DAYS=${DB_BACKUP_RETENTION_DAYS:-7}", "SNOMED_CONTENT_RETENTION_DAYS=${SNOMED_CONTENT_RETENTION_DAYS:-30}",
                 "LOCAL_KB_CONTENT_RETENTION_DAYS=${LOCAL_KB_CONTENT_RETENTION_DAYS:-7}"):
        assert line in env
    raw = path.read_text(encoding="utf-8")
    assert not re.search(r"archive_mode|archive_command|wal_level|pg_basebackup|primary_conninfo", raw)
