"""Report writers (json + md) and round comparison."""
from __future__ import annotations

import datetime
import json
import os
from collections import Counter, OrderedDict
from dataclasses import asdict

from .core import GROUPS, mask

SEV_ORDER = ["critical", "high", "medium", "low", "info"]


def _cell(s, n=160):
    return mask(str(s), n).replace("|", "\\|").replace("\n", " ")


def write_reports(results, out_dir, round_no, meta, cleanup_rows, rating_cleanup=None):
    os.makedirs(out_dir, exist_ok=True)
    jp, mp = os.path.join(out_dir, f"report_round{round_no}.json"), os.path.join(out_dir, f"report_round{round_no}.md")
    for p in (jp, mp):
        if os.path.exists(p):
            raise FileExistsError(f"{p} exists; use a new --round number (reports are never overwritten)")
    doc = {"meta": meta, "summary": Counter(r.status for r in results), "results": [asdict(r) for r in results], "cleanup": cleanup_rows, "cleanup_rating": rating_cleanup or []}
    with open(jp, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1, default=dict)
    L = [f"# 系統測試報告 第 {round_no} 輪", "", f"- 目標：{meta['base_url']}", f"- 時間：{meta['started']}（耗時 {meta['seconds']} 秒）", f"- 套件版本：{meta['version']}",
         f"- 結果：PASS {doc['summary'].get('PASS',0)} / FAIL {doc['summary'].get('FAIL',0)} / SKIP {doc['summary'].get('SKIP',0)}（共 {len(results)}）", ""]
    fails = [r for r in results if r.status == "FAIL"]
    if fails:
        L += ["## 失敗項目（依嚴重度）", "", "| ID | 嚴重度 | 名稱 | 預期 | 實際 | 證據 |", "|---|---|---|---|---|---|"]
        for r in sorted(fails, key=lambda r: SEV_ORDER.index(r.severity) if r.severity in SEV_ORDER else 9):
            L.append(f"| {r.id} | {r.severity} | {_cell(r.name)} | {_cell(r.expected)} | {_cell(r.actual)} | {_cell(r.evidence)} |")
        L.append("")
    for g, title in GROUPS.items():
        rs = [r for r in results if r.group == g]
        if not rs:
            continue
        c = Counter(r.status for r in rs)
        L += [f"## {g} {title}", "", f"PASS {c.get('PASS',0)} / FAIL {c.get('FAIL',0)} / SKIP {c.get('SKIP',0)}", "", "| ID | 結果 | 嚴重度 | 名稱 | 預期 | 實際 | 證據 |", "|---|---|---|---|---|---|---|"]
        for r in rs:
            L.append(f"| {r.id} | {r.status} | {r.severity} | {_cell(r.name,90)} | {_cell(r.expected,90)} | {_cell(r.actual)} | {_cell(r.evidence,120)} |")
        L.append("")
    L += ["## 清理確認", "", "| 帳號 | 停權狀態 | 嚴重違規計數 | 動作 |", "|---|---|---|---|"]
    for row in cleanup_rows:
        L.append(f"| {row['login']} | {row['state']} | {row['count']} | {row['action']} |")
    L.append("")
    if rating_cleanup is not None:
        L += ["### 評分狀態清理（G8）", "", "| 帳號 | 時間覆寫 | 清除筆數 | 第二次重設殘留 | 動作 |", "|---|---|---|---|---|"]
        for row in rating_cleanup:
            L.append(f"| {row['login']} | {row['clock']} | {row['removed']} | {row['residual']} | {row['action']} |")
        if not rating_cleanup:
            L.append("| （本輪未使用評分測試帳號） | - | - | - | - |")
        L.append("")
    with open(mp, "w", encoding="utf-8") as f:
        f.write("\n".join(L))
    return jp, mp


def compare(paths):
    docs = [json.load(open(p, encoding="utf-8")) for p in paths]
    ids = OrderedDict()
    for d in docs:
        for r in d["results"]:
            ids.setdefault(r["id"], r["name"])
    lines = ["# 輪次比較", "", "| ID | 名稱 | " + " | ".join(f"R{d['meta']['round']}" for d in docs) + " | 變化 |", "|---|---|" + "---|" * (len(docs) + 1)]
    for i, n in ids.items():
        sts = [next((r["status"] for r in d["results"] if r["id"] == i), "-") for d in docs]
        ch = "" if len(set(sts)) == 1 else ("修復" if sts[-1] == "PASS" and "FAIL" in sts[:-1] else ("退步" if sts[-1] == "FAIL" and "PASS" in sts[:-1] else "變動"))
        lines.append(f"| {i} | {_cell(n,70)} | " + " | ".join(sts) + f" | {ch} |")
    return "\n".join(lines)
