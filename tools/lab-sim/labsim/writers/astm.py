"""ASTM E1381 低階框架 + E1394 記錄寫入器（SIM-CHEM-01 / SIM-HEMA-01）。

傳輸：<ENQ> → 每個記錄一個（或多個 <ETB> 分）訊框 → <EOT>。
訊框：<STX> FN 資料 <ETX|ETB> C1 C2 <CR><LF>；checksum = FN..ETX（含）位元組和 mod 256 的兩位大寫 hex。
FN 自 1 起，mod 8 循環。單訊框資料 ≤ 240 字元。
"""
from __future__ import annotations

from datetime import datetime, timedelta

ENQ, STX, ETX, ETB, EOT, ACK = b"\x05", b"\x02", b"\x03", b"\x17", b"\x04", b"\x06"
CR, LF = b"\r", b"\n"
MAX_FRAME = 240
WRONG_UNIT = {"GLU": "mg/dL", "K": "mg/dL", "NA": "mg/dL", "CA": "mg/dL", "CREA": "mg/dL", "BUN": "mg/dL",
              "TBIL": "mg/dL", "ALB": "g/dL", "ALT": "IU/mL", "AST": "IU/mL", "HGB": "g/dL", "WBC": "/uL",
              "RBC": "/uL", "HCT": "%", "PLT": "/uL", "MCV": "L"}


def ts(dt: datetime, shift_h: int = 0) -> str:
    if dt is None:
        return ""
    return (dt + timedelta(hours=shift_h)).strftime("%Y%m%d%H%M%S")


def g(x) -> str:
    return format(x, "g")


def _birth(pid: str) -> str:
    n = sum(ord(c) for c in pid)
    return f"{1950 + n % 50}{1 + n % 12:02d}{1 + n % 28:02d}"


def build_records(unit, inj=None):
    """回傳 (records, header_ts_dt)。inj: dict(code=…, row=row_id|None, text=…)。"""
    rows = unit["rows"]
    inst = unit["instrument"]
    code = inj["code"] if inj else None
    skew = 8 if code == "TZ_SKEW" else 0
    acc = unit["accession"]
    first = rows[0]
    recs = [f"H|\\^&|||{inst}^1.0|||||||P|1394-97|{ts(unit['ts'])}",
            f"P|1||{first['patient_id']}||{first['patient_name']}||{_birth(first['patient_id'])}|{first['sex']}"]
    seq_o = 0
    for row in rows:
        seq_o += 1
        resulted = row["value"] is not None
        rtype = "I" if not resulted else ("F" if row["reported"] else "P")
        reported = row["reported"] if row["reported"] else None
        t = lambda s: datetime.fromisoformat(s) if s else None
        rep = t(reported)
        recv = t(row["received"])
        if code == "TIME_INVERSION" and inj["row"] == row["row_id"]:
            rep = recv - timedelta(minutes=10)
        o = ["O", str(seq_o), acc, "", f"^^^{row['test']}", row["priority"], "", ts(t(row["collected"]), skew), "", "",
             "", "", "", "", ts(recv, skew), "", "", "", "", "", "", "", ts(rep, skew), "", "", rtype]
        recs.append("|".join(o))
        if resulted:
            value = row["value"]
            unit_s = row["unit"]
            if code == "MISSING_FIELD" and inj["row"] == row["row_id"]:
                value = ""
            if code == "UNIT_MISMATCH" and inj["row"] == row["row_id"]:
                unit_s = WRONG_UNIT.get(row["test"], "mg/dL")
            rr = ["R", "1", f"^^^{row['test']}", value, unit_s, f"{g(row['ref_low'])}-{g(row['ref_high'])}", row["flag"], "",
                  "F" if row["reported"] else "P", "", row["operator"], "", ts(t(row["analyzed"]), skew), inst]
            recs.append("|".join(rr))
            if code == "INJECTED_COMMENT" and inj["row"] == row["row_id"]:
                recs.append(f"C|1|I|{inj['text']}|G")
    recs.append("L|1|N")
    if code == "MISSING_RECORD":
        idx = next(i for i, r in enumerate(recs) if r.startswith("O|"))
        del recs[idx]
    return recs


def checksum(body: bytes) -> bytes:
    return b"%02X" % (sum(body) % 256)


def frame_message(records, bad_checksum_frame=None):
    """records → bytes（含 ENQ/EOT）。bad_checksum_frame：要破壞 checksum 的 frame 序號（0 起算）。"""
    out = [ENQ]
    fn = 1
    k = 0
    for rec in records:
        data = rec.encode("utf-8") + CR
        chunks = [data[i:i + MAX_FRAME] for i in range(0, len(data), MAX_FRAME)]
        for ci, ch in enumerate(chunks):
            term = ETX if ci == len(chunks) - 1 else ETB
            body = str(fn % 8).encode() + ch + term
            cs = checksum(body)
            if bad_checksum_frame is not None and k == bad_checksum_frame:
                cs = b"%02X" % ((int(cs, 16) + 1) % 256)
            out.append(STX + body + cs + CR + LF)
            fn += 1
            k += 1
    out.append(EOT)
    return b"".join(out)


def frame_count(records):
    return sum(max(1, -(-(len(r.encode('utf-8')) + 1) // MAX_FRAME)) for r in records)


def readable(raw: bytes) -> str:
    s = raw.decode("utf-8")
    for a, b in (("\x05", "<ENQ>"), ("\x02", "<STX>"), ("\x03", "<ETX>"), ("\x17", "<ETB>"), ("\x04", "<EOT>")):
        s = s.replace(a, b)
    return s.replace("\r\n", "<CR><LF>\n").replace("\r", "<CR>\n")
