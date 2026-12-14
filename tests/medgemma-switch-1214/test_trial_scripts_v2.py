"""deploy-medgemma-trial_v2 on a FAKE ~/astai-trial with the FAITHFUL docker shim (docker_shim_v2.py: the in-container root /health answers like the real
DE app - status / service / version / database_ok, never assistant_ready), a mock front URL and the REAL mg_gateway_v1.py (127.0.0.1) in front of a mock oMLX.

Part A is REGRESSION EVIDENCE for defect 2 of the v1 run on the real trial site (2026-12-14): the UNCHANGED v1 package, under the faithful shim, shows
exactly the two historical symptoms; under the old shim behaviour (SHIM_HEALTH_MODE=legacy) it passed - which is why the v1 simulation did not see it.
Part B: the v2 package under the same faithful shim - OK, rollbacks verify cleanly, every leftover combination of the real site is handled."""
import json
import os
import stat
import subprocess

import pytest

from fixtures_v2 import built_v2, fastsleep, gw_for_trial_v2, shimbin_v2, site_v1f, site_v2  # noqa: F401  (fixtures)
from conftest import MockFront, free_port
from test_trial_scripts_v1 import assert_no_key_anywhere, mutating_calls

API = "oe-full-digital-employee-api-1"
V1_HEALTH_CMD = ('import json,urllib.request;r=urllib.request.urlopen("http://127.0.0.1:8000/health",timeout=5);'
                 'print(r.status, json.loads(r.read().decode()).get("assistant_ready"))')      # verbatim from v1 apply.sh de_ready / rollback


def docker(site, *args, **kw):
    return subprocess.run(["docker"] + list(args), env=site.env, capture_output=True, text=True, timeout=60, **kw)


def installed_tooling(t):
    for f in ("rollback-medgemma-1214_v2.sh", "medgemma-1214-de_health_v2.sh"):
        t.pop(f, None)
    return t


def assert_restored_v2(site, t0, st0):
    """the site is back to t0 (the manual rollback script + its helper stay installed, like v1's rollback script)"""
    t = installed_tooling(site.tree(exclude=("logs", "backups")))
    want = installed_tooling({k: v for k, v in t0.items() if not k.startswith("backups")})
    assert t == want, sorted(set(t) ^ set(want))
    st = site.st()
    api = st["containers"][API]
    assert api["env"] == st0["containers"][API]["env"]
    assert api["image_id"] == st0["containers"][API]["image_id"]
    assert st["images"]["astai/digital-employee:arm64"] == st0["images"]["astai/digital-employee:arm64"]
    assert st["containers"]["oe-full-access-gateway-1"] == st0["containers"]["oe-full-access-gateway-1"]


# ============================================================================================ A. regression evidence (v1 package, faithful shim)
def test_root_health_has_no_assistant_ready_on_the_pre_change_image(site_v1f):
    """the in-container URL of v1 is the PUBLIC root /health: on the unchanged (pre-change) stack it answers 200 without assistant_ready -> '200 None'"""
    p = docker(site_v1f, "exec", API, "python", "-c", V1_HEALTH_CMD)
    assert p.stdout.strip() == "200 None", p.stdout + p.stderr
    p = docker(site_v1f, "exec", API, "python", "-c", 'import urllib.request,json;print(json.loads(urllib.request.urlopen("http://127.0.0.1:8000/health").read()))')
    assert set(eval(p.stdout)) == {"status", "service", "version", "database_ok"}      # noqa: S307 - the shim's own synthetic dict
    p = subprocess.run(["docker", "exec", API, "python", "-c", V1_HEALTH_CMD], env=dict(site_v1f.env, SHIM_HEALTH_MODE="legacy"), capture_output=True, text=True)
    assert p.stdout.strip() == "200 True"                                                # the v1 shim answered what v1 wanted to read


def test_v1_apply_reproduces_the_site_failure_and_its_rollback_check(site_v1f, built):
    """REGRESSION EVIDENCE (real site, v1): verify 'FAIL DE /health assistant_ready (200 None)' -> automatic rollback, whose own check printed
    'FAIL DE /health / assistant_ready (200 None)' -> reported as ROLLBACK FAILED although the stack WAS restored (provider azure_openai)."""
    st0 = site_v1f.st()
    p = site_v1f.run("apply.sh")
    out = p.stdout
    assert "[mg]   FAIL  DE /health assistant_ready (200 None)" in out, out[-4000:]
    assert "ROLLBACK: verification failed" in out
    assert "[rollback]   FAIL  DE /health / assistant_ready (200 None)" in out
    assert p.returncode == 4 and "RESULT: ROLLBACK FAILED" in out
    r = site_v1f.result()
    assert r["status"] == "rollback_failed" and r["checks_failed"] == ["DE /health assistant_ready"]       # the ONLY failing check: model readiness through the site PASSED
    site_ready = [v for k, v in r["checks"].items() if k.startswith("DE /health through the site: assistant_ready true, names nothing")]
    assert site_ready == ["PASS"]
    api = site_v1f.api()
    assert api["env"] == st0["containers"][API]["env"] and api["env"]["LLM_PROVIDER"] == "azure_openai"        # ... and the site really is back on Azure
    assert_no_key_anywhere(site_v1f, built)


def test_v1_passed_only_under_the_old_shim(site_v1f):
    p = site_v1f.run("apply.sh", env={"SHIM_HEALTH_MODE": "legacy"})
    assert p.returncode == 0 and "PASS  DE /health 200 with assistant_ready true (inside the container)" in p.stdout, p.stdout[-3000:]
    # the installed v1 rollback, run on the real (faithful) stack, fails its own health check every time
    rb = site_v1f.run(os.path.join(site_v1f.T, "rollback-medgemma-1214_v1.sh"))
    assert rb.returncode == 1 and "FAIL  DE /health / assistant_ready (200 None)" in rb.stdout and "ROLLBACK FINISHED WITH ERRORS" in rb.stdout
    assert site_v1f.api()["env"]["LLM_PROVIDER"] == "azure_openai"


# ============================================================================================ B. v2 package, faithful shim
def test_v2_dry_run_makes_no_change(site_v2, built_v2):
    before = site_v2.tree()
    st0 = site_v2.st()
    p = site_v2.run("apply.sh", env={"DRY_RUN": "1"})
    assert p.returncode == 0, p.stdout[-3000:]
    assert "DRY_RUN RESULT: OK - nothing was modified" in p.stdout
    assert "PASS  DE api root /health inside the container answers 200 ok (pre-change" in p.stdout
    assert "LOCAL_LLM_TOOLS=native (package-default) will be written" in p.stdout
    assert "PASS  payload DE code sanitizes every audit view" in p.stdout
    assert site_v2.tree() == before and site_v2.st() == st0 and mutating_calls(site_v2) == []
    r = site_v2.result("medgemma_1214_dryrun.json")
    assert r["package"] == "deploy-medgemma-trial_v2" and r["status"] == "dry_run_ok" and r["tools"] == {"package_default": "native", "effective": "native", "source": "package-default"}
    assert r["health"]["before"] == "200 ok"
    assert_no_key_anywhere(site_v2, built_v2)


def test_v2_apply_ok(site_v2, built_v2):
    t0 = site_v2.tree()
    p = site_v2.run("apply.sh")
    assert p.returncode == 0, p.stdout[-5000:] + p.stderr
    out = p.stdout
    assert "RESULT: OK" in out
    assert "PASS  DE api root /health 200 ok inside the container (liveness; model readiness is checked through the site below) (200 ok)" in out
    assert "PASS  DE api container reaches the gateway with the mounted key (GET /models 200; key not shown)" in out
    assert "PASS  model readiness through the site (DE health via the bridge): assistant_ready true, names nothing" in out
    assert "assistant_ready true (inside the container)" not in out
    r = site_v2.result()
    assert r["status"] == "ok" and r["checks_failed"] == [] and r["provider"] == {"before": "azure_openai", "after": "local_openai"}
    assert r["tools"]["effective"] == "native" and r["health"] == {"before": "200 ok", "after": "200 ok"} and r["leftovers"] == []
    kn = open(os.path.join(site_v2.T, "local-llm-1214.env")).read()
    assert "LOCAL_LLM_TOOLS=native" in kn and "switch-llm_v2.sh" in kn and built_v2["key"] not in kn
    assert site_v2.api()["env"]["LOCAL_LLM_TOOLS"] == "native" and site_v2.api()["env"]["LLM_PROVIDER"] == "local_openai"
    for f in ("switch-llm_v2.sh", "rollback-medgemma-1214_v2.sh", "medgemma-1214-de_health_v2.sh"):
        assert os.path.exists(os.path.join(site_v2.T, f)), f
    for f in ("switch-llm_v1.sh", "rollback-medgemma-1214_v1.sh"):
        assert not os.path.exists(os.path.join(site_v2.T, f)), f
    t1 = site_v2.tree()
    for f in (".env", "secrets/llm_api_key", "compose.mac.yml", "compose.owasp-1211.yml", "compose.mfa-1211.yml", "acl/acl.conf", "nginx-full.conf"):
        assert t1[f] == t0[f], f
    assert stat.S_IMODE(os.stat(os.path.join(site_v2.T, "secrets", "local_llm_key")).st_mode) == 0o600
    assert not os.path.exists(os.path.join(site_v2.T, ".deploy.lock"))
    assert_no_key_anywhere(site_v2, built_v2)


def test_v2_env_tools_override(site_v2):
    p = site_v2.run("apply.sh", env={"LOCAL_LLM_TOOLS": "auto"})
    assert p.returncode == 0, p.stdout[-3000:]
    assert "LOCAL_LLM_TOOLS=auto" in open(os.path.join(site_v2.T, "local-llm-1214.env")).read()
    assert site_v2.api()["env"]["LOCAL_LLM_TOOLS"] == "auto" and site_v2.result()["tools"]["source"] == "env"


def test_v2_bad_tools_value_stops(site_v2):
    p = site_v2.run("apply.sh", env={"DRY_RUN": "1", "LOCAL_LLM_TOOLS": "magic"})
    assert p.returncode == 2 and "is not one of auto / native / prompt" in p.stdout


@pytest.mark.parametrize("inject", ["verify", "api-health", "signal", "synth"])
def test_v2_injected_failure_rolls_back_cleanly(site_v2, built_v2, inject):
    t0 = site_v2.tree()
    st0 = site_v2.st()
    p = site_v2.run("apply.sh", env={"INJECT_FAIL": inject})
    assert p.returncode == 3, p.stdout[-4000:]
    assert "ROLLBACK OK" in p.stdout and "[rollback]   OK    DE api root /health 200 ok inside the container (before the apply: 200 ok)" in p.stdout
    assert "FAIL  DE api root /health" not in p.stdout
    assert_restored_v2(site_v2, t0, st0)
    r = site_v2.result()
    assert r["status"] == "rolled_back" and r["rolled_back"] is True and r["provider"]["after"] == "azure_openai" and r["health"]["after"] == "200 ok"
    assert_no_key_anywhere(site_v2, built_v2)


class AuditLeakFront(MockFront):
    """the site's audit view still names the provider / model (a payload WITHOUT the v2 sanitizer, as on the real site with v1)"""

    def handler(self):
        base = MockFront.handler(self)

        class H(base):
            def do_GET(self):
                if self.path.split("?")[0].endswith("/audit-logs"):
                    return self._j(200, {"scope": "GLOBAL", "audit_logs": [{"action_type": "CHAT", "input_summary": {"llm_provider": "azure_openai", "llm_model": "medgemma-2-26B-A4B-it-4bit"}}]})
                return base.do_GET(self)
        return H


def test_v2_rolls_back_when_the_audit_view_names_the_model(site_v2):
    leak = AuditLeakFront().start()
    try:
        t0 = site_v2.tree()
        st0 = site_v2.st()
        p = site_v2.run("apply.sh", env={"FRONT_URL": leak.url})
        assert p.returncode == 3, p.stdout[-3000:]
        assert "FAIL  administrator: own audit view names no model / host / provider" in p.stdout and "hits=azure,gemma,openai" in p.stdout
        assert_restored_v2(site_v2, t0, st0)
    finally:
        leak.stop()


def test_v2_manual_rollback_and_rerun(site_v2):
    t0 = site_v2.tree()
    st0 = site_v2.st()
    assert site_v2.run("apply.sh").returncode == 0
    p = site_v2.run(os.path.join(site_v2.T, "rollback-medgemma-1214_v2.sh"))
    assert p.returncode == 0 and "ROLLBACK OK" in p.stdout and "OK    DE api root /health 200 ok" in p.stdout, p.stdout
    assert_restored_v2(site_v2, t0, st0)
    # re-apply after the rollback, then a second run is ALREADY APPLIED
    assert site_v2.run("apply.sh").returncode == 0
    site_v2.clear_calls()
    p = site_v2.run("apply.sh")
    assert p.returncode == 0 and "ALREADY APPLIED" in p.stdout and mutating_calls(site_v2) == []
    assert site_v2.result()["status"] == "already_applied"
    bks = [d for d in os.listdir(os.path.join(site_v2.T, "backups")) if d.startswith("medgemma-switch-1214-2")]
    assert len(bks) == 2 and len(set(bks)) == 2                                                          # one backup dir per run, unique names


# -------------------------------------------------------------------------------------------- leftovers of the real site (every combination)
def _bk(site):
    return open(os.path.join(site.T, "backups", "medgemma-switch-1214-latest")).read().strip()


@pytest.mark.parametrize("tools", ["native", "auto"])
def test_v2_over_all_v1_leftovers(site_v2, built_v2, tools):
    site_v2.leftovers_v1(tools=tools)
    site_v2.stale_tags()
    t0 = site_v2.tree()
    p = site_v2.run("apply.sh")
    out = p.stdout
    assert p.returncode == 0, out[-5000:]
    assert "NOTE: files of an earlier run present: secrets/local_llm_key local-llm-1214.env compose.local-llm-1214.yml switch-llm_v1.sh rollback-medgemma-1214_v1.sh" in out
    assert "image tags of an earlier run present: astai/digital-employee:pre-mg-1214-20261214-092926 mg-de-build:20261214-092926" in out
    if tools == "native":
        assert "NOTE: effective LOCAL_LLM_TOOLS=native (from %s/local-llm-1214.env; same as the v2 package default)" % site_v2.T in out
    else:
        assert "NOTE: effective LOCAL_LLM_TOOLS=auto (from %s/local-llm-1214.env) - NOT the v2 package default 'native'" % site_v2.T in out
    assert "comment lines in %s/local-llm-1214.env still name switch-llm_v1.sh" % site_v2.T in out
    assert site_v2.api()["env"]["LOCAL_LLM_TOOLS"] == tools
    r = site_v2.result()
    assert r["tools"] == {"package_default": "native", "effective": tools, "source": "knob-file"}
    assert r["leftovers"] == ["secrets/local_llm_key", "local-llm-1214.env", "compose.local-llm-1214.yml", "switch-llm_v1.sh", "rollback-medgemma-1214_v1.sh"]
    # operator-edited knob file kept byte for byte; v1 scripts gone from the site but kept in the backup
    assert site_v2.tree()["local-llm-1214.env"] == t0["local-llm-1214.env"]
    bk = _bk(site_v2)
    for f in ("switch-llm_v1.sh", "rollback-medgemma-1214_v1.sh"):
        assert not os.path.exists(os.path.join(site_v2.T, f))
        assert open(os.path.join(bk, "files", f), "rb").read() == t0[f]
    st = site_v2.st()
    assert "astai/digital-employee:pre-mg-1214-20261214-092926" in st["images"] and "mg-de-build:20261214-092926" in st["images"]      # stale tags kept
    assert_no_key_anywhere(site_v2, built_v2)


@pytest.mark.parametrize("combo", ["scripts_only", "knob_only", "key_and_overlay", "all"])
def test_v2_failure_over_leftovers_restores_them(site_v2, combo):
    kw = {"scripts_only": dict(knob=False, overlay=False, key=False), "knob_only": dict(overlay=False, key=False, scripts=False),
          "key_and_overlay": dict(knob=False, scripts=False), "all": {}}[combo]
    site_v2.leftovers_v1(**kw)
    t0 = site_v2.tree()
    st0 = site_v2.st()
    p = site_v2.run("apply.sh", env={"INJECT_FAIL": "verify"})
    assert p.returncode == 3 and "ROLLBACK OK" in p.stdout, p.stdout[-4000:]
    assert_restored_v2(site_v2, t0, st0)                       # v1 scripts / knob / key / overlay exactly as before (and nothing new)
    if combo in ("scripts_only", "all"):
        assert "v1 scripts put back as they were before the apply" in p.stdout


def test_v2_build_failure_keeps_everything_incl_latest_pointer(site_v2):
    site_v2.leftovers_v1()
    old = os.path.join(site_v2.T, "backups", "medgemma-switch-1214-20261214-092926")
    os.makedirs(old)
    open(os.path.join(old, "state.env"), "w").write("T='x'\n")
    open(os.path.join(site_v2.T, "backups", "medgemma-switch-1214-latest"), "w").write(old + "\n")
    t0 = site_v2.tree(exclude=("logs",))
    site_v2.set_fail(build=True)
    p = site_v2.run("apply.sh")
    assert p.returncode == 2 and "nothing was switched" in p.stdout
    t = site_v2.tree(exclude=("logs",))
    new_bk = [k for k in t if k.startswith("backups/") and k not in t0]
    assert all("medgemma-switch-1214-2" in k and "-092926" not in k for k in new_bk)                  # only the new (partial) backup dir was added
    assert {k: v for k, v in t.items() if k not in new_bk} == t0                                          # latest pointer back on the v1 backup, v1 scripts still there


def test_v2_over_a_site_that_runs_the_v1_payload(site_v2):
    """the DE tree may already be the v1 payload (de-service/app replaced, provider back on azure)"""
    with open(os.path.join(site_v2.T, "de-service", "app", "main.py"), "w") as f:
        f.write("app = 'v1 payload'\n")
    p = site_v2.run("apply.sh")
    assert p.returncode == 0, p.stdout[-3000:]
    assert open(os.path.join(site_v2.T, "de-service", "app", "main.py")).read() == "app = None\n"


def test_v2_two_runs_in_the_same_second_get_distinct_backups(site_v2):
    site_v2.set_fail(build=True)
    a = site_v2.run("apply.sh")
    b = site_v2.run("apply.sh")
    assert a.returncode == 2 and b.returncode == 2
    site_v2.set_fail(build=False)
    assert site_v2.run("apply.sh").returncode == 0
    bks = [d for d in os.listdir(os.path.join(site_v2.T, "backups")) if d.startswith("medgemma-switch-1214-2")]
    assert len(bks) == 3


def test_v2_rollback_accepts_a_v1_backup_dir(site_v1f, built_v2, tmp_path):
    """the real site has backups/medgemma-switch-1214-<ts> written by v1; the v2 rollback restores from it and verifies with the root /health"""
    assert site_v1f.run("apply.sh", env={"SHIM_HEALTH_MODE": "legacy"}).returncode == 0          # a (simulated) successful v1 apply
    from conftest import extract
    v2pkg = os.path.join(extract(os.path.join(built_v2["dist"], "deploy-medgemma-trial_v2.tgz"), str(tmp_path / "v2pkg")), "deploy-medgemma-trial_v2")
    p = site_v1f.run(os.path.join(v2pkg, "rollback-medgemma-1214_v2.sh"))
    assert p.returncode == 0 and "ROLLBACK OK" in p.stdout and "(state v1)" in p.stdout, p.stdout
    assert site_v1f.api()["env"]["LLM_PROVIDER"] == "azure_openai"
    assert not os.path.exists(os.path.join(site_v1f.T, "switch-llm_v1.sh"))                         # v1 rule for a v1 backup


def test_v2_rollback_health_baseline(site_v2):
    """rollback health: 200 ok always passes; a weaker answer passes only when the pre-change state recorded the same weakness"""
    assert site_v2.run("apply.sh").returncode == 0
    bk = _bk(site_v2)
    st = os.path.join(bk, "state.env")
    site_v2.set_fail(db_degraded=True)
    p = site_v2.run(os.path.join(site_v2.T, "rollback-medgemma-1214_v2.sh"))
    assert p.returncode == 1 and "FAIL  DE api root /health inside the container is '200 degraded' (want 200 ok; before the apply: 200 ok)" in p.stdout
    with open(st) as f:
        text = f.read().replace("HEALTH_BEFORE='200 ok'", "HEALTH_BEFORE='200 degraded'")
    with open(st, "w") as f:
        f.write(text)
    p = site_v2.run(os.path.join(site_v2.T, "rollback-medgemma-1214_v2.sh"))
    assert p.returncode == 0 and "not weaker than before the apply" in p.stdout, p.stdout


def test_v2_preflight_stops_on_degraded_root_health(site_v2):
    site_v2.set_fail(db_degraded=True)
    p = site_v2.run("apply.sh", env={"DRY_RUN": "1"})
    assert p.returncode == 2 and "answers '200 degraded' before the change" in p.stdout


# -------------------------------------------------------------------------------------------- switch-llm_v2.sh
def test_v2_switch(site_v2, built_v2):
    assert site_v2.run("apply.sh").returncode == 0
    sw = os.path.join(site_v2.T, "switch-llm_v2.sh")
    p = site_v2.run(sw, "status")
    assert p.returncode == 0 and "LLM_PROVIDER=local_openai" in p.stdout and "root /health inside the api container = 200 ok" in p.stdout
    assert "gateway from the api container: 200" in p.stdout and "assistant_ready" not in p.stdout
    p = site_v2.run(sw, "azure")
    assert p.returncode == 0 and "OK: DE api is back on the Azure settings" in p.stdout and "root /health 200 ok" in p.stdout, p.stdout
    assert site_v2.api()["env"]["LLM_PROVIDER"] == "azure_openai"
    p = site_v2.run(sw, "local")
    assert p.returncode == 0 and "gateway GET /models 200 from the api container" in p.stdout, p.stdout
    p = site_v2.run(sw, "fallback", "on")
    assert p.returncode == 0 and site_v2.api()["env"]["LOCAL_LLM_FALLBACK_TO_AZURE"] == "true"
    p = site_v2.run(sw, "fallback", "off")
    assert p.returncode == 0 and site_v2.api()["env"]["LOCAL_LLM_FALLBACK_TO_AZURE"] == "false"
    assert_no_key_anywhere(site_v2, built_v2, [os.path.join(site_v2.T, "logs", "medgemma_1214_switch.log")])


def test_v2_switch_local_goes_back_when_the_gateway_is_unreachable_from_the_container(site_v2):
    assert site_v2.run("apply.sh").returncode == 0
    sw = os.path.join(site_v2.T, "switch-llm_v2.sh")
    kn = os.path.join(site_v2.T, "local-llm-1214.env")
    text = open(kn).read().replace(site_v2.env["LOCAL_LLM_BASE_URL"], "http://127.0.0.1:%d/v1" % free_port())
    open(kn, "w").write(text)
    p = site_v2.run(sw, "local", env={"FORCE_AGAIN": "1"})
    assert p.returncode == 1 and "gateway from the api container ERR:URLError" in p.stdout and "going back to azure" in p.stdout, p.stdout
    assert site_v2.api()["env"]["LLM_PROVIDER"] == "azure_openai"


def test_v2_switch_with_a_wrong_key_is_refused(site_v2):
    assert site_v2.run("apply.sh").returncode == 0
    sec = os.path.join(site_v2.T, "secrets", "local_llm_key")
    os.chmod(sec, 0o600)
    open(sec, "w").write("f" * 64 + "\n")
    p = site_v2.run(os.path.join(site_v2.T, "switch-llm_v2.sh"), "local", env={"FORCE_AGAIN": "1"})
    assert p.returncode == 1 and "gateway from the api container 401" in p.stdout and "f" * 64 not in p.stdout


def test_v2_start_and_wait(site_v2, built_v2):
    p = site_v2.run("start.sh")
    assert p.returncode == 0 and "started apply.sh (deploy-medgemma-trial_v2)" in p.stdout
    p = site_v2.run("wait.sh", "120", timeout=200)
    assert p.returncode == 0 and "status=ok" in p.stdout and "package=deploy-medgemma-trial_v2" in p.stdout, p.stdout[-2000:]
    assert "tools effective=native (from package-default; package default native)" in p.stdout
    assert "root /health in the api container before=200 ok after=200 ok" in p.stdout
    assert_no_key_anywhere(site_v2, built_v2)
