"""統計：同時輸出「69 個測試 ID 層級」與「pytest 參數化項目層級」，並依 GEN/INGEST/AGT/HITL/AUD/ERR/TIME/LOG/E2E 分類。
用法：python stats.py R2   （讀 logs/R2/events.jsonl，每個 nodeid 取最後一次結果）"""
import json
import re
import sys
from collections import Counter, OrderedDict
from pathlib import Path

PLAN = OrderedDict([("GEN", 16), ("INGEST", 14), ("AGT", 15), ("HITL", 8), ("AUD", 4), ("ERR", 4), ("TIME", 3), ("LOG", 3), ("E2E", 2)])
HERE = Path(__file__).resolve().parent


def ids_of(nodeid):
    name = nodeid.split("::")[-1].split("[")[0]
    m = re.match(r"test_sim_([a-z0-9]+?)_((?:\d{2}[a-z]?_?)+)", name)
    if not m:
        return []
    cat = m.group(1).upper()
    if cat not in PLAN:
        return []
    nums = re.findall(r"(\d{2})[a-z]?", m.group(2))
    return [f"SIM-{cat}-{n}" for n in nums]


def main(rnd):
    ev = [json.loads(l) for l in (HERE / "logs" / rnd / "events.jsonl").read_text(encoding="utf-8").splitlines()]
    last = {}
    for e in ev:
        last[e["nodeid"]] = e
    items = list(last.values())
    out = {"round": rnd}
    # --- pytest 項目層級 ---
    def cat_of(e):
        i = ids_of(e["nodeid"])
        if i:
            return i[0].split("-")[1]
        return "SCENARIO" if "test_sim_scenario[" in e["nodeid"] or "test_scenarios" in e["nodeid"] else "OTHER"
    lvl2 = {}
    for e in items:
        lvl2.setdefault(cat_of(e), Counter())[e["verdict"]] += 1
    out["pytest_item_level"] = {k: dict(v) for k, v in sorted(lvl2.items())}
    out["pytest_item_total"] = dict(Counter(e["verdict"] for e in items))
    # --- 69 ID 層級 ---
    per = {}
    for e in items:
        for i in ids_of(e["nodeid"]):
            per.setdefault(i, []).append(e["verdict"])
    ids = {}
    for cat, n in PLAN.items():
        for k in range(1, n + 1):
            i = f"SIM-{cat}-{k:02d}"
            vs = per.get(i)
            if not vs:
                v = "NOT_RUN"
            elif "FAIL" in vs:
                v = "FAIL"
            elif "KNOWN_GAP" in vs:
                v = "PASS_WITH_KNOWN_GAP" if "PASS" in vs else "KNOWN_GAP"
            else:
                v = "PASS"
            ids[i] = v
    # 非 pytest 取得的證據（例如容器內 ERR-03、既有 Playwright harness）：logs/<rnd>/id_overrides.json＝{id: {verdict, notes}}
    ov_path = HERE / "logs" / rnd / "id_overrides.json"
    notes = {}
    if ov_path.exists():
        for i, o in json.loads(ov_path.read_text(encoding="utf-8")).items():
            notes[i] = o.get("notes", "")
            if ids.get(i) == "NOT_RUN" and o["verdict"] != "NOT_RUN":
                ids[i] = o["verdict"]
    out["id_notes"] = notes
    out["id_level"] = ids
    by = {}
    for i, v in ids.items():
        by.setdefault(i.split("-")[1], Counter())[v] += 1
    out["id_level_by_category"] = {k: dict(v) for k, v in by.items()}
    out["id_level_total"] = dict(Counter(ids.values()))
    (HERE / "logs" / rnd / "stats.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    lines = [f"# {rnd} 統計（開發者自測）", "", "## 69 個測試 ID 層級（依類別）", "| 類別 | 計畫數 | PASS | PASS_WITH_KNOWN_GAP | KNOWN_GAP | FAIL | NOT_RUN |", "|---|---|---|---|---|---|---|"]
    for cat, n in PLAN.items():
        c = by.get(cat, Counter())
        lines.append(f"| {cat} | {n} | {c['PASS']} | {c['PASS_WITH_KNOWN_GAP']} | {c['KNOWN_GAP']} | {c['FAIL']} | {c['NOT_RUN']} |")
    t = Counter(ids.values())
    lines.append(f"| **合計** | 69 | {t['PASS']} | {t['PASS_WITH_KNOWN_GAP']} | {t['KNOWN_GAP']} | {t['FAIL']} | {t['NOT_RUN']} |")
    lines += ["", "## pytest 參數化項目層級（依類別；SCENARIO＝S01–S31 情境測試）", "| 類別 | PASS | KNOWN_GAP | FAIL |", "|---|---|---|---|"]
    for k, c in sorted(lvl2.items()):
        lines.append(f"| {k} | {c['PASS']} | {c['KNOWN_GAP']} | {c['FAIL']} |")
    tt = Counter(e["verdict"] for e in items)
    lines.append(f"| **合計** | {tt['PASS']} | {tt['KNOWN_GAP']} | {tt['FAIL']} |")
    lines += ["", "NOT_RUN 的 ID：" + ", ".join(i for i, v in ids.items() if v == "NOT_RUN")]
    lines += [f"- {i}：{n}" for i, n in notes.items()]
    (HERE / "logs" / rnd / "stats.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


def main_quiet(rnd):
    import contextlib
    import io
    with contextlib.redirect_stdout(io.StringIO()):
        main(rnd)


if __name__ == "__main__":
    main(sys.argv[1])
