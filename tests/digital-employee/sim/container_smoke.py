"""SIM-ENV-01（開發者自測，非 QA 驗收）：容器沙盒 smoke。
compose 專案 oe-agent-sim（db＋migrate＋api，本機既有映像）已起、labsim seed 42 已載入容器 DB 之後，
以簽章 persona header 對 http://127.0.0.1:18091 跑 3 個情境，斷言 data_source=db 且與 oracle 一致。
用法：python container_smoke.py --data /tmp/labsim_out/42 --delta-seconds <loader 輸出的 rebase_delta_seconds>"""
import argparse
import json
import sys
from datetime import datetime, timedelta

import httpx

import simlib  # noqa: F401
from labsim.ingest.common import tzinfo
from labsim.oracle import Oracle, _name
from personas import headers_for

SECRET = "dev-only-bridge-secret-change-in-production"  # compose 預設的開發用 bridge secret（repo 內公開預設值）


def ask(c, persona, msg):
    r = c.post("/internal/v1/chat", json={"message": msg}, headers=headers_for(persona, secret=SECRET))
    return r.status_code, r.json()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--delta-seconds", type=float, required=True)
    ap.add_argument("--url", default="http://127.0.0.1:18091")
    ap.add_argument("--err03", action="store_true", help="SIM-ERR-03：最後停止 oe-agent-sim-api 容器（僅本專案）驗證連線錯誤，再啟動")
    a = ap.parse_args()
    delta = timedelta(seconds=a.delta_seconds)
    log, ok = [], True
    c = httpx.Client(base_url=a.url, timeout=30)
    h = c.get("/health").json()
    log.append(("health", h))
    assert h["database_ok"] is True
    now = lambda: datetime.now(tzinfo("+08:00"))
    base = Oracle.from_dir(a.data, now=now(), delta=delta)

    def check(name, cond, detail):
        nonlocal ok
        ok &= bool(cond)
        log.append((name, "PASS" if cond else "FAIL", detail))

    # 1) S03 TAT（U2）
    st, b = ask(c, "U2", "TAT summary")
    an = b["analytics"]
    exp = base.at(now()).tat_summary(7)
    got = {r[0]: r for r in an["table_rows"]}
    check("S03 data_source=db", st == 200 and an["data_source"] == "db", (st, an["data_source"]))
    check("S03 TAT rows == oracle", set(got) == set(exp) and all(abs(float(got[k][1]) - exp[k]["avg"]) <= 0.02 and
          abs(float(got[k][2]) - exp[k]["p90"]) <= 0.02 for k in exp), {"n": len(got)})
    # 2) S16 overdue（U1，24h）
    st, b = ask(c, "U1", "overdue tests")
    an = b["analytics"]
    want = {(r["accession"], _name(r["test"])) for r in base.at(now()).overdue(24)}
    gotset = {(r[0], r[1]) for r in an["table_rows"]}
    check("S16 data_source=db", st == 200 and an["data_source"] == "db", (st, an["data_source"]))
    check("S16 overdue set ≈ oracle", len(want ^ gotset) <= 2 and all(r[0].startswith("SIM26-") for r in an["table_rows"]),
          {"oracle": len(want), "agent": len(gotset)})
    # 3) S05 pending validation（U2）
    st, b = ask(c, "U2", "what's pending validation?")
    an = b["analytics"]
    exp = base.at(now()).pending_validation()
    got = {r[0]: (int(r[1]), float(r[2])) for r in an["table_rows"]}
    check("S05 data_source=db", st == 200 and an["data_source"] == "db", (st, an["data_source"]))
    check("S05 pending == oracle", set(got) == set(exp) and all(abs(got[k][0] - exp[k]["count"]) <= 1 and
          abs(got[k][1] - exp[k]["max_wait"]) <= 0.2 for k in exp), {"sections": sorted(got)})
    # 4) C2 第 6 項：分段 TAT（真實 OE schema 的 sample.collection_date／analysis.started_date）
    st, b = ask(c, "U3", "Show staged TAT by phase")
    an = b["analytics"]
    check("STAGED data_source=db", st == 200 and an["data_source"] == "db" and an["metrics"].get("variant") == "staged", (st, an["data_source"]))
    exp = base.at(now()).staged_tat(7)
    got = {r[0]: r for r in an["table_rows"]}
    cols = [(3, "c2r_median"), (5, "r2s_median"), (7, "s2rep_median"), (9, "total_median"), (10, "total_p90")]
    check("STAGED rows == oracle", set(got) == set(exp) and all(abs(float(got[k][i]) - exp[k][f]) <= 0.3 for k in exp for i, f in cols),
          {"tests": len(got)})
    if a.err03:
        import subprocess
        import time
        subprocess.run(["sudo", "docker", "stop", "oe-agent-sim-api"], check=True, capture_output=True)
        try:
            try:
                httpx.get(a.url + "/health", timeout=3)
                check("ERR-03 stopped agent -> connection error", False, "request unexpectedly succeeded")
            except httpx.TransportError as exc:   # ConnectError：可由 Bridge/Widget 當作「離線」處理
                check("ERR-03 stopped agent -> connection error", True, type(exc).__name__)
        finally:
            subprocess.run(["sudo", "docker", "start", "oe-agent-sim-api"], check=True, capture_output=True)
        for _ in range(30):
            try:
                if httpx.get(a.url + "/health", timeout=3).status_code == 200:
                    break
            except httpx.TransportError:
                time.sleep(2)
        check("ERR-03 agent restarted -> healthy", httpx.get(a.url + "/health", timeout=5).status_code == 200, "")
    for row in log:
        print(json.dumps(row, ensure_ascii=False, default=str))
    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
