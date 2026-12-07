"""彙整（開發者自測，非 QA 驗收）：由各 round 的 stats.json／events.jsonl 產生
  results.json（schema：results[]={round,test_id,title,class,verdict,attempts,duration_ms,evidence_paths[],notes}＋scenarios[]＋screens[]）、
  regression_diff.txt（R1→R2→R3→R3s43 逐 ID 對照＋既有 pytest 129 前後）、timing_report.json（複製自指定 round）。
用法：python aggregate.py R1 R2 R3 R3_seed43 C2_R1 C2_R1_seed43 C2_R1_seed44   （名稱含 seed 的是其他 seed；彙整的 scenarios／timing 取最後一個非 seed round）"""
import csv
import json
import re
import shutil
import sys
from pathlib import Path

import stats

HERE = Path(__file__).resolve().parent
LOGS = HERE / "logs"
KNOWN = {"SIM-AGT-02": "G2：severity 規則（任何 abnormal 皆 CRITICAL）— KNOWN_ISSUE，證據 test_sim_agt_02b…/xfail strict",
         "SIM-HITL-05": "重放 409 未寫稽核（HITL-05b）— KNOWN_ISSUE，不改 hitl/*，待家鑫/Mark 決議"}


def regression_line(rnd):
    for f in sorted((LOGS / rnd).glob("regression_pytest*.txt")):
        m = re.findall(r"(\d+) passed(?:, (\d+) failed)?", f.read_text(encoding="utf-8"))
        if m:
            return f"{m[-1][0]} passed" + (f", {m[-1][1]} failed" if m[-1][1] else "")
    return "未執行"


def main(rounds):
    titles = json.loads((HERE / "test_titles.json").read_text(encoding="utf-8"))
    results, per_round = [], {}
    for rnd in rounds:
        stats.main_quiet(rnd)
        st = json.loads((LOGS / rnd / "stats.json").read_text(encoding="utf-8"))
        ev = [json.loads(l) for l in (LOGS / rnd / "events.jsonl").read_text(encoding="utf-8").splitlines()]
        per_round[rnd] = st
        for i, v in st["id_level"].items():
            evs = [e for e in ev if i in stats.ids_of(e["nodeid"])]
            note = st["id_notes"].get(i, "") or (KNOWN.get(i, "") if v == "PASS_WITH_KNOWN_GAP" else "")
            results.append(dict(round=rnd, test_id=i, title=titles.get(i, ""), **{"class": "K" if "KNOWN" in v else ("-" if v == "PASS" else ("N" if v == "NOT_RUN" else "?"))},
                                verdict=v, attempts=max([e["attempt"] for e in evs], default=(0 if v == "NOT_RUN" else 1)),
                                duration_ms=sum(e["duration_ms"] for e in evs),
                                evidence_paths=sorted({f"tests/digital-employee/sim/logs/{rnd}/{Path(e['raw_ref']).as_posix().split('/', 1)[0]}" for e in evs if e.get("raw_ref")})[:5],
                                notes=note))
    final = next((r for r in reversed(rounds) if "seed" not in r), rounds[-1])   # 最後一個 seed 42 的 round
    scen = []
    sm = LOGS / final / "scenario_matrix.csv"
    if sm.exists():
        for r in csv.DictReader(open(sm, encoding="utf-8")):
            scen.append(dict(id=r["scenario"], title=r["title"], persona=r["persona"], grade=r["grade(S/P/G)"], result=r["result"], steps=r["steps_ok/steps"]))
    screens = sorted(p.name for p in (LOGS / final / "screens").glob("*")) if (LOGS / final / "screens").exists() else []
    (HERE / "results.json").write_text(json.dumps(dict(results=results, scenarios=scen, screens=screens, timing_report="timing_report.json"),
                                                  ensure_ascii=False, indent=1), encoding="utf-8")
    tr = next((LOGS / r / "timing_report.json" for r in [final] + rounds[::-1] if (LOGS / r / "timing_report.json").exists()), None)
    if tr:
        shutil.copy(tr, HERE / "timing_report.json")
    # --- regression_diff.txt ---
    names = [r for r in rounds]
    lines = ["regression_diff（開發者自測；各 round 逐 ID verdict，→ 表示與前一欄不同）", "",
             f"{'ID':<14}" + "".join(f"{n:<22}" for n in names), "-" * (14 + 22 * len(names))]
    changed = []
    for i in per_round[names[0]]["id_level"]:
        vs = [per_round[n]["id_level"][i] for n in names]
        mark = any(vs[k] != vs[k - 1] for k in range(1, len(vs)))
        if mark:
            changed.append(i)
        lines.append(f"{i:<14}" + "".join(f"{v:<22}" for v in vs) + ("  <-- 變動" if mark else ""))
    lines += ["", "既有 pytest（tests/digital-employee 預設 testpaths，不含 sim）：" + "；".join(f"{n}: {regression_line(n)}" for n in names)]
    for n in names:
        t = per_round[n]
        lines.append(f"{n}: pytest 項目層級 {t['pytest_item_total']}；ID 層級 {t['id_level_total']}")
    lines.append(f"verdict 有變動的 ID：{', '.join(changed) or '無'}")
    (HERE / "regression_diff.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines[-8:]))


if __name__ == "__main__":
    main(sys.argv[1:])
