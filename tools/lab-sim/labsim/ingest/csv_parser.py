"""CSV/平面檔解析器。宣告編碼、分隔符、小數符號；解碼失敗整檔 BAD_ENCODING。"""
from __future__ import annotations

import csv
import io
from datetime import datetime

from .common import ParseResult, expected_unit, iso, state_of, time_problem, tzinfo

REQUIRED = ("accession", "sim_patient_id", "test_code", "result", "unit", "ref_low", "ref_high", "collected_at",
            "received_at", "analyzed_at", "run_id")


def parse_csv(raw: bytes, *, encoding, delimiter, decimal, orders, source, tz="+08:00") -> ParseResult:
    res = ParseResult()
    try:
        text = raw.decode(encoding)
    except UnicodeDecodeError as exc:
        res.issue("BAD_ENCODING", "quarantine", source, None, detail=str(exc)[:120])
        return res
    zone = tzinfo(tz)
    rows = list(csv.DictReader(io.StringIO(text, newline=""), delimiter=delimiter))
    seen = set()
    p = lambda s: datetime.strptime(s, "%Y-%m-%dT%H:%M:%S").replace(tzinfo=zone) if s else None
    for ordinal, r in enumerate(rows):
        acc, test = r.get("accession"), r.get("test_code")
        if any(not r.get(k) for k in REQUIRED):
            res.issue("MISSING_FIELD", "quarantine", source, ordinal, accession=acc, test=test)
            continue
        if acc not in orders:
            res.issue("UNKNOWN_ACCESSION", "reject", source, ordinal, accession=acc, test=test)
            continue
        fx = (lambda s: s.replace(decimal, ".")) if decimal != "." else (lambda s: s)
        c, rc, an, rp, ex = (p(r["collected_at"]), p(r["received_at"]), p(r["analyzed_at"]), p(r.get("reported_at")),
                             p(r.get("exported_at")))
        if r["unit"] != expected_unit(test):
            res.issue("UNIT_MISMATCH", "quarantine", source, ordinal, accession=acc, test=test)
            continue
        tp = time_problem(c, rc, an, rp, ex)
        if tp:
            res.issue(tp, "quarantine", source, ordinal, accession=acc, test=test)
            continue
        key = (acc, test, r["run_id"])
        if key in seen:
            res.duplicates += 1
            continue
        seen.add(key)
        res.accepted.append(dict(accession=acc, test=test, patient_id=r["sim_patient_id"], value=fx(r["result"]),
                                 unit=r["unit"], flag=r["flag"], ref_low=float(fx(r["ref_low"])),
                                 ref_high=float(fx(r["ref_high"])), collected=iso(c), received=iso(rc),
                                 analyzed=iso(an), reported=iso(rp), operator=r["operator_id"], instrument=r["instrument_id"],
                                 run_id=r["run_id"], priority=None, remark=r["remark"],
                                 state=state_of(r["result"], rp), source=source, ordinal=ordinal))
    return res
