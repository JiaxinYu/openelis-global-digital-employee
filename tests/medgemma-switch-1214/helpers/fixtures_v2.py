"""Fixtures for the medgemma-switch-1214 v2 deploy tests (imported by the *_v2 test modules; conftest.py / the v1 tests are unchanged).

built_v2     the REAL v2 build script -> temp dist (deploy-medgemma-gw_v2.tgz / deploy-medgemma-trial_v2.tgz) with a temp synthetic key; key never printed
shimbin_v2   docker = the FAITHFUL docker_shim_v2.py (in-container root /health answers like the real DE app: no assistant_ready), lsof / ifconfig shims
fastsleep    a `sleep` that returns at once (v1 scripts poll 21 x 3 s for an answer that never comes under the faithful shim)
site_v2 / site_v1f  a fake ~/astai-trial driven by the v2 / v1 trial package, both under the faithful shim
Synthetic data only; localhost mocks only."""
import json
import os
import subprocess
import sys

import pytest

HELPERS = os.path.dirname(os.path.abspath(__file__))
TESTS = os.path.dirname(HELPERS)
sys.path.insert(0, TESTS)

from conftest import PKG, Site, extract, fake_de_src, make_site, write  # noqa: E402

BUILD_V2 = os.path.join(PKG, "make_medgemma_switch_tarballs_v2.sh")
SANITIZER = ("def sanitize_audit_entry(entry, *, admin, settings=None):\n    return entry\n")


def fake_de_src_v2(root, with_local=True, with_sanitizer=True):
    fake_de_src(root, with_local=with_local)
    write(os.path.join(root, "app", "audit", "service.py"), SANITIZER if with_sanitizer else "def query_audit_logs(): pass\n")
    return root


@pytest.fixture(scope="session")
def built_v2(tmp_path_factory):
    base = tmp_path_factory.mktemp("build_v2")
    src = fake_de_src_v2(str(base / "de-src"))
    dist = str(base / "dist")
    keyf = str(base / "secrets" / "gw.key")
    env = dict(os.environ, W=str(base), OUT=dist, KEY_FILE=keyf, DE_SRC_DIR=src, TMPDIR=str(base))
    p = subprocess.run(["bash", BUILD_V2], env=env, capture_output=True, text=True, timeout=120)
    assert p.returncode == 0, p.stdout + p.stderr
    key = open(keyf).read().strip()
    return {"base": str(base), "dist": dist, "key_file": keyf, "key": key, "out": p.stdout + p.stderr, "src": src}


@pytest.fixture
def shimbin_v2(tmp_path):
    b = tmp_path / "shimbin_v2"
    b.mkdir()
    write(str(b / "docker"), '#!/bin/bash\nexec %s %s "$@"\n' % (sys.executable, os.path.join(HELPERS, "docker_shim_v2.py")), 0o755)
    write(str(b / "lsof"), '#!/bin/bash\nexec %s %s "$@"\n' % (sys.executable, os.path.join(HELPERS, "lsof_shim_v1.py")), 0o755)
    write(str(b / "ifconfig"), '#!/bin/bash\necho "lo0: flags=8049<UP,LOOPBACK,RUNNING,MULTICAST> mtu 16384"\necho "\tinet ${SHIM_IFCONFIG_IP:-127.0.0.1} netmask 0xff000000"\n', 0o755)
    return str(b)


@pytest.fixture
def fastsleep(tmp_path):
    b = tmp_path / "fastsleep"
    b.mkdir()
    write(str(b / "sleep"), "#!/bin/bash\nexit 0\n", 0o755)
    return str(b)


class SiteV2(Site):
    """Site of conftest.py with a selectable trial package (v1 or v2 tarball) and the v2 shim."""

    def __init__(self, tmp_path, built, shimbin, front, gw_url, pkgname="deploy-medgemma-trial_v2", extra_path=""):
        self.root = str(tmp_path)
        self.T, self.state = make_site(self.root)
        self.calls = os.path.join(self.root, "docker_calls.jsonl")
        self.pkg = os.path.join(extract(os.path.join(built["dist"], pkgname + ".tgz"), os.path.join(self.root, "pkg_" + pkgname)), pkgname)
        self.key = built["key"]
        self.outputs = []
        path = (extra_path + ":" if extra_path else "") + shimbin + ":" + os.environ["PATH"]
        self.env = dict(os.environ, PATH=path, HOME=os.path.join(self.root, "home"), TMPDIR=self.root,
                        ASTAI_DIR=self.T, SHIM_STATE=self.state, SHIM_LOG=self.calls, FRONT_URL=front.url,
                        LOCAL_LLM_BASE_URL=gw_url + "/v1", LOCK_TRIES="1", LOCK_SLEEP="0", WAIT_TRIES="2", HEALTH_TRIES="2", MG_READY_WAIT="2",
                        DE_HEALTH_SLEEP="0.05", DE_HEALTH_TRIES="5")
        self.env.pop("SHIM_HEALTH_MODE", None)
        os.makedirs(self.env["HOME"], exist_ok=True)

    def set_state(self, **kw):
        s = self.st()
        s.update(kw)
        json.dump(s, open(self.state, "w"))

    def leftovers_v1(self, tools="auto", knob=True, overlay=True, key=True, scripts=True, v1_pkg=None):
        """The files a failed / rolled back v1 apply may have left (synthetic)."""
        T = self.T
        if key:
            write(os.path.join(T, "secrets", "local_llm_key"), self.key + "\n", 0o600)
        if knob:
            write(os.path.join(T, "local-llm-1214.env"),
                  "# medgemma-switch-1214: non-secret settings (left by v1)\n# After an edit: /bin/bash ~/astai-trial/switch-llm_v1.sh local   (recreates only the DE api)\n"
                  "LOCAL_LLM_BASE_URL=%s\nLOCAL_LLM_MODEL=medgemma-2-26B-A4B-it-4bit\nLOCAL_LLM_TIMEOUT_SECONDS=75\nLOCAL_LLM_TOOLS=%s\n"
                  "LOCAL_LLM_FALLBACK_TO_AZURE=false\nLOCAL_LLM_PHI_REDACTION=on\n" % (self.env["LOCAL_LLM_BASE_URL"], tools), 0o644)
        if overlay:
            write(os.path.join(T, "compose.local-llm-1214.yml"), "# left by v1\nservices:\n  digital-employee-api:\n    environment:\n      LLM_PROVIDER: \"local_openai\"\n", 0o644)
        if scripts:
            src = v1_pkg or self.pkg
            for f in ("switch-llm_v1.sh", "rollback-medgemma-1214_v1.sh"):
                p = os.path.join(src, f)
                write(os.path.join(T, f), open(p).read() if os.path.exists(p) else "#!/bin/bash\n# stale v1 script (synthetic)\nexit 1\n", 0o755)

    def stale_tags(self):
        s = self.st()
        img = s["images"]["astai/digital-employee:arm64"]
        s["images"]["astai/digital-employee:pre-mg-1214-20261214-092926"] = img
        s["images"]["mg-de-build:20261214-092926"] = "sha256:" + "c" * 64
        json.dump(s, open(self.state, "w"))


@pytest.fixture
def site_v2(tmp_path, built_v2, shimbin_v2, front, gw_for_trial_v2):
    return SiteV2(tmp_path, built_v2, shimbin_v2, front, gw_for_trial_v2[0])


@pytest.fixture
def site_v1f(tmp_path, built, shimbin_v2, front, gw_for_trial, fastsleep):
    """the UNCHANGED v1 package under the faithful shim (sleep returns at once: v1 polls 21 x 3 s for "200 True")"""
    return SiteV2(tmp_path, built, shimbin_v2, front, gw_for_trial[0], pkgname="deploy-medgemma-trial_v1", extra_path=fastsleep)


@pytest.fixture
def gw_for_trial_v2(built_v2, omlx, tmp_path):
    import shutil
    from conftest import start_gateway
    kf = str(tmp_path / "gwkey_v2")
    shutil.copy(built_v2["key_file"], kf)
    os.chmod(kf, 0o600)
    p, url = start_gateway(kf, omlx.url, log_file=str(tmp_path / "gw_v2.log"))
    yield url, str(tmp_path / "gw_v2.log")
    p.terminate()
    p.wait(10)
