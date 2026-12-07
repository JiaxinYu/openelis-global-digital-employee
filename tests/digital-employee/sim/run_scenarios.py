"""情境 runner：執行 S01–S17 並輸出 scenario_matrix.csv。用法：
  LABSIM_ALLOW_LOAD=1 QA_PG_PORT=5432 SIM_ROUND=R2 python run_scenarios.py --round R2
實作上呼叫 pytest（test_scenarios.py），再由 logs/scenario_results.jsonl 彙整成矩陣。開發者自測，非 QA 驗收。"""
import argparse
import csv
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--round", default="R2")
    a = ap.parse_args()
    res_file = HERE / "logs" / "scenario_results.jsonl"
    res_file.unlink(missing_ok=True)
    env = dict(os.environ, SIM_ROUND=a.round, LABSIM_ALLOW_LOAD="1")
    p = subprocess.run([sys.executable, "-m", "pytest", str(HERE / "test_scenarios.py"), "-q", "-p", "no:cacheprovider"],
                       cwd=str(HERE.parent), env=env)
    out_dir = HERE / "logs" / a.round
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = [json.loads(l) for l in res_file.read_text(encoding="utf-8").splitlines()] if res_file.exists() else []
    with open(out_dir / "scenario_matrix.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["scenario", "title", "persona", "grade(S/P/G)", "result", "steps_ok/steps", "notes"])
        for r in sorted(rows, key=lambda r: r["id"]):
            ok = sum(1 for s in r["steps"] if s["ok"])
            w.writerow([r["id"], r["title"], r["persona"], r["grade"], "PASS" if r["passed"] else "FAIL",
                        f"{ok}/{len(r['steps'])}", "; ".join(r["notes"])])
    return p.returncode


if __name__ == "__main__":
    sys.exit(main())
