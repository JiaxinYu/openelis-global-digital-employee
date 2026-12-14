"""deploy-medgemma-trial_v1 scripts on a FAKE ~/astai-trial with a docker shim (state in JSON), a mock front URL and the REAL
mg_gateway_v1.py (127.0.0.1) in front of a mock oMLX.  The package under test is the tarball produced by the real build script."""
import json
import os
import stat
import subprocess

from conftest import MockFront, free_port

MUTATING = ("build", "tag", "rmi")


def regen_manifest(pkg):
    import hashlib
    lines = []
    for d, _, files in os.walk(pkg):
        for f in files:
            p = os.path.join(d, f)
            rel = "./" + os.path.relpath(p, pkg)
            if rel != "./MANIFEST.sha256":
                lines.append("%s  %s" % (hashlib.sha256(open(p, "rb").read()).hexdigest(), rel))
    with open(os.path.join(pkg, "MANIFEST.sha256"), "w") as f:
        f.write("\n".join(sorted(lines, key=lambda x: x.split("  ", 1)[1])) + "\n")


def mutating_calls(site):
    out = []
    for c in site.docker_calls():
        if c and c[0] in MUTATING:
            out.append(c)
        if c and c[0] == "compose" and "up" in c:
            out.append(c)
    return out


def assert_no_key_anywhere(site, built, extra_files=()):
    key = built["key"]
    for o in site.outputs:
        assert key not in o
    for d, _, files in os.walk(site.T):
        for f in files:
            p = os.path.join(d, f)
            if p.endswith(os.path.join("secrets", "local_llm_key")) or p.endswith(os.path.join("files", "sec")):
                continue      # the key's own installed file / its backup copy
            assert key.encode() not in open(p, "rb").read(), p
    if os.path.exists(site.calls):
        assert key not in open(site.calls).read()
    for p in extra_files:
        if os.path.exists(p):
            assert key not in open(p).read(), p


def test_dry_run_makes_no_change(site, built):
    before = site.tree()
    st0 = site.st()
    p = site.run("apply.sh", env={"DRY_RUN": "1"})
    assert p.returncode == 0, p.stdout + p.stderr
    assert "DRY_RUN RESULT: OK - nothing was modified" in p.stdout
    assert "PASS  DE network reaches the gateway" in p.stdout
    assert site.tree() == before
    assert site.st() == st0
    assert mutating_calls(site) == []
    r = site.result("medgemma_1214_dryrun.json")
    assert r["status"] == "dry_run_ok" and r["dry_run"] is True
    assert set(os.listdir(os.path.join(site.T, "logs"))) == {"medgemma_1214_dryrun.json"}
    assert_no_key_anywhere(site, built)


def test_preflight_stop_when_gateway_unreachable(site, built):
    before = site.tree()
    st0 = site.st()
    dead = "http://127.0.0.1:%d/v1" % free_port()
    for dry in ("1", "0"):
        p = site.run("apply.sh", env={"DRY_RUN": dry, "LOCAL_LLM_BASE_URL": dead})
        assert p.returncode == 2, p.stdout
        assert "nothing was" in p.stdout and "FALLBACK ADVICE" in p.stdout and "RUNBOOK section 6" in p.stdout
        assert "cannot use the gateway" in p.stdout
    assert site.tree() == before
    assert site.st() == st0
    assert mutating_calls(site) == []
    assert site.result()["status"] == "stopped_nothing_changed"
    assert not os.path.exists(os.path.join(site.T, ".deploy.lock"))


def test_preflight_stop_on_wrong_key(site, built, tmp_path):
    """the gateway answers 401 for the package key -> STOP, nothing changed"""
    kp = os.path.join(site.pkg, "secret", "local_llm_key")
    os.chmod(kp, 0o600)
    with open(kp, "w") as f:
        f.write("f" * 64 + "\n")
    p = site.run("apply.sh", env={"DRY_RUN": "1"})
    assert p.returncode == 2
    assert "MANIFEST" in p.stdout      # the changed key file is caught by the manifest too
    assert mutating_calls(site) == []


def test_apply_ok_order_files_and_invariants(site, built):
    t0 = site.tree()
    p = site.run("apply.sh")
    assert p.returncode == 0, p.stdout[-4000:] + p.stderr
    assert "RESULT: OK" in p.stdout
    r = site.result()
    assert r["status"] == "ok" and r["checks_failed"] == []
    assert r["steps"] == ["lock", "preflight", "connectivity preflight", "backup", "build DE image", "DE tree, secret, knob file, overlay, image",
                          "recreate DE api + de-bridge (running compose files + overlay)", "verify", "verify: synthetic accounts through the site", "done"]
    assert r["provider"] == {"before": "azure_openai", "after": "local_openai"}
    assert set(r["timings_ms"]) == {"plain_zh", "tool_question", "disclosure_zh-TW", "disclosure_en"}
    # docker call order: probe run -> pre tag -> build -> image check -> tag image -> compose up (with overlay)
    calls = site.docker_calls()
    idx = lambda pred: next(i for i, c in enumerate(calls) if pred(c))      # noqa: E731
    i_probe = idx(lambda c: c[0] == "run" and "-" in c and "/run/secrets/local_llm_key" in " ".join(c))
    i_pretag = idx(lambda c: c[0] == "tag" and ":pre-mg-1214-" in c[2])
    i_build = idx(lambda c: c[0] == "build")
    i_tag = idx(lambda c: c[0] == "tag" and c[1].startswith("mg-de-build:"))
    i_up = idx(lambda c: c[0] == "compose" and "up" in c)
    assert i_probe < i_pretag < i_build < i_tag < i_up
    up = calls[i_up]
    assert os.path.join(site.T, "compose.local-llm-1214.yml") in up and up[-2:] == ["digital-employee-api", "de-bridge"]
    for c in calls:
        assert built["key"] not in " ".join(c)
    # files
    t1 = site.tree()
    for f in (".env", "secrets/llm_api_key", "compose.mac.yml", "compose.owasp-1211.yml", "compose.mfa-1211.yml", "acl/acl.conf", "nginx-full.conf"):
        assert t1[f] == t0[f], f
    sec = os.path.join(site.T, "secrets", "local_llm_key")
    assert stat.S_IMODE(os.stat(sec).st_mode) == 0o600 and open(sec).read().strip() == built["key"]
    kn = open(os.path.join(site.T, "local-llm-1214.env")).read()
    assert built["key"] not in kn and "LOCAL_LLM_TIMEOUT_SECONDS=75" in kn and "LOCAL_LLM_TOOLS=auto" in kn and "LOCAL_LLM_FALLBACK_TO_AZURE=false" in kn
    assert "LOCAL_LLM_MODEL=medgemma-2-26B-A4B-it-4bit" in kn
    ov = open(os.path.join(site.T, "compose.local-llm-1214.yml")).read()
    assert 'LLM_PROVIDER: "local_openai"' in ov and "/run/secrets/local_llm_key" in ov and built["key"] not in ov
    assert t1["de-service/app/core/config.py"] == open(os.path.join(built["src"], "app", "core", "config.py"), "rb").read()
    assert os.path.exists(os.path.join(site.T, "switch-llm_v1.sh")) and os.path.exists(os.path.join(site.T, "rollback-medgemma-1214_v1.sh"))
    api = site.api()
    assert api["env"]["LLM_PROVIDER"] == "local_openai" and api["env"]["LLM_API_KEY_FILE"] == "/run/secrets/llm_api_key"
    assert api["env"]["LOCAL_LLM_BASE_URL"].endswith("/v1")
    assert not os.path.exists(os.path.join(site.T, ".deploy.lock"))
    assert_no_key_anywhere(site, built)


def test_second_run_already_applied(site, built):
    assert site.run("apply.sh").returncode == 0
    t1 = site.tree(exclude=("logs", "backups"))
    site.clear_calls()
    p = site.run("apply.sh")
    assert p.returncode == 0 and "ALREADY APPLIED" in p.stdout, p.stdout[-3000:]
    assert mutating_calls(site) == []
    assert site.tree(exclude=("logs", "backups")) == t1
    assert site.result()["status"] == "already_applied"
    assert_no_key_anywhere(site, built)


def _assert_restored(site, t0, st0):
    t = site.tree(exclude=("logs", "backups"))
    t.pop("rollback-medgemma-1214_v1.sh", None)      # the manual rollback script stays installed (like hide-model's)
    want = {k: v for k, v in t0.items() if not k.startswith("backups")}
    assert t == want, sorted(set(t) ^ set(want))
    st = site.st()
    api = st["containers"]["oe-full-digital-employee-api-1"]
    assert api["env"] == st0["containers"]["oe-full-digital-employee-api-1"]["env"]
    assert api["image_id"] == st0["containers"]["oe-full-digital-employee-api-1"]["image_id"]
    assert st["images"]["astai/digital-employee:arm64"] == st0["images"]["astai/digital-employee:arm64"]
    assert st["containers"]["oe-full-access-gateway-1"] == st0["containers"]["oe-full-access-gateway-1"]


def test_rollback_on_injected_verification_failure(site, built):
    t0 = site.tree()
    st0 = site.st()
    p = site.run("apply.sh", env={"INJECT_FAIL": "verify"})
    assert p.returncode == 3, p.stdout[-3000:]
    assert "RESULT: rolled back (verification failed)" in p.stdout and "ROLLBACK OK" in p.stdout
    _assert_restored(site, t0, st0)
    r = site.result()
    assert r["status"] == "rolled_back" and r["rolled_back"] is True and r["provider"]["after"] == "azure_openai"
    assert_no_key_anywhere(site, built)


def test_rollback_when_reply_names_the_model(site, built, tmp_path):
    """real verification failure: the plain answer names MedGemma / oMLX / the host -> rollback"""
    leak = MockFront("leak").start()
    try:
        t0 = site.tree()
        st0 = site.st()
        p = site.run("apply.sh", env={"FRONT_URL": leak.url})
        assert p.returncode == 3
        assert "FAIL  plain Chinese laboratory question answered" in p.stdout and "hits=100.80.13.64,gemma,mlx,omlx" in p.stdout
        _assert_restored(site, t0, st0)
    finally:
        leak.stop()


def test_rollback_when_tool_question_has_no_result(site, built):
    nt = MockFront("notool").start()
    try:
        p = site.run("apply.sh", env={"FRONT_URL": nt.url})
        assert p.returncode == 3 and "FAIL  tool-needing question" in p.stdout
        assert site.api()["env"]["LLM_PROVIDER"] == "azure_openai"
    finally:
        nt.stop()


def test_rollback_when_local_api_unhealthy(site, built):
    t0 = site.tree()
    st0 = site.st()
    site.set_fail(health_local=True)
    p = site.run("apply.sh", env={"INJECT_FAIL": "api-health"})
    assert p.returncode == 3
    s = site.st()
    s["fail"] = {}
    json.dump(s, open(site.state, "w"))
    _assert_restored(site, t0, st0)


def test_signal_during_switch_rolls_back(site, built):
    t0 = site.tree()
    st0 = site.st()
    p = site.run("apply.sh", env={"INJECT_FAIL": "signal"})
    assert p.returncode == 3 and "interrupted by a signal" in p.stdout
    _assert_restored(site, t0, st0)


def test_build_failure_stops_before_switch(site, built):
    t0 = site.tree(exclude=("logs", "backups"))
    st0 = site.st()
    site.set_fail(build=True)
    p = site.run("apply.sh")
    assert p.returncode == 2 and "DE image build failed" in p.stdout and "nothing was switched" in p.stdout
    assert site.tree(exclude=("logs", "backups")) == t0
    assert not any(c[0] == "compose" and "up" in c for c in site.docker_calls())
    assert site.st()["containers"] == st0["containers"]
    assert not os.path.exists(os.path.join(site.T, "backups", "medgemma-switch-1214-latest"))


def test_payload_without_local_provider_stops(site, built):
    cfg = os.path.join(site.pkg, "payload", "de-app", "core", "config.py")
    with open(cfg, "w") as f:
        f.write("PROVIDERS = ['azure_openai']\n")
    regen_manifest(site.pkg)      # a wrongly packaged commit (consistent manifest), not a damaged package
    p = site.run("apply.sh", env={"DRY_RUN": "1"})
    assert p.returncode == 2 and "no local_openai provider" in p.stdout


def test_knob_file_with_key_is_refused(site, built):
    with open(os.path.join(site.T, "local-llm-1214.env"), "w") as f:
        f.write("LOCAL_LLM_BASE_URL=http://x/v1\nLOCAL_LLM_API_KEY=%s\n" % ("ab" * 32))
    p = site.run("apply.sh", env={"DRY_RUN": "1"})
    assert p.returncode == 2 and "looks like a key" in p.stdout


def test_missing_overlay_in_stack_stops(site, built):
    s = site.st()
    for c in s["containers"].values():
        c["labels"]["com.docker.compose.project.config_files"] = os.path.join(site.T, "compose.mac.yml")
    json.dump(s, open(site.state, "w"))
    p = site.run("apply.sh", env={"DRY_RUN": "1"})
    assert p.returncode == 2 and "compose.owasp-1211.yml is NOT in the running compose stack" in p.stdout


def test_lock_busy_stops(site, built):
    os.mkdir(os.path.join(site.T, ".deploy.lock"))
    p = site.run("apply.sh")
    assert p.returncode == 2 and "deploy lock" in p.stdout
    assert mutating_calls(site) == []
    os.rmdir(os.path.join(site.T, ".deploy.lock"))


def test_switch_llm_toggles_overlay(site, built):
    assert site.run("apply.sh").returncode == 0
    sw = os.path.join(site.T, "switch-llm_v1.sh")
    ovp = os.path.join(site.T, "compose.local-llm-1214.yml")
    p = site.run(sw, "status")
    assert p.returncode == 0 and "LLM_PROVIDER=local_openai" in p.stdout and "overlay in use: local" in p.stdout
    p = site.run(sw, "azure")
    assert p.returncode == 0 and "LLM_PROVIDER=azure_openai" in p.stdout, p.stdout
    api = site.api()
    assert api["env"]["LLM_PROVIDER"] == "azure_openai" and ovp not in api["labels"]["com.docker.compose.project.config_files"]
    assert os.path.exists(ovp)
    ups = [c for c in site.docker_calls() if c[0] == "compose" and "up" in c]
    assert ups[-1][-1] == "digital-employee-api"      # only the api is recreated
    p = site.run(sw, "azure")
    assert "already azure" in p.stdout
    p = site.run(sw, "fallback", "on")
    assert p.returncode == 0 and "takes effect at the next" in p.stdout
    p = site.run(sw, "local")
    assert p.returncode == 0, p.stdout
    api = site.api()
    assert api["env"]["LLM_PROVIDER"] == "local_openai" and api["env"]["LOCAL_LLM_FALLBACK_TO_AZURE"] == "true"
    p = site.run(sw, "fallback", "off")
    assert p.returncode == 0 and site.api()["env"]["LOCAL_LLM_FALLBACK_TO_AZURE"] == "false"
    assert not os.path.exists(os.path.join(site.T, "compose.local-llm-fallback-1214.yml"))
    p = site.run(sw, "local")
    assert "already local" in p.stdout
    assert_no_key_anywhere(site, built, [os.path.join(site.T, "logs", "medgemma_1214_switch.log")])


def test_switch_local_failure_goes_back_to_azure(site, built):
    assert site.run("apply.sh").returncode == 0
    sw = os.path.join(site.T, "switch-llm_v1.sh")
    assert site.run(sw, "azure").returncode == 0
    site.set_fail(up_local=True)
    p = site.run(sw, "local")
    assert p.returncode == 1 and "going back to azure" in p.stdout
    assert site.api()["env"]["LLM_PROVIDER"] == "azure_openai"


def test_switch_keeps_shadow_overlay(site, built):
    assert site.run("apply.sh").returncode == 0
    mode = os.path.join(site.T, "hm1212-mode.override.yml")
    with open(mode, "w") as f:
        f.write('services:\n  digital-employee-api:\n    environment:\n      DE_DISCLOSURE_GUARD: "shadow"\n      DE_DISCLOSURE_INPUT: "shadow"\n')
    sw = os.path.join(site.T, "switch-llm_v1.sh")
    assert site.run(sw, "azure").returncode == 0
    assert site.api()["env"]["DE_DISCLOSURE_GUARD"] == "shadow"
    assert site.run(sw, "local").returncode == 0
    assert site.api()["env"]["DE_DISCLOSURE_GUARD"] == "shadow" and site.api()["env"]["LLM_PROVIDER"] == "local_openai"


def test_manual_rollback_script(site, built):
    t0 = site.tree()
    st0 = site.st()
    assert site.run("apply.sh").returncode == 0
    p = site.run(os.path.join(site.T, "rollback-medgemma-1214_v1.sh"))
    assert p.returncode == 0 and "ROLLBACK OK" in p.stdout, p.stdout
    t = site.tree(exclude=("logs", "backups"))
    want = {k: v for k, v in t0.items() if k != "rollback-medgemma-1214_v1.sh"}
    t.pop("rollback-medgemma-1214_v1.sh", None)
    assert t == want, sorted(set(t) ^ set(want))
    assert site.api()["env"] == st0["containers"]["oe-full-digital-employee-api-1"]["env"]
    assert site.st()["images"]["astai/digital-employee:arm64"] == st0["images"]["astai/digital-employee:arm64"]


def test_start_and_wait(site, built):
    p = site.run("start.sh")
    assert p.returncode == 0 and "started apply.sh" in p.stdout
    p = site.run("wait.sh", "120", timeout=200)
    assert p.returncode == 0 and "apply finished" in p.stdout and "status=ok" in p.stdout, p.stdout[-2000:]
    assert "timings_ms=" in p.stdout
    assert_no_key_anywhere(site, built)


def test_gateway_log_has_no_key(site, built, gw_for_trial):
    assert site.run("apply.sh", env={"DRY_RUN": "1"}).returncode == 0
    log = open(gw_for_trial[1]).read()
    assert "status=401" in log and "status=200" in log and built["key"] not in log and "ping" not in log
