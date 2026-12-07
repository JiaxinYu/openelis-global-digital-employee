"""HL7 v2.5.1 ORU^R01 解析器（MLLP 框）。每個 0x0B 起一則訊息。"""
from __future__ import annotations

from .common import (MICRO_CODES, ParseResult, expected_unit, iso, parse_compact, state_of, time_problem)

SB, EB = b"\x0b", b"\x1c\r"


def parse_hl7_mllp(raw: bytes, *, orders, source, tz="+08:00") -> ParseResult:
    res = ParseResult()
    seen_ids = set()
    for ordinal, chunk in enumerate(raw.split(SB)[1:]):
        if not chunk.endswith(EB):
            res.issue("TRUNCATED", "reject", source, ordinal, detail="no MLLP terminator")
            continue
        msg = chunk[:-2].decode("utf-8")
        segs = [s for s in msg.split("\r") if s]
        if not segs or not segs[0].startswith("MSH|"):
            res.issue("MISSING_RECORD", "reject", source, ordinal, detail="MSH")
            continue
        msh = segs[0].split("|")
        if msh[8] != "ORU^R01^ORU_R01" or msh[11] != "2.5.1":
            res.issue("BAD_MESSAGE_TYPE", "reject", source, ordinal)
            continue
        mid = msh[9]
        header_ts = parse_compact(msh[6], tz)
        inst = msh[2]
        pid = next((s.split("|") for s in segs if s.startswith("PID|")), None)
        # 結構：每個 OBX 前必須有 OBR
        groups, cur, orphan = [], None, False
        for s in segs[1:]:
            f = s.split("|")
            if f[0] == "OBR":
                cur = dict(obr=f, obx=None, nte=[])
                groups.append(cur)
            elif f[0] == "OBX":
                if cur is None or cur["obx"] is not None:
                    orphan = True
                    break
                cur["obx"] = f
            elif f[0] == "NTE" and cur is not None:
                cur["nte"].append(f[3] if len(f) > 3 else "")
        if orphan or pid is None or not groups:
            res.issue("MISSING_RECORD", "reject", source, ordinal)
            continue
        acc = groups[0]["obr"][3]
        if acc not in orders:
            res.issue("UNKNOWN_ACCESSION", "reject", source, ordinal, accession=acc)
            continue
        if mid in seen_ids:
            res.duplicates += 1
            continue
        seen_ids.add(mid)
        rows, probs = [], []
        skew = False
        for g in groups:
            o, x = g["obr"], g["obx"]
            test = o[4].split("^")[0]
            collected = parse_compact(o[7], tz)
            received = parse_compact(o[14], tz) if o[14] else None
            rep = parse_compact(o[22], tz) if o[22] else None
            status = o[25]
            value = unit = flag = None
            lo = hi = None
            analyzed = None
            text_micro = test in MICRO_CODES
            if x is not None:
                value, unit, flag = x[5], x[6], x[8]
                analyzed = parse_compact(x[14], tz) if len(x) > 14 and x[14] else None
                if x[7]:
                    a, b = x[7].split("-")
                    lo, hi = float(a), float(b)
            if text_micro:
                tp = time_problem(collected, received, None, rep, header_ts)
            else:
                tp = time_problem(collected, received, analyzed, rep if status == "F" else None, header_ts)
                if rep and status != "F" and tp is None:
                    pass
            if tp == "TZ_SKEW":
                skew = True
                break
            prob = None
            if x is not None and not text_micro:
                if x[2] == "NM" and value != "":
                    try:
                        float(value)
                    except ValueError:
                        prob = "TYPE_MISMATCH"
                if prob is None and value == "":
                    prob = "MISSING_FIELD"
                if prob is None and unit != expected_unit(test):
                    prob = "UNIT_MISMATCH"
            if prob is None and tp:
                prob = tp
            if prob:
                probs.append((prob, test))
                continue
            rows.append(dict(accession=acc, test=test, patient_id=pid[3].split("^")[0], value=value, unit=unit or "",
                             flag=flag, ref_low=lo, ref_high=hi, collected=iso(collected), received=iso(received),
                             analyzed=iso(analyzed), reported=iso(rep) if (rep and status in ("F", "C")) else None,
                             operator="", instrument=inst, run_id=None, priority=o[5], remark=" ".join(g["nte"]),
                             state=None, source=source, ordinal=ordinal, msg_status=status, msg_time=iso(rep or analyzed),
                             micro=text_micro))
        if skew:
            res.issue("TZ_SKEW", "quarantine", source, ordinal, accession=acc)
            continue
        for reason, test in probs:
            res.issue(reason, "quarantine", source, ordinal, accession=acc, test=test)
        for r in rows:
            if not r["micro"]:
                r["state"] = state_of(r["value"], r["reported"])
            res.accepted.append(r)
    return res
