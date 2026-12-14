"""Fixtures for the medgemma-switch-1214 deploy tests.  Synthetic data only; localhost mocks only; no docker, no network host.

The packages are built with the REAL build script (make_medgemma_switch_tarballs_v1.sh) into a temp dist dir with a temp synthetic key
(never the operator's /workspace/medgemma-switch-1214/secrets).  Key values are only compared / grepped, never printed."""
import json
import os
import shutil
import socket
import subprocess
import sys
import tarfile
import time

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "helpers"))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
PKG = os.path.join(REPO, "deploy", "medgemma-switch-1214")
GW_PY = os.path.join(PKG, "gw-32gb_v1", "mg_gateway_v1.py")
BUILD = os.path.join(PKG, "make_medgemma_switch_tarballs_v1.sh")
MODEL = "medgemma-2-26B-A4B-it-4bit"

from mocks_v1 import MockFront, MockOmlx  # noqa: E402


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def write(path, text, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)
    if mode is not None:
        os.chmod(path, mode)


def fake_de_src(root, with_local=True):
    """A minimal DE source tree with the files the packages look for (synthetic)."""
    write(os.path.join(root, "app", "main.py"), "app = None\n")
    write(os.path.join(root, "app", "core", "config.py"), "PROVIDERS = ['mock', 'azure_openai'%s]\n" % (", 'local_openai'" if with_local else ""))
    write(os.path.join(root, "app", "llm", "factory.py"), "# %s\n" % ("local_openai provider" if with_local else "no local"))
    write(os.path.join(root, "app", "llm", "prompt_policy.py"), "POLICY = 1\n")
    write(os.path.join(root, "app", "privacy", "disclosure_guard.py"), "MODES = ('enforce', 'shadow', 'off')\n")
    write(os.path.join(root, "migrations", "001_init.sql"), "select 1;\n")
    for f in ("Dockerfile", "requirements.txt", "requirements.lock.txt", "entrypoint.sh"):
        write(os.path.join(root, f), "# synthetic %s\n" % f)
    return root


@pytest.fixture(scope="session")
def built(tmp_path_factory):
    """Runs the real build script once: dist/*.tgz + key file (temp, synthetic)."""
    base = tmp_path_factory.mktemp("build")
    src = fake_de_src(str(base / "de-src"))
    dist = str(base / "dist")
    keyf = str(base / "secrets" / "gw.key")
    env = dict(os.environ, W=str(base), OUT=dist, KEY_FILE=keyf, DE_SRC_DIR=src, TMPDIR=str(base))
    p = subprocess.run(["bash", BUILD], env=env, capture_output=True, text=True, timeout=120)
    assert p.returncode == 0, p.stdout + p.stderr
    key = open(keyf).read().strip()
    return {"base": str(base), "dist": dist, "key_file": keyf, "key": key, "out": p.stdout + p.stderr, "src": src}


def extract(tgz, dest):
    os.makedirs(dest, exist_ok=True)
    with tarfile.open(tgz) as t:
        if sys.version_info >= (3, 12):
            t.extractall(dest, filter="tar")
        else:
            t.extractall(dest)
    return dest


@pytest.fixture
def omlx():
    m = MockOmlx().start()
    yield m
    m.stop()


@pytest.fixture
def front():
    m = MockFront("ok").start()
    yield m
    m.stop()


def start_gateway(key_file, upstream, port=None, extra=(), log_file=None):
    port = port or free_port()
    args = [sys.executable, GW_PY, "--bind", "127.0.0.1", "--port", str(port), "--upstream", upstream, "--key-file", key_file] + list(extra)
    if log_file:
        args += ["--log-file", log_file]
    p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", port), 0.2).close()
            return p, "http://127.0.0.1:%d" % port
        except OSError:
            if p.poll() is not None:
                break
            time.sleep(0.05)
    p.kill()
    raise RuntimeError("gateway did not start: %s" % (p.stderr.read() if p.stderr else ""))


@pytest.fixture
def shimbin(tmp_path):
    """bin dir with docker / ifconfig / lsof stand-ins (recording calls)."""
    b = tmp_path / "shimbin"
    b.mkdir()
    write(str(b / "docker"), '#!/bin/bash\nexec %s %s "$@"\n' % (sys.executable, os.path.join(HERE, "helpers", "docker_shim_v1.py")), 0o755)
    write(str(b / "lsof"), '#!/bin/bash\nexec %s %s "$@"\n' % (sys.executable, os.path.join(HERE, "helpers", "lsof_shim_v1.py")), 0o755)
    write(str(b / "ifconfig"), '#!/bin/bash\necho "lo0: flags=8049<UP,LOOPBACK,RUNNING,MULTICAST> mtu 16384"\necho "\tinet ${SHIM_IFCONFIG_IP:-127.0.0.1} netmask 0xff000000"\n', 0o755)
    return str(b)


# ---------------------------------------------------------------------------------------------------------------- trial site
API_SVC = "digital-employee-api"


def make_site(root):
    """A fake ~/astai-trial with the files the trial package hashes / replaces, and the docker shim state of a healthy Azure stack."""
    T = os.path.join(root, "astai-trial")
    write(os.path.join(T, ".env"), "LLM_PROVIDER=azure_openai\nLLM_MODEL=gpt-6-luna\nBRIDGE_SHARED_SECRET=synthetic-bridge-secret\n")
    write(os.path.join(T, "secrets", "llm_api_key"), "synthetic-azure-key-not-real\n", 0o600)
    write(os.path.join(T, "compose.mac.yml"), "name: oe-full\nservices: {}\n")
    write(os.path.join(T, "compose.owasp-1211.yml"), "services: {}\n")
    write(os.path.join(T, "compose.mfa-1211.yml"), "services: {}\n")
    write(os.path.join(T, "acl", "acl.conf"), "synthetic\n")
    write(os.path.join(T, "nginx-full.conf"), "events {}\n")
    write(os.path.join(T, "de-service", "app", "main.py"), "app = 'old'\n")
    write(os.path.join(T, "de-service", "app", "privacy", "disclosure_guard.py"), "MODES = ('enforce', 'shadow', 'off')  # old\n")
    write(os.path.join(T, "de-service", "app", "llm", "lang.py"), "x = 1\n")
    for f in ("Dockerfile", "requirements.lock.txt"):
        write(os.path.join(T, "de-service", f), "# synthetic %s\n" % f)
    os.makedirs(os.path.join(T, "logs"))
    base_files = [os.path.join(T, f) for f in ("compose.mac.yml", "compose.owasp-1211.yml", "compose.mfa-1211.yml")]
    labels = {"com.docker.compose.project": "oe-full", "com.docker.compose.project.config_files": ",".join(base_files),
              "com.docker.compose.project.environment_file": os.path.join(T, ".env"), "com.docker.compose.project.working_dir": T}
    api_env = {"BRIDGE_SHARED_SECRET": "synthetic-bridge-secret", "LLM_PROVIDER": "azure_openai", "LLM_MODEL": "gpt-6-luna",
               "LLM_BASE_URL": "https://synthetic.example.invalid/openai", "LLM_API_KEY_FILE": "/run/secrets/llm_api_key", "DEPLOYMENT_PRIVACY_MODE": "dev_hybrid"}
    img = "sha256:" + "a" * 64

    def ct(name, svc, env, image_ref="astai/digital-employee:arm64"):
        lb = dict(labels)
        lb["com.docker.compose.service"] = svc
        return {"id": name + "-id0", "image_ref": image_ref, "image_id": img, "running": True, "health": "healthy", "labels": lb, "env": dict(env), "networks": ["oe-full_default"]}

    state = {
        "base_files": base_files, "api_service": API_SVC,
        "base_env": {API_SVC: api_env, "de-bridge": {"BRIDGE_SHARED_SECRET": "synthetic-bridge-secret"}},
        "images": {"astai/digital-employee:arm64": img, "itechuw/gw:x": "sha256:" + "b" * 64},
        "containers": {
            "oe-full-access-gateway-1": ct("gw", "access-gateway", {"ACL_MFA": "off", "GUARD_STATUS_TOKEN": "synthetic"}, "itechuw/gw:x"),
            "oe-full-digital-employee-api-1": ct("api", API_SVC, api_env),
            "oe-full-de-bridge-1": ct("br", "de-bridge", {"BRIDGE_SHARED_SECRET": "synthetic-bridge-secret"}),
            "oe-full-db.openelis.org-1": ct("db", "db.openelis.org", {}, "itechuw/gw:x"),
        },
        "spool": "absent", "chain": "t|100", "fail": {},
    }
    write(os.path.join(root, "shim_state.json"), json.dumps(state, indent=1))
    return T, os.path.join(root, "shim_state.json")


class Site(object):
    def __init__(self, tmp_path, built, shimbin, front, gw_url):
        self.root = str(tmp_path)
        self.T, self.state = make_site(self.root)
        self.calls = os.path.join(self.root, "docker_calls.jsonl")
        self.pkg = os.path.join(extract(os.path.join(built["dist"], "deploy-medgemma-trial_v1.tgz"), os.path.join(self.root, "pkg")), "deploy-medgemma-trial_v1")
        self.key = built["key"]
        self.outputs = []
        self.env = dict(os.environ, PATH=shimbin + ":" + os.environ["PATH"], HOME=os.path.join(self.root, "home"), TMPDIR=self.root,
                        ASTAI_DIR=self.T, SHIM_STATE=self.state, SHIM_LOG=self.calls, FRONT_URL=front.url,
                        LOCAL_LLM_BASE_URL=gw_url + "/v1", LOCK_TRIES="1", LOCK_SLEEP="0", WAIT_TRIES="2", HEALTH_TRIES="2", MG_READY_WAIT="2")
        os.makedirs(self.env["HOME"], exist_ok=True)

    def run(self, script, *args, **kw):
        env = dict(self.env)
        env.update(kw.pop("env", {}))
        path = script if os.path.isabs(script) else os.path.join(self.pkg, script)
        p = subprocess.run(["bash", path] + list(args), env=env, capture_output=True, text=True, timeout=kw.pop("timeout", 240))
        self.outputs.append(p.stdout + p.stderr)
        return p

    def st(self):
        return json.load(open(self.state))

    def set_fail(self, **kw):
        s = self.st()
        s["fail"].update(kw)
        json.dump(s, open(self.state, "w"))

    def api(self):
        return self.st()["containers"]["oe-full-digital-employee-api-1"]

    def docker_calls(self):
        if not os.path.exists(self.calls):
            return []
        return [json.loads(l) for l in open(self.calls)]

    def clear_calls(self):
        if os.path.exists(self.calls):
            os.unlink(self.calls)

    def tree(self, exclude=("logs",)):
        """{relpath: bytes} of the site (logs excluded)."""
        out = {}
        for d, dirs, files in os.walk(self.T):
            rel = os.path.relpath(d, self.T)
            if rel.split(os.sep)[0] in exclude:
                continue
            for f in files:
                p = os.path.join(d, f)
                out[os.path.relpath(p, self.T)] = open(p, "rb").read()
        return out

    def result(self, name="medgemma_1214_result.json"):
        return json.load(open(os.path.join(self.T, "logs", name)))


@pytest.fixture
def gw_for_trial(built, omlx, tmp_path):
    kf = str(tmp_path / "gwkey")
    shutil.copy(built["key_file"], kf)
    os.chmod(kf, 0o600)
    p, url = start_gateway(kf, omlx.url, log_file=str(tmp_path / "gw.log"))
    yield url, str(tmp_path / "gw.log")
    p.terminate()
    p.wait(10)


@pytest.fixture
def site(tmp_path, built, shimbin, front, gw_for_trial):
    return Site(tmp_path, built, shimbin, front, gw_for_trial[0])
