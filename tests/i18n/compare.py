#!/usr/bin/env python3
"""比較各遍 JSON 報告的差異。
用法： python3 tests/i18n/compare.py --dir DIR [--out compare_v1.md]    # 讀 DIR/report_pass{1,2,3}.json
       python3 tests/i18n/compare.py a.json b.json [...]
輸出：每遍摘要、各 check 狀態矩陣（有差異者標 ≠）、各遍 findings 類別計數，以及只出現在某一遍的 findings。
"""
import argparse, json, os, sys


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="*")
    ap.add_argument("--dir")
    ap.add_argument("--out")
    a = ap.parse_args()
    files = a.files or [os.path.join(a.dir, "report_pass%d.json" % i) for i in (1, 2, 3) if a.dir and os.path.exists(os.path.join(a.dir, "report_pass%d.json" % i))]
    if not files:
        print("沒有報告檔", file=sys.stderr); return 2
    reps = [(os.path.basename(f), json.load(open(f, encoding="utf-8"))) for f in files]
    L = ["# 各遍比較", ""]
    L.append("| 報告 | 遍 | 模式 | checks | findings |\n|---|---|---|---|---|")
    for n, r in reps:
        L.append("| %s | %s | %s | %s | %s |" % (n, r.get("pass_no"), r.get("mode"), json.dumps(r["summary"].get("checks", r["summary"]), ensure_ascii=False), json.dumps(r["summary"].get("findings", {}), ensure_ascii=False)))
    ids = []
    for _, r in reps:
        for c in r["checks"]:
            if c["id"] not in ids: ids.append(c["id"])
    L += ["", "## Check 狀態矩陣", "", "| ID | " + " | ".join(n for n, _ in reps) + " | 差異 |", "|---|" + "---|" * (len(reps) + 1)]
    for i in ids:
        st = []
        for _, r in reps:
            m = next((c for c in r["checks"] if c["id"] == i), None)
            st.append(m["status"] if m else "—")
        diff = "≠" if len({s for s in st if s != "—"}) > 1 else ""
        L.append("| %s | %s | %s |" % (i, " | ".join(st), diff))
    keyf = lambda f: (f.get("page"), f.get("category"), f.get("text"))
    sets = [{keyf(f) for f in r.get("findings", [])} for _, r in reps]
    L += ["", "## 只出現在單一報告的 findings（每報告至多 40 筆）"]
    for (n, _), s in zip(reps, sets):
        others = set().union(*[x for x in sets if x is not s]) if len(sets) > 1 else set()
        only = sorted(s - others)
        L.append("\n### %s（%d 筆）" % (n, len(only)))
        L += ["- [%s] %s：%s" % (c, p, str(t)[:80]) for p, c, t in only[:40]]
    out = "\n".join(L) + "\n"
    if a.out:
        if os.path.exists(a.out):
            print("已存在 %s：不覆寫" % a.out, file=sys.stderr); return 2
        open(a.out, "w", encoding="utf-8").write(out)
    print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
