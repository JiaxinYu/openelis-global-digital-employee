"""verify_omlx_kb_v1.sh: static checks, --help, --dry-run (HOME = tmp_path), usage errors, and the python helper against a
localhost stub oMLX.  Never runs a real oMLX, never downloads, synthetic data only."""
import ast
import os
import re
import shutil
import subprocess
import sys

import pytest

from helpers_v1 import KEY, VERIFY_HELPER, VERIFY_SH, write

IS_MAC = sys.platform == "darwin"


def run_sh(tmp_path, *args, env_extra=None):
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    env = dict(os.environ, HOME=str(home))
    env.update(env_extra or {})
    return subprocess.run(["bash", VERIFY_SH] + list(args), env=env, capture_output=True, text=True, timeout=60)


def test_bash_syntax():
    p = subprocess.run(["bash", "-n", VERIFY_SH], capture_output=True, text=True, timeout=20)
    assert p.returncode == 0, p.stderr


@pytest.mark.skipif(shutil.which("shellcheck") is None, reason="shellcheck not installed")
def test_shellcheck_clean():
    p = subprocess.run(["shellcheck", "-s", "bash", VERIFY_SH], capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stdout


def test_help_lists_exit_codes_and_flags(tmp_path):
    p = run_sh(tmp_path, "--help")
    assert p.returncode == 0
    for s in ("0  all OK", "1  WARN", "2  FAIL", "3  usage error", "4  no usable python", "--dry-run", "--download-models",
              "--omlx-url", "--omlx-key-file", "--embed-model", "--rerank-model", "--models-dir", "--report-dir"):
        assert s in p.stdout, s
    head = open(VERIFY_SH).read().split("set -u")[0]
    assert "Exit codes: 0 all OK | 1 WARN | 2 FAIL" in head and "3 usage error" in head and "4 no usable python" in head


def test_dry_run_plans_and_creates_nothing(tmp_path):
    p = run_sh(tmp_path, "--dry-run")
    assert p.returncode == 0, p.stdout + p.stderr
    for step in range(0, 7):
        assert "PLAN step %d:" % step in p.stdout
    assert "DRY-RUN RESULT: OK" in p.stdout and "UNVERIFIED" in p.stdout
    assert not (tmp_path / "home" / "astai-local-kb").exists()
    assert os.listdir(str(tmp_path / "home")) == []


def test_dry_run_custom_report_dir_not_created(tmp_path):
    rd = tmp_path / "reports"
    p = run_sh(tmp_path, "--dry-run", "--report-dir", str(rd), "--models-dir", str(tmp_path / "m"))
    assert p.returncode == 0 and not rd.exists() and str(rd) in p.stdout


def test_download_models_only_prints(tmp_path):
    p = run_sh(tmp_path, "--dry-run", "--download-models")
    assert p.returncode == 0
    assert "NOT run" in p.stdout and "huggingface-cli download" in p.stdout
    assert os.listdir(str(tmp_path / "home")) == []
    src = open(VERIFY_SH).read()
    # the download command only ever appears inside emit "..." strings (printed, never executed)
    for line in src.splitlines():
        if "huggingface-cli" in line and not line.lstrip().startswith("#"):
            assert line.strip().startswith('emit "'), line


@pytest.mark.parametrize("args", [["--bogus"], ["--omlx-url", "http://10.0.0.5:11711"], ["--omlx-url"],
                                  ["--embed-model", "bad model;rm"], ["--mem-warn-gb", "abc"]])
def test_usage_errors_exit_3(tmp_path, args):
    p = run_sh(tmp_path, "--dry-run", *args)
    assert p.returncode == 3, (args, p.stdout, p.stderr)


def test_no_python_exits_4(tmp_path):
    p = run_sh(tmp_path, "--report-dir", str(tmp_path / "r"), env_extra={"KBV_PYTHON": str(tmp_path / "no-such-python")})
    assert p.returncode == 4
    assert not (tmp_path / "r").exists()


def test_script_static_hygiene():
    src = open(VERIFY_SH).read()
    assert src.startswith("#!/bin/bash\n") and "\nset -u\n" in src
    assert not re.search(r"curl[^\n]*-d\s*@", src) and "--data-binary @" not in src
    for line in src.splitlines():
        code = line.split(" #")[0]
        assert not re.search(r"(echo|printf|emit|say)\b[^\n]*\$\{?OMLX_KEY", code), line      # never echoes the key variable
        assert not re.search(r"cat\s+\"?\$\{?OMLX_KEY", code), line
    code_only = "\n".join(l for l in src.splitlines() if not l.lstrip().startswith("#"))
    for bad in ("mapfile", "declare -A", "readlink -f", "<(", "sed -i", "rm -rf", "rm -f"):      # bash 3.2 / BSD; deletes nothing
        assert bad not in code_only, bad


def test_helper_python37_syntax():
    ast.parse(open(VERIFY_HELPER).read(), feature_version=(3, 7))


def _helper(stub, tmp_path, *extra):
    return subprocess.run([sys.executable, VERIFY_HELPER, "--omlx-url", stub.url, "--embed-model", "Qwen3-Embedding-0.6B-4bit-DWQ",
                           "--rerank-model", "Qwen3-Reranker-0.6B-4bit", "--latency-n", "3", "--timeout", "10"] + list(extra),
                          capture_output=True, text=True, timeout=120)


def test_helper_against_stub(stub_omlx, tmp_path):
    kf = str(tmp_path / "omlx.key")
    write(kf, KEY + "\n", 0o600)
    p = _helper(stub_omlx, tmp_path, "--omlx-key-file", kf)
    out = p.stdout
    assert p.returncode == 0, out + p.stderr
    assert "OK step1: GET /v1/models -> 200" in out
    assert "OK step2: POST /v1/embeddings -> 200, 2 vectors, dims 16" in out
    assert "OK step2: POST /v1/rerank -> 200" in out
    assert "OK step5: embeddings x3: min" in out and "UNVERIFIED" in out
    assert out.strip().splitlines()[-1].startswith("SUMMARY ")
    assert KEY not in out + p.stderr and "synthetic probe sentence" not in out
    assert stub_omlx.headers[0].get("authorization") == "Bearer " + KEY      # the key file is used, not shown
    sent = " ".join(str(b) for b in stub_omlx.bodies)
    assert "synthetic" in sent


def test_helper_endpoints_not_exposed(stub_omlx, tmp_path):
    stub_omlx.status = 404
    p = _helper(stub_omlx, tmp_path)
    assert "FAIL step2: POST /v1/embeddings -> HTTP 404: not exposed" in p.stdout
    assert "WARN step2: POST /v1/rerank -> HTTP 404: not exposed" in p.stdout
    assert "STUB-UPSTREAM" not in p.stdout


def test_helper_unreachable(tmp_path):
    from helpers_v1 import free_port

    class _U(object):
        url = "http://127.0.0.1:%d" % free_port()
    p = _helper(_U, tmp_path)
    assert "FAIL step1: oMLX not reachable" in p.stdout


def test_helper_refuses_non_loopback(tmp_path):
    p = subprocess.run([sys.executable, VERIFY_HELPER, "--omlx-url", "http://10.1.2.3:11711", "--embed-model", "a", "--rerank-model", "b"],
                       capture_output=True, text=True, timeout=20)
    assert p.returncode == 3 and "FAIL setup" in p.stdout


def test_full_run_with_stub_writes_report(stub_omlx, tmp_path):
    """Real (non-dry) run against the localhost stub with python forced via KBV_PYTHON; on Linux memory -> WARN."""
    rd = tmp_path / "reports"
    md = tmp_path / "models"
    (md / "models--mlx-community--Qwen3-Embedding-0.6B-4bit-DWQ").mkdir(parents=True)
    p = run_sh(tmp_path, "--omlx-url", stub_omlx.url, "--report-dir", str(rd), "--models-dir", str(md),
               env_extra={"KBV_PYTHON": sys.executable})
    reports = sorted(os.listdir(str(rd)))
    assert len(reports) == 1 and re.match(r"verify_report_\d{8}T\d{6}Z_v1\.txt$", reports[0])
    txt = open(str(rd / reports[0])).read()
    assert "OK step3: embedding model dir found" in txt and "WARN step3: no reranker model dir" in txt
    assert "RESULT:" in txt and KEY not in txt
    assert p.returncode in (1, 2) if not IS_MAC else p.returncode in (0, 1, 2)
    assert p.returncode == 1 or "FAIL step4" in txt      # WARN expected (reranker dir missing); FAIL only for real low memory
    # a second run never overwrites the first report
    p2 = run_sh(tmp_path, "--omlx-url", stub_omlx.url, "--report-dir", str(rd), "--models-dir", str(md),
                env_extra={"KBV_PYTHON": sys.executable})
    assert len(os.listdir(str(rd))) == 2 and open(str(rd / reports[0])).read() == txt
    assert p2.returncode in (1, 2)


@pytest.mark.skipif(not IS_MAC, reason="needs macOS tools (vm_stat, sysctl hw.memsize, PlistBuddy)")
def test_macos_memory_tools_reported(stub_omlx, tmp_path):
    p = _helper(stub_omlx, tmp_path)
    assert "free+inactive" in p.stdout and "memory headroom unknown" not in p.stdout
