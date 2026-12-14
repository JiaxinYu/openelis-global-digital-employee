"""deploy-medgemma-gw_v1 scripts (apply-gw / stop-gw / rollback-gw) with lsof / ifconfig shims, the real gateway bound to 127.0.0.1
(test-only bind) and a mock oMLX.  Never touches a real oMLX, launchd or a tailnet address."""
import hashlib
import os
import socket
import stat
import subprocess
import sys

import pytest

from conftest import extract, free_port


class Gw(object):
    def __init__(self, tmp_path, built, shimbin, upstream):
        self.root = str(tmp_path)
        self.pkg = os.path.join(extract(os.path.join(built["dist"], "deploy-medgemma-gw_v1.tgz"), os.path.join(self.root, "pkg")), "deploy-medgemma-gw_v1")
        self.home = os.path.join(self.root, "home", "astai-medgemma-gw")
        self.port = free_port()
        self.key = built["key"]
        self.fp = hashlib.sha256(self.key.encode()).hexdigest()[:8]
        self.outputs = []
        self.env = dict(os.environ, PATH=shimbin + ":" + os.environ["PATH"], HOME=os.path.join(self.root, "home"), GW_HOME=self.home,
                        BIND_IP="127.0.0.1", GW_PORT=str(self.port), UPSTREAM=upstream, PY3=sys.executable)
        os.makedirs(os.path.join(self.root, "home"), exist_ok=True)

    def run(self, script, *args, **kw):
        env = dict(self.env)
        env.update(kw.get("env", {}))
        p = subprocess.run(["bash", script if os.path.isabs(script) else os.path.join(self.pkg, script)] + list(args), env=env,
                           capture_output=True, text=True, timeout=120)
        self.outputs.append(p.stdout + p.stderr)
        return p

    def listening(self):
        try:
            socket.create_connection(("127.0.0.1", self.port), 0.5).close()
            return True
        except OSError:
            return False

    def no_key_anywhere(self):
        for o in self.outputs:
            assert self.key not in o
        for d, _, files in os.walk(self.home):
            for f in files:
                if f.startswith("gw.key"):
                    continue
                assert self.key not in open(os.path.join(d, f), errors="replace").read(), f


@pytest.fixture
def gwpkg(tmp_path, built, shimbin, omlx):
    g = Gw(tmp_path, built, shimbin, omlx.url)
    yield g
    subprocess.run(["bash", os.path.join(g.pkg, "stop-gw_v1.sh")], env=g.env, capture_output=True, timeout=60)


def test_dry_run_no_change(gwpkg):
    p = gwpkg.run("apply-gw_v1.sh", env={"DRY_RUN": "1"})
    assert p.returncode == 0 and "DRY_RUN RESULT: OK - nothing was modified" in p.stdout, p.stdout
    assert "PASS oMLX answers" in p.stdout and "PASS tailnet IP 127.0.0.1 present" in p.stdout and "PASS port %d free" % gwpkg.port in p.stdout
    assert not os.path.exists(gwpkg.home) and not gwpkg.listening()
    assert gwpkg.fp in p.stdout
    gwpkg.no_key_anywhere()


def test_dry_run_stop_when_omlx_down(gwpkg):
    p = gwpkg.run("apply-gw_v1.sh", env={"DRY_RUN": "1", "UPSTREAM": "http://127.0.0.1:%d" % free_port()})
    assert p.returncode == 2 and "oMLX does not answer" in p.stdout and "nothing was modified" in p.stdout


def test_dry_run_stop_when_ip_absent_or_lan(gwpkg):
    p = gwpkg.run("apply-gw_v1.sh", env={"DRY_RUN": "1", "SHIM_IFCONFIG_IP": "192.0.2.7"})
    assert p.returncode == 2 and "is not on any interface" in p.stdout
    p = gwpkg.run("apply-gw_v1.sh", env={"DRY_RUN": "1", "BIND_IP": "192.168.1.5"})
    assert p.returncode == 2 and "not a tailnet" in p.stdout


def test_apply_smoke_already_applied_stop_rollback(gwpkg):
    p = gwpkg.run("apply-gw_v1.sh")
    assert p.returncode == 0, p.stdout + p.stderr
    out = p.stdout
    for line in ("PASS unauthenticated GET /v1/models -> 401", "PASS authenticated GET /v1/models -> 200", "PASS authenticated tiny chat",
                 "PASS gateway listens on 127.0.0.1:%d only" % gwpkg.port, "PASS no key in the gateway logs", "RESULT: OK"):
        assert line in out, out
    assert "fingerprint %s" % gwpkg.fp in out
    assert all(l.startswith(("PASS ", "FAIL ", "[gw]", "RESULT:", "NOTE:", "PROBE ", "RECOMMEND ", "---- capability probe")) for l in out.splitlines() if l), out
    kf = os.path.join(gwpkg.home, "gw.key")
    assert stat.S_IMODE(os.stat(kf).st_mode) == 0o600 and open(kf).read().strip() == gwpkg.key
    assert stat.S_IMODE(os.stat(gwpkg.home).st_mode) == 0o700
    assert gwpkg.listening()
    log = open(os.path.join(gwpkg.home, "logs", "mg_gateway.log")).read()
    assert "status=401" in log and "ping" not in log and gwpkg.key not in log
    # idempotent
    p = gwpkg.run("apply-gw_v1.sh")
    assert p.returncode == 0 and "ALREADY APPLIED" in p.stdout and "FAIL" not in p.stdout, p.stdout
    # stop: port closed, key kept
    p = gwpkg.run(os.path.join(gwpkg.home, "stop-gw_v1.sh"))
    assert p.returncode == 0 and "PASS port %d closed" % gwpkg.port in p.stdout
    assert not gwpkg.listening() and os.path.exists(kf) and not os.path.exists(os.path.join(gwpkg.home, "run", "mg_gateway.pid"))
    # re-apply after stop (key reused), then rollback --purge
    assert gwpkg.run("apply-gw_v1.sh").returncode == 0 and gwpkg.listening()
    p = gwpkg.run("rollback-gw_v1.sh", "--purge")
    assert p.returncode == 0 and "ROLLBACK OK" in p.stdout
    assert not os.path.exists(gwpkg.home) and not gwpkg.listening()
    gwpkg.no_key_anywhere()


def test_existing_different_key_stops_unless_replace(gwpkg):
    os.makedirs(gwpkg.home)
    kf = os.path.join(gwpkg.home, "gw.key")
    with open(kf, "w") as f:
        f.write("e" * 64 + "\n")
    os.chmod(kf, 0o600)
    p = gwpkg.run("apply-gw_v1.sh")
    assert p.returncode == 2 and "REPLACE_KEY=1" in p.stdout and not gwpkg.listening()
    assert open(kf).read().strip() == "e" * 64
    p = gwpkg.run("apply-gw_v1.sh", env={"REPLACE_KEY": "1"})
    assert p.returncode == 0, p.stdout
    assert open(kf).read().strip() == gwpkg.key
    assert any(f.startswith("gw.key.prev-") for f in os.listdir(gwpkg.home))
    gwpkg.no_key_anywhere()


def test_generates_key_when_package_has_none(gwpkg):
    os.unlink(os.path.join(gwpkg.pkg, "secret", "gw.key"))
    mf = os.path.join(gwpkg.pkg, "MANIFEST.sha256")
    lines = [l for l in open(mf) if "secret/gw.key" not in l]
    open(mf, "w").writelines(lines)
    p = gwpkg.run("apply-gw_v1.sh")
    assert p.returncode == 0, p.stdout
    k = open(os.path.join(gwpkg.home, "gw.key")).read().strip()
    assert len(k) == 64 and k != gwpkg.key and k not in p.stdout + p.stderr


def test_smoke_failure_stops_gateway(gwpkg):
    p = gwpkg.run("apply-gw_v1.sh", env={"INJECT_FAIL": "smoke"})
    assert p.returncode == 3 and "RESULT: FAILED" in p.stdout
    assert not gwpkg.listening()


def test_port_taken_by_other_process_stops(gwpkg):
    s = socket.socket()
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("127.0.0.1", gwpkg.port))
    s.listen(1)
    try:
        p = gwpkg.run("apply-gw_v1.sh")
        assert p.returncode == 2 and "in use by something else" in p.stdout
    finally:
        s.close()


def test_stop_does_not_kill_foreign_pid(gwpkg):
    os.makedirs(os.path.join(gwpkg.home, "run"))
    other = subprocess.Popen(["sleep", "30"])
    try:
        with open(os.path.join(gwpkg.home, "run", "mg_gateway.pid"), "w") as f:
            f.write("%d\n" % other.pid)
        p = gwpkg.run("stop-gw_v1.sh")
        assert "NOT mg_gateway_v1.py - not killed" in p.stdout
        assert other.poll() is None
    finally:
        other.kill()
        other.wait()
