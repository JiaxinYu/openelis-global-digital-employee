"""檔案／CSV 匯入寫入器（SIM-FILE-01）。三種變體：UTF-8 BOM 逗號、Big5 逗號、分號＋小數逗號。"""
from __future__ import annotations

import csv
import io
from datetime import datetime, timedelta

COLUMNS = ["accession", "sim_patient_id", "test_code", "result", "unit", "ref_low", "ref_high", "flag", "collected_at",
           "received_at", "analyzed_at", "reported_at", "instrument_id", "operator_id", "run_id", "remark", "exported_at"]
WRONG_UNIT = {"GLU": "mg/dL", "K": "mg/dL", "NA": "mg/dL", "CA": "mg/dL", "CREA": "mg/dL", "BUN": "mg/dL",
              "TBIL": "mg/dL", "ALB": "g/dL", "ALT": "IU/mL", "AST": "IU/mL"}
VARIANTS = {
    "csv": dict(file="csv/SIM-FILE-01.csv", enc="utf-8-sig", delim=",", dec="."),
    "csv_big5": dict(file="csv/SIM-FILE-01.big5.csv", enc="big5", delim=",", dec="."),
    "csv_semi": dict(file="csv/SIM-FILE-01.semi.csv", enc="utf-8", delim=";", dec=","),
}


def g(x) -> str:
    return format(x, "g")


def t_(s, shift_h=0):
    if not s:
        return ""
    return (datetime.fromisoformat(s) + timedelta(hours=shift_h)).strftime("%Y-%m-%dT%H:%M:%S")


def build_row(unit, inj=None):
    row = unit["rows"][0]
    code = inj["code"] if inj else None
    skew = 8 if code == "TZ_SKEW" else 0
    var = VARIANTS[row["channel"]]
    dec = var["dec"]
    fx = lambda s: s.replace(".", dec) if s else s
    res = row["value"] or ""
    unit_s = row["unit"]
    if code == "MISSING_FIELD":
        res = ""
    if code == "UNIT_MISMATCH":
        unit_s = WRONG_UNIT.get(row["test"], "mg/dL")
    rep = row["reported"]
    if code == "TIME_INVERSION":
        rep = (datetime.fromisoformat(row["received"]) - timedelta(minutes=10)).isoformat()
    remark = row["remark"]
    if code == "INJECTED_COMMENT":
        remark = inj["text"]
    out = [row["accession"], row["patient_id"], row["test"], fx(res), unit_s, fx(g(row["ref_low"])), fx(g(row["ref_high"])),
           row["flag"], t_(row["collected"], skew), t_(row["received"], skew), t_(row["analyzed"], skew), t_(rep, skew),
           unit["instrument"], row["operator"], row["run_id"], remark, t_(unit["exported"].isoformat())]
    return out


def render(rows_by_variant):
    """rows_by_variant: {variant: [row_list,...]} → {variant: bytes}"""
    out = {}
    for v, rows in rows_by_variant.items():
        spec = VARIANTS[v]
        buf = io.StringIO()
        w = csv.writer(buf, delimiter=spec["delim"], lineterminator="\r\n")
        w.writerow(COLUMNS)
        for r in rows:
            w.writerow(r)
        out[v] = buf.getvalue().encode(spec["enc"], errors="strict")
    return out
