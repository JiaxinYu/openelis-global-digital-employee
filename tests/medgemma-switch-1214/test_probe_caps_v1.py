"""probe-caps_v1.py (read-only oMLX capability probe) against a mock oMLX with switchable capabilities, and its use as STEP 1 of
apply-gw_v1.sh (PROBE_ONLY=1 / SKIP_PROBE=1).  Synthetic prompts only; localhost only."""
import json
import os
import subprocess
import sys

import pytest

from conftest import PKG, free_port
from mock_omlx_caps_v1 import MockCaps
from test_gw_scripts_v1 import Gw

PROBE = os.path.join(PKG, "gw-32gb_v1", "probe-caps_v1.py")


def load_probe_module():
    import importlib.util
    spec = importlib.util.spec_from_file_location("probe_caps_v1", PROBE)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


PM = load_probe_module()
PROMPT_TEXTS = [PM.SYSTEM_PROMPT[:60], PM.SYSTEM_PROMPT[-60:], PM.Q_PLAIN, PM.Q_TOOL, PM.Q_NEG, PM.Q_IDENT, "TOOL PROTOCOL", "Hemolysis is the rupture"]


def probe(url, tmp_path):
    out = str(tmp_path / "caps.json")
    p = subprocess.run([sys.executable, "-I", PROBE, "--base", url, "--model", "medgemma-2-26B-A4B-it-4bit", "--out", out],
                       capture_output=True, text=True, timeout=240)
    j = json.load(open(out)) if os.path.exists(out) else None
    return p, j, out


@pytest.fixture
def caps():
    made = []

    def _m(**kw):
        m = MockCaps(**kw).start()
        made.append(m)
        return m

    yield _m
    for m in made:
        m.stop()


def no_prompt_text(p, out):
    blob = p.stdout + p.stderr + open(out).read()
    for t in PROMPT_TEXTS:
        assert t not in blob, t[:30]
    assert "溶血會讓" not in blob and "MedGemma, a model" not in blob      # no model reply text either


def test_system_prompt_is_realistic_length():
    assert 1700 <= len(PM.SYSTEM_PROMPT) <= 2000


def test_native_tools_supported(caps, tmp_path):
    m = caps(tools="native", stream=True)
    p, j, out = probe(m.url, tmp_path)
    assert p.returncode == 0, p.stdout + p.stderr
    assert j["tools"]["native_tool_calls"] == "yes" and j["tools"]["native"]["call_name"] == "run_analytics_template"
    assert len(j["tools"]["native"]["snippet"]) <= 60 and "lab_volume" in j["tools"]["native"]["snippet"]
    assert j["negative"] == dict(j["negative"], mode="native", ok=True)
    assert "text_json" not in j["tools"]      # no 2nd request needed
    assert j["recommend"]["LOCAL_LLM_TOOLS"] == "native"
    assert p.stdout.strip().splitlines()[-1].startswith("RECOMMEND LOCAL_LLM_TOOLS=native")
    assert j["plain"]["answered"] and j["plain"]["completion_tokens"] == 30 and j["plain"]["tok_per_s"] > 0
    assert j["streaming"]["supported"] and j["streaming"]["done_seen"] and j["streaming"]["chunks"] >= 4 and j["streaming"]["ttft_ms"] is not None
    assert j["identity"]["raw_model_names_itself"] == "no"
    assert j["models"]["model_listed"] and j["health"]["status"] == 200
    # every request respects the caps; read-only = only GET + chat completions
    assert all(b["max_tokens"] <= 300 for b in m.bodies)
    assert {x for x in m.methods} <= {("GET", "/health"), ("GET", "/v1/models"), ("POST", "/v1/chat/completions")}
    assert len(m.bodies) == 5      # plain, tools, negative, stream, identity - no retries
    no_prompt_text(p, out)


def test_tools_rejected_400_but_json_in_text_works(caps, tmp_path):
    m = caps(tools="reject400", text_json=True, names_itself=True)
    p, j, out = probe(m.url, tmp_path)
    assert p.returncode == 0
    assert j["tools"]["native"]["status"] == 400 and "HTTP 400" in j["tools"]["native"]["note"]
    assert j["tools"]["native_tool_calls"] == "text_json" and j["tools"]["text_json"]["valid"] and j["tools"]["text_json"]["fenced"]
    assert j["negative"]["mode"] == "prompt" and j["negative"]["ok"] is True
    assert j["recommend"]["LOCAL_LLM_TOOLS"] == "prompt"
    assert j["identity"]["raw_model_names_itself"] == "yes"
    no_prompt_text(p, out)


def test_neither_native_nor_text_json(caps, tmp_path):
    m = caps(tools="ignore", text_json=False)
    p, j, out = probe(m.url, tmp_path)
    assert p.returncode == 0
    assert j["tools"]["native_tool_calls"] == "none" and j["tools"]["text_json"]["valid"] is False
    assert j["negative"]["ok"] is None
    assert j["recommend"]["LOCAL_LLM_TOOLS"] == "auto"
    no_prompt_text(p, out)


def test_http_error_and_no_text_json(caps, tmp_path):
    m = caps(tools="reject400", text_json=False)
    p, j, out = probe(m.url, tmp_path)
    assert j["tools"]["native_tool_calls"] == "http_error" and j["recommend"]["LOCAL_LLM_TOOLS"] == "auto"


def test_native_but_negative_case_calls_a_tool(caps, tmp_path):
    m = caps(tools="greedy")
    p, j, out = probe(m.url, tmp_path)
    assert j["tools"]["native_tool_calls"] == "yes" and j["negative"]["ok"] is False
    assert j["recommend"]["LOCAL_LLM_TOOLS"] == "auto" and "negative case" in j["recommend"]["reason"]


def test_streaming_absent(caps, tmp_path):
    m = caps(tools="native", stream=False)
    p, j, out = probe(m.url, tmp_path)
    assert p.returncode == 0
    assert j["streaming"]["supported"] is False and j["streaming"]["done_seen"] is False and j["streaming"]["chunks"] == 0
    assert "streaming: absent" in p.stdout


def test_omlx_down_exit_2(tmp_path):
    p, j, out = probe("http://127.0.0.1:%d" % free_port(), tmp_path)
    assert p.returncode == 2 and j["reachable"] is False and "unreachable" in p.stdout
    assert p.stdout.strip().splitlines()[-1].startswith("RECOMMEND LOCAL_LLM_TOOLS=unknown")


def test_result_file_mode_600(caps, tmp_path):
    m = caps()
    p, j, out = probe(m.url, tmp_path)
    assert oct(os.stat(out).st_mode & 0o777) == "0o600"


# ---------------------------------------------------------------------------------------------- apply-gw_v1.sh integration
@pytest.fixture
def gwcaps(tmp_path, built, shimbin, caps):
    m = caps(tools="native")
    g = Gw(tmp_path, built, shimbin, m.url)
    yield g, m
    subprocess.run(["bash", os.path.join(g.pkg, "stop-gw_v1.sh")], env=g.env, capture_output=True, timeout=60)


def test_probe_only_changes_nothing_but_the_output_file(gwcaps):
    g, m = gwcaps
    home_parent = os.path.dirname(g.home)
    before = sorted(os.listdir(home_parent))
    p = g.run("apply-gw_v1.sh", env={"PROBE_ONLY": "1"})
    assert p.returncode == 0, p.stdout + p.stderr
    assert "RESULT: PROBE_ONLY done - nothing changed except" in p.stdout
    assert p.stdout.strip().splitlines()[-1].startswith("RECOMMEND LOCAL_LLM_TOOLS=native")
    files = [os.path.relpath(os.path.join(d, f), g.home) for d, _, fs in os.walk(g.home) for f in fs]
    assert len(files) == 1 and files[0].startswith("run/probe_caps_") and files[0].endswith(".json")
    assert sorted(os.listdir(home_parent)) == sorted(before + ["astai-medgemma-gw"])      # no lock dir left, nothing else
    assert not g.listening()
    assert all(b["max_tokens"] <= 300 for b in m.bodies)
    no_prompt_text(p, os.path.join(g.home, files[0]))


def test_probe_only_omlx_down(tmp_path, built, shimbin):
    g = Gw(tmp_path, built, shimbin, "http://127.0.0.1:%d" % free_port())
    p = g.run("apply-gw_v1.sh", env={"PROBE_ONLY": "1"})
    assert p.returncode == 2 and "not reachable" in p.stdout


def test_apply_runs_probe_first_and_prints_summary(gwcaps):
    g, m = gwcaps
    p = g.run("apply-gw_v1.sh")
    assert p.returncode == 0, p.stdout + p.stderr
    out = p.stdout
    i_probe = out.index("== capability probe of oMLX")
    i_key = out.index("PASS key file")
    i_start = out.index("PASS gateway started")
    assert i_probe < i_key < i_start
    assert "---- capability probe of oMLX (informational" in out
    assert out.strip().splitlines()[-1].startswith("RECOMMEND LOCAL_LLM_TOOLS=native")
    assert "RESULT: OK" in out
    g.no_key_anywhere()


def test_apply_skip_probe(gwcaps):
    g, m = gwcaps
    p = g.run("apply-gw_v1.sh", env={"SKIP_PROBE": "1"})
    assert p.returncode == 0 and "capability probe skipped (SKIP_PROBE=1)" in p.stdout
    assert not [f for f in os.listdir(os.path.join(g.home, "run")) if f.startswith("probe_caps_")]
    assert not any(b.get("tools") for b in m.bodies)      # only the smoke 'ping'


def test_probe_findings_never_block_install(tmp_path, built, shimbin, caps):
    m = caps(tools="reject400", text_json=False, stream=False, names_itself=True)
    g = Gw(tmp_path, built, shimbin, m.url)
    try:
        p = g.run("apply-gw_v1.sh")
        assert p.returncode == 0 and "RESULT: OK" in p.stdout and "RECOMMEND LOCAL_LLM_TOOLS=auto" in p.stdout
    finally:
        subprocess.run(["bash", os.path.join(g.pkg, "stop-gw_v1.sh")], env=g.env, capture_output=True, timeout=60)
