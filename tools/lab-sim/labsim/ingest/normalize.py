"""微生物 prelim→final 狀態機與整個輸出目錄的匯入。"""
from __future__ import annotations

from pathlib import Path

from .astm_parser import parse_astm
from .common import ParseResult
from .csv_parser import parse_csv
from .hl7_parser import parse_hl7_mllp

RANK = {"P": 1, "F": 2, "C": 3}
CSV_SPECS = {"csv/SIM-FILE-01.csv": ("utf-8-sig", ",", "."), "csv/SIM-FILE-01.big5.csv": ("big5", ",", "."),
             "csv/SIM-FILE-01.semi.csv": ("utf-8", ";", ",")}


def collapse_micro(rows):
    """同 (accession,test) 的多則階段訊息 → 一列。F 不被 P 覆蓋；C 以最新為準；P 之間以時間較晚者為準。
    analyzed(=completed) = 最早 prelim 時間；reported = F 的時間。"""
    out, groups = [], {}
    for r in rows:
        if r.get("micro"):
            groups.setdefault((r["accession"], r["test"]), []).append(r)
        else:
            out.append(r)
    for key, ms in groups.items():
        staged = [m for m in ms if m["msg_status"] in RANK]
        base = dict(ms[0])
        if not staged:
            base.update(value=None, state="pending_analysis", analyzed=None, reported=None)
            out.append(base)
            continue
        best = max(staged, key=lambda m: (RANK[m["msg_status"]], m["msg_time"]))
        fin = [m for m in staged if m["msg_status"] == "F"]
        base.update(value=best["value"], flag=best["flag"], analyzed=min(m["msg_time"] for m in staged),
                    reported=min(m["msg_time"] for m in fin) if fin else None)
        base["state"] = "reported" if fin else "validating"
        out.append(base)
    return out


def ingest_directory(data_dir, tz="+08:00") -> ParseResult:
    d = Path(data_dir)
    orders = set((d / "orders.txt").read_text().split())
    total = ParseResult()
    for rel in sorted(p.relative_to(d).as_posix() for p in d.rglob("*")):
        if rel.endswith(".astm"):
            total.extend(parse_astm((d / rel).read_bytes(), orders=orders, source=rel, tz=tz))
        elif rel.endswith(".mllp"):
            total.extend(parse_hl7_mllp((d / rel).read_bytes(), orders=orders, source=rel, tz=tz))
        elif rel in CSV_SPECS:
            enc, delim, dec = CSV_SPECS[rel]
            total.extend(parse_csv((d / rel).read_bytes(), encoding=enc, delimiter=delim, decimal=dec,
                                   orders=orders, source=rel, tz=tz))
    total.accepted = collapse_micro(total.accepted)
    return total
