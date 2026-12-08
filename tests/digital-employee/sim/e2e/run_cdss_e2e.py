"""CDSS Phase 0 Playwright runner（新檔，開發者自測）。重用既有 harness 的 AgentProcessManager（只 import，不修改）。
流程：產生 micro-synth small（合成）→ 設 CDSS_FIXTURE_DIR → 起 agent（clinlims）→ 起 Vite（sim 設定，依 persona 簽章）→ 跑 cdss_e2e_suite.mjs。
用法：python run_cdss_e2e.py [--seed 42] [--round R1] [--shots DIR]"""
import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SIM = HERE.parent
sys.path.insert(0, str(SIM))
import simlib  # noqa: E402,F401
E2E_DIR = SIM.parent / "e2e"
sys.path.insert(0, str(E2E_DIR))
sys.path.insert(0, str(SIM.parent))
import run_e2e as H  # noqa: E402
from fixtures.cdss_support import generate_synth  # noqa: E402

MAIN_FRONTEND = Path("/workspace/repos/openelis-global-digital-employee/frontend")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--round", default="R1")
    ap.add_argument("--shots", default=str(SIM / "logs" / "cdss_shots"))
    a = ap.parse_args()
    H.QA_PYTHON = Path(sys.executable)
    fx = generate_synth(a.seed, Path(tempfile.mkdtemp(prefix="cdss_e2e_fx_")))
    os.environ["CDSS_FIXTURE_DIR"] = str(fx)
    log_dir = SIM / "logs" / a.round
    log_dir.mkdir(parents=True, exist_ok=True)
    results = log_dir / "cdss_e2e_results.json"
    fe_link = H.REPO_ROOT / "frontend" / "node_modules"
    made_link = False
    if not fe_link.exists():
        fe_link.symlink_to(MAIN_FRONTEND / "node_modules")
        made_link = True
    H.reset_agent_meta()
    agent = H.AgentProcessManager(tempfile.mkdtemp(prefix="oe_cdss_e2e_exports_"))
    vite = None
    rc = 1
    try:
        agent.start()
        env = dict(os.environ, QA_AGENT_PORT=str(H.AGENT_PORT), QA_VITE_PORT=str(H.VITE_PORT), QA_BRIDGE_SECRET=H.QA_BRIDGE_SECRET)
        vite = subprocess.Popen([str(fe_link / ".bin" / "vite"), "--config", str(HERE / "vite.sim.config.mjs")], cwd=str(E2E_DIR),
                                env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        H.wait_http(f"http://127.0.0.1:{H.VITE_PORT}/", timeout=30.0)
        pw_env = dict(os.environ, PLAYWRIGHT_BROWSERS_PATH=os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "/opt/ms-playwright"),
                      QA_E2E_BASE_URL=f"http://127.0.0.1:{H.VITE_PORT}", CDSS_SHOT_DIR=a.shots, CDSS_E2E_RESULTS=str(results),
                      SIM_FRONTEND_ROOT=str(MAIN_FRONTEND))
        rc = subprocess.run(["node", str(HERE / "cdss_e2e_suite.mjs")], cwd=str(H.REPO_ROOT), env=pw_env).returncode
    finally:
        if vite and vite.poll() is None:
            vite.terminate()
            try:
                vite.wait(timeout=5)
            except subprocess.TimeoutExpired:
                vite.kill()
        agent.stop()
        if made_link:
            fe_link.unlink()
    return rc


if __name__ == "__main__":
    sys.exit(main())
