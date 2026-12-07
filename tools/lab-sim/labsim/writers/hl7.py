"""HL7 v2.5.1 ORU^R01 寫入器（SIM-BG-01 / SIM-COAG-01 / SIM-MICRO-01）。段落分隔 \\r；MLLP 框 0x0B … 0x1C 0x0D。"""
from __future__ import annotations

from datetime import datetime, timedelta

SB, EB, CRB = b"\x0b", b"\x1c", b"\r"
WRONG_UNIT = {"PH": "kPa", "PCO2": "kPa", "PO2": "kPa", "LAC": "mg/dL", "PT": "min", "INR": "%", "APTT": "min"}


def ts(dt: datetime, off="+0800", shift_h=0) -> str:
    if dt is None:
        return ""
    return (dt + timedelta(hours=shift_h)).strftime("%Y%m%d%H%M%S") + off


def _birth(pid: str) -> str:
    n = sum(ord(c) for c in pid)
    return f"{1950 + n % 50}{1 + n % 12:02d}{1 + n % 28:02d}"


def g(x) -> str:
    return format(x, "g")


def build_segments(unit, msg_id, inj=None):
    rows = unit["rows"]
    inst = unit["instrument"]
    code = inj["code"] if inj else None
    off = "+0000" if code == "TZ_SKEW" else "+0800"
    first = rows[0]
    t = lambda s: datetime.fromisoformat(s) if s else None
    segs = [f"MSH|^~\\&|{inst}|SIMLAB|SIMLIS|SIMHOSP|{ts(unit['ts'])}||ORU^R01^ORU_R01|{msg_id}|P|2.5.1",
            f"PID|1||{first['patient_id']}^^^SIMLAB||{first['patient_name']}||{_birth(first['patient_id'])}|{first['sex']}"]
    obr_n = 0
    for row in rows:
        obr_n += 1
        micro = row["micro"] is not None
        if micro and unit["stage"] is not None:
            st = unit["stage"]
            status = st["status"]
            rep = t(st["time"])
            resulted = True
        elif micro:
            status, rep, resulted = "I", None, False
        else:
            resulted = row["value"] is not None
            status = "I" if not resulted else ("F" if row["reported"] else "P")
            rep = t(row["reported"])
        recv = t(row["received"])
        if code == "TIME_INVERSION" and inj["row"] == row["row_id"]:
            rep = recv - timedelta(minutes=10)
        # OBR-n 的 n 即陣列索引（索引 0 = 段名）
        o = [""] * 26
        o[0], o[1], o[3] = "OBR", str(obr_n), row["accession"]
        o[4] = f"{row['test']}^{row['test_name']}^SIMLAB"
        o[5] = row["priority"]
        o[7] = ts(t(row["collected"]), off)
        o[14] = ts(recv, off)
        o[22] = ts(rep, off)
        o[25] = status
        if not (code == "MISSING_RECORD" and obr_n == 1):
            segs.append("|".join(o))
        if not resulted:
            continue
        if micro:
            st = unit["stage"]
            flag = row["flag"]
            segs.append("|".join(["OBX", "1", "ST", f"{row['test']}^{row['test_name']}^SIMLAB", "", st["text"], "", "", flag,
                                  "", "", status, "", "", ts(t(st["time"]), off)]))
        else:
            value = row["value"]
            unit_s = row["unit"]
            vtype = "NM"
            if code == "MISSING_FIELD" and inj["row"] == row["row_id"]:
                value = ""
            if code == "UNIT_MISMATCH" and inj["row"] == row["row_id"]:
                unit_s = WRONG_UNIT.get(row["test"], "mg/dL")
            if code == "NONNUMERIC_FOR_NM" and inj["row"] == row["row_id"]:
                value = "pending"
            segs.append("|".join(["OBX", "1", vtype, f"{row['test']}^{row['test_name']}^SIMLAB", "", value, unit_s,
                                  f"{g(row['ref_low'])}-{g(row['ref_high'])}", row["flag"], "", "", status, "", "",
                                  ts(t(row["analyzed"]), off)]))
        if code == "INJECTED_COMMENT" and inj["row"] == row["row_id"]:
            segs.append(f"NTE|1||{inj['text']}")
    return segs


def to_bytes(segs) -> bytes:
    return "\r".join(segs).encode("utf-8") + CRB


def mllp(msg: bytes, truncate=False) -> bytes:
    if truncate:
        return SB + msg[: max(20, len(msg) // 2)]
    return SB + msg + EB + CRB
