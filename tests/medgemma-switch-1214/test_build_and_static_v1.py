"""Build script end-to-end (temp dist, synthetic key) + static checks of every shell script (bash -n, macOS bash 3.2 / BSD userland
patterns, shellcheck when installed)."""
import hashlib
import os
import re
import shutil
import stat
import subprocess
import tarfile

import pytest

from conftest import BUILD, PKG

SCRIPTS = sorted(
    os.path.join(d, f) for d, _, fs in os.walk(PKG) for f in fs if f.endswith(".sh")
) + [os.path.join(PKG, "trial-16gb_v1", "lib", "synth_v1.sh")]
SCRIPTS = sorted(set(SCRIPTS))
MAC_SCRIPTS = [s for s in SCRIPTS if not s.endswith("make_medgemma_switch_tarballs_v1.sh")]      # the build script runs on the box

# bash >= 4 / GNU-only constructs that break on macOS /bin/bash 3.2 + BSD userland
FORBIDDEN = [
    (r"\bmapfile\b|\breadarray\b", "mapfile/readarray"),
    (r"\$\{[A-Za-z_][A-Za-z0-9_]*(,,|\^\^|,|\^)\}", "case modification ${x,,}"),
    (r"\bdeclare\s+-[A-Za-z]*A|\blocal\s+-[A-Za-z]*A|\btypeset\s+-A", "associative arrays"),
    (r"\b(local|declare)\s+-n\b", "namerefs"),
    (r"\bsed\s+(-[a-zA-Z]*\s+)*-i\b", "sed -i"),
    (r"\breadlink\s+-f\b", "readlink -f"),
    (r"(^|[;&|(]\s*)timeout\s+\d", "GNU timeout"),
    (r"\bdate\s+(-[a-zA-Z]+\s+)*-d\b", "date -d"),
    (r"\bstat\s+-c\b", "stat -c"),
    (r"\btail\s+--pid\b", "tail --pid"),
    (r"\bgrep\s+(-[a-zA-Z]+\s+)*-[a-zA-Z]*P", "grep -P"),
    (r"\$EPOCH(REAL)?TIME|\$\{EPOCH", "EPOCHREALTIME"),
    (r"\bwait\s+-n\b", "wait -n"),
    (r"\bcoproc\b", "coproc"),
    (r"\$\{[A-Za-z_]+@[QEPAa]\}", "${x@Q}"),
    (r";;&|;&\s*$", "case fallthrough"),
    (r"&>>", "&>>"),
    (r"\|&", "|&"),
    (r"\bfind\b[^\n]*-printf\b", "find -printf"),
    (r"\bxargs\s+(-[a-zA-Z]+\s+)*-r\b", "xargs -r"),
    (r"\bsort\s+(-[a-zA-Z]+\s+)*-V\b", "sort -V"),
]


def strip_comments(text):
    out = []
    for ln in text.splitlines():
        s = ln.lstrip()
        if s.startswith("#"):
            continue
        out.append(ln)
    return "\n".join(out)


@pytest.mark.parametrize("path", SCRIPTS, ids=lambda p: os.path.relpath(p, PKG))
def test_bash_n(path):
    p = subprocess.run(["bash", "-n", path], capture_output=True, text=True)
    assert p.returncode == 0, p.stderr


@pytest.mark.parametrize("path", MAC_SCRIPTS, ids=lambda p: os.path.relpath(p, PKG))
def test_bash32_bsd_compatible(path):
    text = strip_comments(open(path).read())
    bad = [name for rx, name in FORBIDDEN if re.search(rx, text, re.M)]
    assert not bad, bad


@pytest.mark.parametrize("path", SCRIPTS, ids=lambda p: os.path.relpath(p, PKG))
def test_shellcheck_if_available(path):
    sc = shutil.which("shellcheck")
    if not sc:
        pytest.skip("shellcheck not installed on this box")
    p = subprocess.run([sc, "-S", "error", "-s", "bash", path], capture_output=True, text=True)
    assert p.returncode == 0, p.stdout


@pytest.mark.parametrize("path", MAC_SCRIPTS, ids=lambda p: os.path.relpath(p, PKG))
def test_no_secret_echo_patterns(path):
    """no script prints a key file or a key variable"""
    text = strip_comments(open(path).read())
    assert not re.search(r"\bcat\s+[^|;]*(gw\.key|local_llm_key|llm_api_key)\b(?!\.)", text.replace('"', "")), "cat of a key file"
    assert not re.search(r"echo\s+[^\n]*\$(KEY|key)\b", text)


def test_build_end_to_end(built):
    dist = built["dist"]
    key = built["key"]
    names = sorted(os.listdir(dist))
    assert names == ["deploy-medgemma-gw_v1.tgz", "deploy-medgemma-gw_v1.tgz.sha256", "deploy-medgemma-trial_v1.tgz", "deploy-medgemma-trial_v1.tgz.sha256"]
    assert key not in built["out"]
    fp = hashlib.sha256(key.encode()).hexdigest()[:8]
    assert "key fingerprint %s" % fp in built["out"]
    assert stat.S_IMODE(os.stat(built["key_file"]).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(os.path.dirname(built["key_file"])).st_mode) == 0o700
    for t, keyname in (("deploy-medgemma-gw_v1", "gw.key"), ("deploy-medgemma-trial_v1", "local_llm_key")):
        tgz = os.path.join(dist, t + ".tgz")
        assert stat.S_IMODE(os.stat(tgz).st_mode) == 0o600
        sha = hashlib.sha256(open(tgz, "rb").read()).hexdigest()
        assert open(tgz + ".sha256").read().split()[0] == sha and sha in built["out"]
        with tarfile.open(tgz) as tf:
            m = tf.getmember("%s/secret/%s" % (t, keyname))
            assert stat.S_IMODE(m.mode) == 0o600
            assert tf.extractfile(m).read().strip().decode() == key
            man = tf.extractfile("%s/MANIFEST.sha256" % t).read().decode()
            assert key not in man and ("./secret/%s" % keyname) in man
            assert hashlib.sha256(tf.extractfile(m).read()).hexdigest() in man
            ver = tf.extractfile("%s/VERSION" % t).read().decode()
            assert fp in ver and key not in ver
            names_in = tf.getnames()
            assert not any("__pycache__" in n for n in names_in)
            if t.endswith("trial_v1"):
                for need in ("payload/de-app/core/config.py", "payload/de-build/Dockerfile", "payload/migrations/001_init.sql",
                             "apply.sh", "switch-llm_v1.sh", "rollback-medgemma-1214_v1.sh", "start.sh", "wait.sh", "lib/mg_verify_v1.py",
                             "lib/mg_conn_v1.py", "lib/synth_v1.sh", "lib/result_v1.py", "RUNBOOK.md", "README.md"):
                    assert "%s/%s" % (t, need) in names_in, need
            else:
                for need in ("mg_gateway_v1.py", "probe-caps_v1.py", "apply-gw_v1.sh", "stop-gw_v1.sh", "rollback-gw_v1.sh", "RUNBOOK.md", "README.md"):
                    assert "%s/%s" % (t, need) in names_in, need


def test_build_refuses_overwrite_and_reuses_key(built):
    env = dict(os.environ, W=built["base"], OUT=built["dist"], KEY_FILE=built["key_file"], DE_SRC_DIR=built["src"], TMPDIR=built["base"])
    before = open(os.path.join(built["dist"], "deploy-medgemma-gw_v1.tgz"), "rb").read()
    p = subprocess.run(["bash", BUILD], env=env, capture_output=True, text=True, timeout=120)
    assert p.returncode != 0 and "not overwriting" in p.stderr
    assert open(os.path.join(built["dist"], "deploy-medgemma-gw_v1.tgz"), "rb").read() == before
    out2 = os.path.join(built["base"], "dist2")
    p = subprocess.run(["bash", BUILD], env=dict(env, OUT=out2), capture_output=True, text=True, timeout=120)
    assert p.returncode == 0 and "reusing the shared key" in p.stdout and built["key"] not in p.stdout + p.stderr
    with tarfile.open(os.path.join(out2, "deploy-medgemma-trial_v1.tgz")) as tf:
        assert tf.extractfile("deploy-medgemma-trial_v1/secret/local_llm_key").read().strip().decode() == built["key"]
    assert not [d for d in os.listdir(built["base"]) if d.startswith("mg1214-build.")]      # the stage with key copies is removed


def test_build_refuses_payload_without_local_provider(built, tmp_path):
    from conftest import fake_de_src
    src = fake_de_src(str(tmp_path / "src"), with_local=False)
    env = dict(os.environ, W=str(tmp_path), OUT=str(tmp_path / "d"), KEY_FILE=str(tmp_path / "s" / "k"), DE_SRC_DIR=src, TMPDIR=str(tmp_path))
    p = subprocess.run(["bash", BUILD], env=env, capture_output=True, text=True, timeout=120)
    assert p.returncode != 0 and "no local_openai provider" in p.stderr
    assert not os.path.exists(str(tmp_path / "d"))


def test_secrets_and_dist_are_outside_the_repo():
    text = open(BUILD).read()
    assert 'W="${W:-/workspace/medgemma-switch-1214}"' in text and 'OUT="${OUT:-$W/dist}"' in text and 'KEY_FILE="${KEY_FILE:-$W/secrets/gw.key}"' in text
    repo = os.path.abspath(os.path.join(PKG, "..", ".."))
    assert not os.path.commonpath([repo, "/workspace/medgemma-switch-1214/dist"]) == repo
    for d, _, fs in os.walk(PKG):
        for f in fs:
            assert not f.endswith((".tgz", ".key")) and f != "local_llm_key", os.path.join(d, f)
