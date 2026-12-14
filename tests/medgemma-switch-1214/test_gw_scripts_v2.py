"""deploy-medgemma-gw_v2 (apply-gw_v2.sh + py3-select_v2.sh) - defect 4 of the v1 run: the 32GB Mac has no Xcode Command Line Tools, /usr/bin/python3
is only a stub (running it pops the "install developer tools" dialog), so v1 failed on python3 and on the python-based CIDR / key checks.

Simulated with a FAKE macOS layout (UNAME_S=Darwin, a fake xcode-select, a stub SYS_PY3 that records whether it was ever run, and a fake oMLX bundle
~/astai-lisdisc-eval/omlx-app/oMLX.app/Contents/Resources/Python/cpython-3.11/bin/python3 that records PYTHONHOME and then runs the real python).
The real gateway binds 127.0.0.1 (test-only), lsof / ifconfig shims, mock oMLX.  Never touches a real oMLX, launchd or a tailnet address."""
import hashlib
import os
import socket
import subprocess
import sys

import pytest

from conftest import extract, write
from fixtures_v2 import built_v2  # noqa: F401  (fixture)

OMLX_REL = "astai-lisdisc-eval/omlx-app/oMLX.app/Contents/Resources/Python/cpython-3.11"


class GwV2(object):
    def __init__(self, tmp_path, built, shimbin, upstream, pkgname="deploy-medgemma-gw_v2"):
        self.root = str(tmp_path)
        self.pkg = os.path.join(extract(os.path.join(built["dist"], pkgname + ".tgz"), os.path.join(self.root, "pkg_" + pkgname)), pkgname)
        self.homedir = os.path.join(self.root, "home")
        self.home = os.path.join(self.homedir, "astai-medgemma-gw")
        self.port = free_port()
        self.key = built["key"]
        self.fp = hashlib.sha256(self.key.encode()).hexdigest()[:8]
        self.outputs = []
        self.macbin = os.path.join(self.root, "macbin")
        os.makedirs(self.macbin, exist_ok=True)
        self.stub = os.path.join(self.root, "usr_bin_python3_stub")
        self.stub_marker = os.path.join(self.root, "STUB_WAS_RUN")
        write(self.stub, "#!/bin/bash\ntouch '%s'\necho 'xcode-select: note: No developer tools were found, requesting install.' >&2\nexit 1\n" % self.stub_marker, 0o755)
        self.pylog = os.path.join(self.root, "fake_omlx_python.log")
        self.env = dict(os.environ, PATH=self.macbin + ":" + shimbin + ":" + os.environ["PATH"], HOME=self.homedir, GW_HOME=self.home,
                        BIND_IP="127.0.0.1", GW_PORT=str(self.port), UPSTREAM=upstream, UNAME_S="Darwin", SYS_PY3=self.stub, FAKE_PY_LOG=self.pylog)
        for k in ("PY3", "OMLX_PY_DIR", "PY3_WRAP"):
            self.env.pop(k, None)
        os.makedirs(self.homedir, exist_ok=True)
        self.xcode(False)

    def xcode(self, installed, path=None):
        """fake xcode-select: -p fails without the CLT (never a dialog), prints the developer dir with them"""
        if installed:
            d = path or os.path.join(self.root, "CommandLineTools")
            os.makedirs(d, exist_ok=True)
            write(os.path.join(self.macbin, "xcode-select"), "#!/bin/bash\n[ \"$1\" = -p ] && { echo '%s'; exit 0; }\nexit 1\n" % d, 0o755)
        else:
            write(os.path.join(self.macbin, "xcode-select"), "#!/bin/bash\necho 'xcode-select: error: unable to get active developer directory' >&2\nexit 2\n", 0o755)

    def omlx_bundle(self, version_ok=True):
        """fake oMLX cpython-3.11 layout under the fake HOME (the default OMLX_PY_DIR)"""
        d = os.path.join(self.homedir, OMLX_REL)
        os.makedirs(os.path.join(d, "lib", "python3.11"), exist_ok=True)
        real = sys.executable if version_ok else "/bin/false"
        write(os.path.join(d, "bin", "python3"),
              "#!/bin/bash\necho \"PYTHONHOME=${PYTHONHOME:-<unset>} ARGS=$*\" >> \"$FAKE_PY_LOG\"\nunset PYTHONHOME\nexec '%s' \"$@\"\n" % real, 0o755)
        return d

    def run(self, script, *args, **kw):
        env = dict(self.env)
        env.update(kw.get("env", {}))
        for k in kw.get("unset", ()):
            env.pop(k, None)
        p = subprocess.run(["bash", script if os.path.isabs(script) else os.path.join(self.pkg, script)] + list(args), env=env,
                           capture_output=True, text=True, timeout=180)
        self.outputs.append(p.stdout + p.stderr)
        return p

    def listening(self):
        try:
            socket.create_connection(("127.0.0.1", self.port), 0.5).close()
            return True
        except OSError:
            return False

    def pylog_lines(self):
        return open(self.pylog).read().splitlines() if os.path.exists(self.pylog) else []

    def no_key_anywhere(self):
        for o in self.outputs:
            assert self.key not in o
        for d, _, files in os.walk(self.root):
            for f in files:
                if f.startswith("gw.key") or f == "gw.key" or "/secret" in d or f.startswith("gwkey"):
                    continue
                p = os.path.join(d, f)
                try:
                    assert self.key not in open(p, errors="replace").read(), p
                except (IsADirectoryError, PermissionError):
                    pass


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


@pytest.fixture
def gw2(tmp_path, built_v2, shimbin, omlx):
    g = GwV2(tmp_path, built_v2, shimbin, omlx.url)
    yield g
    subprocess.run(["bash", os.path.join(g.pkg, "stop-gw_v1.sh")], env=g.env, capture_output=True, timeout=60)


def test_no_clt_uses_the_omlx_python_and_never_runs_the_stub(gw2):
    od = gw2.omlx_bundle()
    p = gw2.run("apply-gw_v2.sh", env={"DRY_RUN": "1"})
    assert p.returncode == 0 and "DRY_RUN RESULT: OK - nothing was modified" in p.stdout, p.stdout + p.stderr
    wrap = os.path.join(gw2.pkg, "work", "py3-omlx_v2.sh")
    assert "PASS python3 3.%d: oMLX bundled cpython %s/bin/python3 via %s (PYTHONHOME=%s)" % (sys.version_info[1], od, wrap, od) in p.stdout
    for line in ("PASS bind address 127.0.0.1 is a tailnet / loopback address", "PASS package key file present (64 hex; fingerprint %s)" % gw2.fp):
        assert line in p.stdout, p.stdout                                                   # the two python-based checks that failed in v1
    assert not os.path.exists(gw2.home) and not gw2.listening()
    # the wrapper: PYTHONHOME = the cpython-3.11 dir (two levels above bin/python3), exec of the bundled binary
    w = open(wrap).read()
    assert "export PYTHONHOME='%s'" % od in w and "exec '%s/bin/python3' \"$@\"" % od in w
    calls = [l for l in gw2.pylog_lines() if l.startswith("PYTHONHOME=")]          # (a multi-line -c script continues on the following log lines)
    homes = {l.split()[0] for l in calls}
    assert len(calls) >= 3 and homes == {"PYTHONHOME=%s" % od}, homes
    # the real apply: the gateway process itself is started with the selected interpreter
    p = gw2.run("apply-gw_v2.sh")
    assert p.returncode == 0 and "RESULT: OK" in p.stdout, p.stdout + p.stderr
    assert gw2.listening()
    assert any("mg_gateway_v1.py --bind 127.0.0.1 --port %d" % gw2.port in l for l in gw2.pylog_lines()), gw2.pylog_lines()
    assert "python3 used: oMLX bundled cpython" in p.stdout
    assert not os.path.exists(gw2.stub_marker)                                                 # the stub (= the install dialog) was never triggered
    # re-runnable: the same gateway keeps running
    pid = open(os.path.join(gw2.home, "run", "mg_gateway.pid")).read().strip()
    p = gw2.run("apply-gw_v2.sh")
    assert p.returncode == 0 and "ALREADY APPLIED" in p.stdout and "FAIL" not in p.stdout, p.stdout
    assert open(os.path.join(gw2.home, "run", "mg_gateway.pid")).read().strip() == pid
    gw2.no_key_anywhere()


def test_no_clt_and_no_omlx_python_fails_fast_naming_both_ways(gw2):
    for extra in ({"DRY_RUN": "1"}, {}, {"PROBE_ONLY": "1"}):
        p = gw2.run("apply-gw_v2.sh", env=extra)
        assert p.returncode == 2, p.stdout
        assert "FAIL python3: no usable python3 >= 3.8" in p.stdout and "xcode-select --install" in p.stdout and "PY3=" in p.stdout
        assert "RESULT: STOP - nothing was changed" in p.stdout
        assert len([l for l in p.stdout.splitlines() if l.startswith("FAIL")]) == 1                    # ONE clear message, nothing else attempted
    assert not os.path.exists(gw2.home) and not os.path.exists(gw2.stub_marker) and not gw2.listening()


def test_clt_installed_uses_the_system_python(gw2, tmp_path):
    gw2.xcode(True)
    sys_py = str(tmp_path / "usr_bin_python3_real")
    os.symlink(sys.executable, sys_py)
    p = gw2.run("apply-gw_v2.sh", env={"DRY_RUN": "1", "SYS_PY3": sys_py})
    assert p.returncode == 0 and "PASS python3 3.%d: %s" % (sys.version_info[1], sys_py) in p.stdout, p.stdout
    assert not os.path.exists(os.path.join(gw2.pkg, "work"))


def test_clt_but_too_old_system_python_falls_back_to_omlx(gw2, tmp_path):
    gw2.xcode(True)
    old = str(tmp_path / "py37")
    write(old, "#!/bin/bash\ncase \"$*\" in *version_info*) echo 3.7 ;; esac\nexit 0\n", 0o755)
    od = gw2.omlx_bundle()
    p = gw2.run("apply-gw_v2.sh", env={"DRY_RUN": "1", "SYS_PY3": old})
    assert p.returncode == 0 and "oMLX bundled cpython %s/bin/python3" % od in p.stdout, p.stdout


def test_stub_is_not_run_even_when_xcode_select_lies_about_a_missing_dir(gw2):
    gw2.xcode(True, path=os.path.join(gw2.root, "CommandLineTools"))
    os.rmdir(os.path.join(gw2.root, "CommandLineTools"))                                     # xcode-select -p names a dir that does not exist
    p = gw2.run("apply-gw_v2.sh", env={"DRY_RUN": "1"})
    assert p.returncode == 2 and not os.path.exists(gw2.stub_marker)


def test_explicit_py3_wins_and_a_broken_one_is_named(gw2):
    gw2.omlx_bundle()
    p = gw2.run("apply-gw_v2.sh", env={"DRY_RUN": "1", "PY3": sys.executable})
    assert p.returncode == 0 and "PASS python3 3.%d: PY3=%s (set explicitly)" % (sys.version_info[1], sys.executable) in p.stdout
    assert gw2.pylog_lines() == []                                                              # the oMLX python was not used
    p = gw2.run("apply-gw_v2.sh", env={"DRY_RUN": "1", "PY3": "/nonexistent/python3"})
    assert p.returncode == 2 and "FAIL python3: PY3=/nonexistent/python3 does not run as python >= 3.8" in p.stdout


def test_v1_workaround_wrapper_still_works_as_py3(gw2, tmp_path):
    """PY3=~/astai-pkg/py3-omlx_v1.sh (what was used on the real Mac) - same shape as the generated wrapper"""
    od = gw2.omlx_bundle()
    w = str(tmp_path / "py3-omlx_v1.sh")
    write(w, "#!/bin/bash\nexport PYTHONHOME='%s'\nexec '%s/bin/python3' \"$@\"\n" % (od, od), 0o755)
    p = gw2.run("apply-gw_v2.sh", env={"DRY_RUN": "1", "PY3": w})
    assert p.returncode == 0 and "PY3=%s (set explicitly)" % w in p.stdout, p.stdout


@pytest.mark.parametrize("content,ok", [("{k}", True), ("{k}\n", True), ("{k}\r\n", True), ("{k}\n\n", False), (" {k}\n", False), ("{k}x\n", False)])
def test_key_format_check_through_the_selected_python(gw2, content, ok):
    gw2.omlx_bundle()
    kp = os.path.join(gw2.pkg, "secret", "gw.key")
    os.chmod(kp, 0o600)
    with open(kp, "w", newline="") as f:
        f.write(content.format(k=gw2.key))
    mf = os.path.join(gw2.pkg, "MANIFEST.sha256")
    lines = [l for l in open(mf) if "secret/gw.key" not in l]
    open(mf, "w").writelines(lines)
    p = gw2.run("apply-gw_v2.sh", env={"DRY_RUN": "1"})
    if ok:
        assert p.returncode == 0 and "PASS package key file present (64 hex; fingerprint %s)" % gw2.fp in p.stdout, p.stdout
    else:
        assert p.returncode == 2 and "package secret/gw.key is not a 64-hex key" in p.stdout
    assert gw2.key not in p.stdout + p.stderr


def test_v2_is_rerunnable_over_the_running_v1_gateway(tmp_path, built, built_v2, shimbin, omlx):
    """on the real Mac the gateway already runs (started by apply-gw_v1.sh with PY3=py3-omlx_v1.sh, same key): apply-gw_v2.sh only re-checks it"""
    assert built["key"] != built_v2["key"]
    g1 = GwV2(tmp_path / "a", built, shimbin, omlx.url, pkgname="deploy-medgemma-gw_v1")
    try:
        import shutil
        p = g1.run("apply-gw_v1.sh", env={"PY3": sys.executable})
        assert p.returncode == 0 and g1.listening(), p.stdout
        pid = open(os.path.join(g1.home, "run", "mg_gateway.pid")).read().strip()
        v2 = GwV2(tmp_path / "b", built_v2, shimbin, omlx.url)
        kp = os.path.join(v2.pkg, "secret", "gw.key")              # in reality both packages carry the same shared key (the build reuses KEY_FILE)
        os.chmod(kp, 0o600)
        shutil.copy(built["key_file"], kp)
        mf = os.path.join(v2.pkg, "MANIFEST.sha256")
        open(mf, "w").writelines([l for l in open(mf) if "secret/gw.key" not in l])
        v2.homedir, v2.home, v2.port = g1.homedir, g1.home, g1.port
        v2.env.update(HOME=g1.homedir, GW_HOME=g1.home, GW_PORT=str(g1.port))
        v2.omlx_bundle()
        p = v2.run("apply-gw_v2.sh")
        assert p.returncode == 0 and "ALREADY APPLIED" in p.stdout and "FAIL" not in p.stdout, p.stdout
        assert open(os.path.join(g1.home, "run", "mg_gateway.pid")).read().strip() == pid and g1.listening()
        assert not os.path.exists(v2.stub_marker)
    finally:
        subprocess.run(["bash", os.path.join(g1.pkg, "stop-gw_v1.sh")], env=g1.env, capture_output=True, timeout=60)


def test_explicit_py3_full_cycle(gw2):
    """the v1 cycle (apply / already applied / stop / re-apply / rollback --purge) with PY3 given"""
    env = {"PY3": sys.executable}
    p = gw2.run("apply-gw_v2.sh", env=env)
    assert p.returncode == 0 and "RESULT: OK" in p.stdout and "fingerprint %s" % gw2.fp in p.stdout, p.stdout
    for line in ("PASS unauthenticated GET /v1/models -> 401", "PASS authenticated GET /v1/models -> 200", "PASS gateway listens on 127.0.0.1:%d only" % gw2.port):
        assert line in p.stdout
    assert gw2.run("apply-gw_v2.sh", env=env).stdout.count("ALREADY APPLIED") == 1
    p = gw2.run(os.path.join(gw2.home, "stop-gw_v1.sh"))
    assert p.returncode == 0 and not gw2.listening()
    assert gw2.run("apply-gw_v2.sh", env=env).returncode == 0 and gw2.listening()
    p = gw2.run(os.path.join(gw2.home, "rollback-gw_v1.sh"), "--purge")
    assert p.returncode == 0 and "ROLLBACK OK" in p.stdout and not os.path.exists(gw2.home)
    gw2.no_key_anywhere()
