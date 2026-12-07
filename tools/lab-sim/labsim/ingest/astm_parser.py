"""ASTM E1381/E1394 解析器（與 writer 分開實作）。每個 H…L 為一則訊息。"""
from __future__ import annotations

from .common import (ParseResult, expected_unit, iso, parse_compact, state_of, time_problem)

ENQ, STX, ETX, ETB, EOT = 0x05, 0x02, 0x03, 0x17, 0x04


def _frames(body: bytes):
    """回傳 (records, error)；error ∈ None|'ASTM_CHECKSUM'|'ASTM_FRAME'。"""
    recs, buf = [], b""
    i, fn = 0, 1
    n = len(body)
    while i < n:
        if body[i] != STX:
            return recs, "ASTM_FRAME"
        j = i + 1
        while j < n and body[j] not in (ETX, ETB):
            j += 1
        if j + 5 > n:
            return recs, "ASTM_FRAME"
        cs_text = body[i + 1: j + 1]
        cs = body[j + 1: j + 3]
        if body[j + 3: j + 5] != b"\r\n":
            return recs, "ASTM_FRAME"
        try:
            given = int(cs, 16)
        except ValueError:
            return recs, "ASTM_FRAME"
        if given != sum(cs_text) % 256:
            return recs, "ASTM_CHECKSUM"
        if cs_text[0:1] != str(fn % 8).encode():
            return recs, "ASTM_FRAME"
        fn += 1
        buf += cs_text[1:-1]
        if body[j] == ETX:
            recs.append(buf.decode("utf-8"))
            buf = b""
        i = j + 5
    if buf:
        return recs, "ASTM_FRAME"
    return recs, None


def parse_astm(raw: bytes, *, orders, source, tz="+08:00") -> ParseResult:
    res = ParseResult()
    seen = set()
    chunks = raw.split(bytes([ENQ]))[1:]
    for ordinal, chunk in enumerate(chunks):
        if not chunk.endswith(bytes([EOT])):
            res.issue("TRUNCATED", "reject", source, ordinal, detail="missing EOT")
            continue
        recs, err = _frames(chunk[:-1])
        acc_guess = None
        if err:
            res.issue(err, "reject", source, ordinal)
            continue
        recs = [r.rstrip("\r") for r in recs]
        if not recs or not recs[0].startswith("H|") or recs[-1][:1] != "L":
            res.issue("MISSING_RECORD", "reject", source, ordinal, detail="H/L")
            continue
        hdr = recs[0].split("|")
        header_ts = parse_compact(hdr[13], tz) if len(hdr) > 13 and hdr[13] else None
        inst = hdr[4].split("^")[0]
        pat, orders_blocks, cur = None, [], None
        bad = None
        for r in recs[1:-1]:
            f = r.split("|")
            t = f[0]
            if t == "P":
                pat = f
            elif t == "O":
                cur = dict(o=f, r=None, comments=[])
                orders_blocks.append(cur)
            elif t == "R":
                if cur is None:
                    bad = "MISSING_RECORD"
                    break
                cur["r"] = f
            elif t == "C":
                if cur is None:
                    bad = "MISSING_RECORD"
                    break
                cur["comments"].append(f[3] if len(f) > 3 else "")
        if bad or pat is None or not orders_blocks:
            res.issue(bad or "MISSING_RECORD", "reject", source, ordinal)
            continue
        acc = orders_blocks[0]["o"][2]
        if acc not in orders:
            res.issue("UNKNOWN_ACCESSION", "reject", source, ordinal, accession=acc)
            continue
        rows, probs = [], []
        for blk in orders_blocks:
            o, r = blk["o"], blk["r"]
            test = o[4].split("^")[-1]
            collected = parse_compact(o[7], tz) if len(o) > 7 else None
            received = parse_compact(o[14], tz) if len(o) > 14 else None
            reported = parse_compact(o[22], tz) if len(o) > 22 and o[22] else None
            value = unit = flag = None
            ref_low = ref_high = None
            analyzed = None
            operator = ""
            if r is not None:
                value, unit, flag = r[3], r[4], r[6]
                operator = r[10]
                analyzed = parse_compact(r[12], tz) if len(r) > 12 and r[12] else None
                lo, hi = r[5].split("-")
                ref_low, ref_high = float(lo), float(hi)
            prob = None
            tp = time_problem(collected, received, analyzed, reported, header_ts)
            if tp == "TZ_SKEW":
                probs = [("TZ_SKEW", None)]
                break
            if r is not None and value == "":
                prob = "MISSING_FIELD"
            elif r is not None and unit != expected_unit(test):
                prob = "UNIT_MISMATCH"
            elif tp:
                prob = tp
            if prob:
                probs.append((prob, test))
                continue
            rows.append(dict(accession=acc, test=test, patient_id=pat[3], value=value if r is not None else None,
                             unit=unit if r is not None else "", flag=flag, ref_low=ref_low, ref_high=ref_high,
                             collected=iso(collected), received=iso(received), analyzed=iso(analyzed),
                             reported=iso(reported), operator=operator, instrument=inst, run_id=None,
                             priority=o[5], remark=" ".join(blk["comments"]),
                             state=state_of(value if r is not None else None, reported), source=source,
                             ordinal=ordinal))
        if probs and probs[0][0] == "TZ_SKEW":
            res.issue("TZ_SKEW", "quarantine", source, ordinal, accession=acc)
            continue
        for reason, test in probs:
            res.issue(reason, "quarantine", source, ordinal, accession=acc, test=test)
        dup_flag = False
        for row in rows:
            key = (inst, row["accession"], row["test"], row["value"], row["analyzed"])
            if key in seen:
                dup_flag = True
                continue
            seen.add(key)
            res.accepted.append(row)
        if dup_flag:
            res.duplicates += 1
    return res
