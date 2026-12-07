"""獨立 oracle：只讀 samples.jsonl（truth），以純 Python 計算預期值；不重用任何 agent SQL。
時間 = truth + delta（delta＝loader 的 rebase 位移）；所有查詢以參數 now 為基準。"""
from __future__ import annotations

import json
import math
from datetime import datetime, timedelta
from pathlib import Path

from .catalog import ALL_CODES, CATEGORIES, CULTURES

CULT = {c[0]: c[1] for c in CULTURES}


def _section(test):
    return "Microbiology" if test in CULT else CATEGORIES[ALL_CODES[test][0]]["section"]


def _name(test):
    return CULT.get(test) or ALL_CODES[test][1]["name"]


def percentile_cont(vals, q):
    v = sorted(vals)
    if not v:
        return None
    k = (len(v) - 1) * q
    f, c = math.floor(k), math.ceil(k)
    return v[f] + (v[c] - v[f]) * (k - f)


class Oracle:
    def __init__(self, rows, delta: timedelta, now: datetime):
        self.delta, self.now = delta, now
        self.rows = [self._shifted(r) for r in rows if r["loaded"]]

    @classmethod
    def from_dir(cls, d, now, rebased=True, delta=None):
        d = Path(d)
        rows = [json.loads(l) for l in open(d / "samples.jsonl", encoding="utf-8") if l.strip()]
        if delta is None:
            man = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
            delta = (now - datetime.fromisoformat(man["snapshot_cutoff"])) if rebased else timedelta(0)
        return cls(rows, delta, now)

    def at(self, now):
        o = Oracle.__new__(Oracle)
        o.delta, o.now, o.rows = self.delta, now, self.rows
        return o

    def _shifted(self, r):
        r = dict(r)
        for k in ("collected", "received", "analyzed", "reported"):
            r[k] = datetime.fromisoformat(r[k]) + self.delta if r[k] else None
        return r

    # --- 與 6 個模板語意對應的預期值 ---
    def abnormal(self, days):
        lo = self.now - timedelta(days=days)
        out = []
        for r in self.rows:
            if r["value_num"] is None or r["micro"]:
                continue
            if r["analyzed"] is None or r["analyzed"] < lo:
                continue
            if r["value_num"] < r["ref_low"] or r["value_num"] > r["ref_high"]:
                out.append(r)
        return sorted(out, key=lambda r: r["analyzed"], reverse=True)

    def tat_summary(self, days):
        lo = self.now - timedelta(days=days)
        groups = {}
        for r in self.rows:
            if r["reported"] and r["received"] and r["reported"] >= lo:
                groups.setdefault(_name(r["test"]), []).append((r["reported"] - r["received"]).total_seconds() / 3600)
        out = {}
        for name, v in groups.items():
            out[name] = dict(avg=sum(v) / len(v), p90=percentile_cont(v, 0.9), count=len(v))
        return out

    def pending_validation(self):
        out = {}
        for r in self.rows:
            if r["reported"] is None and r["analyzed"] is not None:
                sec = _section(r["test"])
                w = (self.now - r["analyzed"]).total_seconds() / 3600
                g = out.setdefault(sec, dict(count=0, max_wait=0.0))
                g["count"] += 1
                g["max_wait"] = max(g["max_wait"], w)
        return out

    def overdue(self, threshold_hours):
        lim = self.now - timedelta(hours=threshold_hours)
        out = []
        for r in self.rows:
            if r["reported"] is None and r["received"] < lim:
                out.append(r)
        return sorted(out, key=lambda r: r["received"])

    def lab_volume(self, days):
        midnight = self.now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=days)
        groups = {}
        for r in self.rows:
            if r["received"] >= midnight:
                g = groups.setdefault(_section(r["test"]), dict(samples=set(), tests=0))
                g["samples"].add(r["accession"])
                g["tests"] += 1
        return {k: dict(samples=len(v["samples"]), tests=v["tests"]) for k, v in groups.items()}
