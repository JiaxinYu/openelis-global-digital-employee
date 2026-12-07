"""開發者自測（sim E2E，非 QA 驗收）：SIM-E2E-01/02 的 runner。
重用既有 harness（tests/digital-employee/e2e/run_e2e.py 的 AgentProcessManager 等，既有檔不改）：
  載入 labsim 合成資料到 clinlims_sim → 起 agent（指向 clinlims_sim）→ 起 Vite（sim 設定：依 persona 簽章）→ 跑 sim_e2e_suite.mjs。
用法：python run_sim_e2e.py [--seed 42] [--round C2_R1] [--shots /workspace/research/openelis-agent-6h/screenshots]
不下載任何套件；frontend/node_modules 若不存在，暫時以符號連結指向主 checkout 既有的（結束移除）。"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
SIM = HERE.parent
sys.path.insert(0, str(SIM))
import simlib  # noqa: E402,F401  (設定 sys.path：labsim、services、tests/digital-employee)

E2E_DIR = SIM.parent / "e2e"
sys.path.insert(0, str(E2E_DIR))
import run_e2e as H  # noqa: E402  既有 harness（只 import，不修改）

MAIN_FRONTEND = Path("/workspace/repos/openelis-global-digital-employee/frontend")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--round", default="C2_R1")
    ap.add_argument("--shots", default="/workspace/research/openelis-agent-6h/screenshots")
    a = ap.parse_args()
    from labsim.generate import generate
    from labsim.ingest.common import tzinfo
    from labsim.ingest.loader import load_dataset
    from labsim.oracle import Oracle, _name
    from sqlalchemy import create_engine, text

    pg_host, pg_port = os.environ.get("QA_PG_HOST", "127.0.0.1"), os.environ.get("QA_PG_PORT", "5432")
    H.SUPERUSER_DB_URL = f"postgresql+psycopg://postgres:postgres@{pg_host}:{pg_port}/clinlims_sim"
    H.APP_DB_URL = f"postgresql+psycopg://oe_agent_app:oe_agent_app_change_me@{pg_host}:{pg_port}/clinlims_sim"
    H.RO_DB_URL = f"postgresql+psycopg://oe_agent_ro:oe_agent_ro_change_me@{pg_host}:{pg_port}/clinlims_sim"
    H.QA_PYTHON = Path(sys.executable)
    os.environ["LABSIM_ALLOW_LOAD"] = "1"

    tmp = Path(tempfile.mkdtemp(prefix="labsim_e2e_"))
    out = tmp / "data"
    generate(seed=a.seed, profile="small", out_dir=out)
    now = datetime.now(tzinfo("+08:00")).replace(microsecond=0)
    summ = load_dataset(H.SUPERUSER_DB_URL, out, rebase_now=True, now=now)
    from datetime import timedelta
    delta = timedelta(seconds=summ["rebase_delta_seconds"])
    orc = Oracle.from_dir(out, now=datetime.now(tzinfo("+08:00")), delta=delta)
    expect = dict(abnormal_top=[r["accession"] for r in orc.abnormal(7)[:3]],
                  overdue_top=[r["accession"] for r in orc.overdue(24)[:3]])
    print("[SIM-E2E] expected (oracle) top accessions:", expect)

    log_dir = SIM / "logs" / a.round
    log_dir.mkdir(parents=True, exist_ok=True)
    results = log_dir / "sim_e2e_results.json"
    fe_link = H.REPO_ROOT / "frontend" / "node_modules"
    made_link = False
    if not fe_link.exists():
        fe_link.symlink_to(MAIN_FRONTEND / "node_modules")
        made_link = True
    H.reset_agent_meta()
    # 排程「立即執行」會向 OE 複驗擁有者帳號與角色（clinlims.system_user／system_user_role）：為虛構人物 U2（3002）建立沙盒帳號，結束刪除
    seng = create_engine(H.SUPERUSER_DB_URL)
    with seng.begin() as c:
        c.execute(text("DELETE FROM clinlims.system_user_role WHERE system_user_id=3002"))
        c.execute(text("DELETE FROM clinlims.system_user WHERE id=3002"))
        c.execute(text("INSERT INTO clinlims.system_user(id,login_name,first_name,last_name,is_active) VALUES (3002,'sim_manager','SIM','Manager-Chen','Y')"))
        for rid in (3, 4, 6):   # Validation、Reports、NonConformity
            c.execute(text("INSERT INTO clinlims.system_user_role(system_user_id,role_id) VALUES (3002,:r)"), {"r": rid})
    agent = H.AgentProcessManager(tempfile.mkdtemp(prefix="oe_sim_e2e_exports_"))
    vite = None
    rc = 1
    try:
        agent.start()
        env = dict(os.environ, QA_AGENT_PORT=str(H.AGENT_PORT), QA_VITE_PORT=str(H.VITE_PORT), QA_BRIDGE_SECRET=H.QA_BRIDGE_SECRET)
        vite = subprocess.Popen([str(fe_link / ".bin" / "vite"), "--config", str(HERE / "vite.sim.config.mjs")], cwd=str(E2E_DIR),
                                env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        H.wait_http(f"http://127.0.0.1:{H.VITE_PORT}/", timeout=30.0)
        pw_env = dict(os.environ, PLAYWRIGHT_BROWSERS_PATH=os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "/opt/ms-playwright"),
                      QA_E2E_BASE_URL=f"http://127.0.0.1:{H.VITE_PORT}", SIM_SHOT_DIR=a.shots, SIM_EXPECT=json.dumps(expect),
                      SIM_E2E_RESULTS=str(results), SIM_FRONTEND_ROOT=str(MAIN_FRONTEND))
        rc = subprocess.run(["node", str(HERE / "sim_e2e_suite.mjs")], cwd=str(H.REPO_ROOT), env=pw_env).returncode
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
    # 後置驗證：稽核列與 UI 動作一致（U2 3002：提案×2、拒絕×1、確認執行×1、排程執行×1）
    eng = create_engine(H.SUPERUSER_DB_URL)
    with eng.connect() as c:
        rows = c.execute(text("SELECT action_type, outcome FROM agent_meta.audit_logs WHERE user_id='3002' ORDER BY timestamp")).all()
        n_sched = c.execute(text("SELECT COUNT(*) FROM agent_meta.schedules")).scalar()
    kinds = [r[0] for r in rows]
    with seng.begin() as c:
        c.execute(text("DELETE FROM clinlims.system_user_role WHERE system_user_id=3002"))
        c.execute(text("DELETE FROM clinlims.system_user WHERE id=3002"))
    print("[SIM-E2E] audit(3002):", kinds, "schedules:", n_sched)
    ok = (kinds.count("PROPOSE_SCHEDULE_CREATE") == 2 and kinds.count("REJECT_SCHEDULE_CREATE") == 1
          and kinds.count("EXECUTE_SCHEDULE_CREATE") == 1 and kinds.count("SCHEDULE_RUN") == 1 and n_sched == 1)
    print("[SIM-E2E] audit/DB cross-check:", "PASS" if ok else "FAIL")
    return 0 if (rc == 0 and ok) else 1


if __name__ == "__main__":
    sys.exit(main())
