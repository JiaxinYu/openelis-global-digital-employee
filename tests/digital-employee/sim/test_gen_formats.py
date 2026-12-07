"""開發者自測（self-test），不是 QA 驗收。SIM-GEN-11/12/13/15：格式 validator 與 writer 分開實作。

validator 的 checksum 以逐位元組 XOR-free 的獨立寫法（functools.reduce 取 &0xFF 累加）計算，不 import writer。
"""
import functools
import io
import csv
import re

import pytest

from conftest import read_jsonl


def _csum(b: bytes) -> str:
    return "%02X" % (functools.reduce(lambda acc, x: (acc + x) & 0xFF, b, 0))


FRAME = re.compile(rb"\x02([0-7])(.*?)([\x03\x17])([0-9A-F]{2})\r\n", re.S)


def validate_astm(raw: bytes, expect_errors: int):
    """回傳 (message_count, errors)；errors 是違規訊息序號集合。"""
    msgs = raw.split(b"\x05")[1:]
    bad = set()
    for i, m in enumerate(msgs):
        assert m.endswith(b"\x04"), f"msg {i} missing EOT"
        body = m[:-1]
        pos = 0
        fn_expected = 1
        recs = []
        buf = b""
        ok = True
        for fm in FRAME.finditer(body):
            if fm.start() != pos:
                ok = False
            pos = fm.end()
            fn = int(fm.group(1))
            if fn != fn_expected % 8:
                ok = False
            fn_expected += 1
            if _csum(body[fm.start() + 1: fm.end() - 4]) != fm.group(4).decode():
                ok = False
            data = fm.group(2)
            assert len(data) <= 240
            buf += data
            if fm.group(3) == b"\x03":
                recs.append(buf)
                buf = b""
        if pos != len(body):
            ok = False
        types = [r[:1].decode() for r in recs]
        if ok:
            # H → P → (O R* C*)+ → L
            seq = "".join(types)
            ok = bool(re.fullmatch(r"HP(O(R|C)*)+L", seq)) and recs[-1].endswith(b"\r")
            for r in recs:
                f = r.rstrip(b"\r").split(b"|")
                n = {"H": 14, "P": 9, "O": 26, "R": 14}.get(f[0].decode())
                if n and len(f) < n:
                    ok = False
        if not ok:
            bad.add(i)
    return len(msgs), bad


def test_sim_gen_11_astm_valid_and_ledger_exact(sim_out):
    """validator 找到的壞訊息數 == ledger 中 BAD_CHECKSUM + MISSING_RECORD（含重複送出的拷貝），無未登記錯誤。"""
    out, _ = sim_out
    gt = read_jsonl(out / "ground_truth.jsonl")
    for rel in ("chem/SIM-CHEM-01.astm", "hema/SIM-HEMA-01.astm"):
        n, bad = validate_astm((out / rel).read_bytes(), 0)
        expected = sum(1 for e in gt if e.get("file") == rel and e["code"] in ("BAD_CHECKSUM", "MISSING_RECORD"))
        assert len(bad) == expected, (rel, len(bad), expected)


def split_hl7_mllp(raw: bytes):
    """回傳 [(message_bytes, terminated)]；每個 0x0B 起新訊息。"""
    out = []
    for chunk in raw.split(b"\x0b")[1:]:
        if chunk.endswith(b"\x1c\r"):
            out.append((chunk[:-2], True))
        else:
            out.append((chunk, False))
    return out


@pytest.mark.parametrize("rel", ["poct_bg/SIM-BG-01.mllp", "coag/SIM-COAG-01.mllp", "micro/SIM-MICRO-01.mllp"])
def test_sim_gen_12_hl7_valid(sim_out, rel):
    out, _ = sim_out
    gt = read_jsonl(out / "ground_truth.jsonl")
    msgs = split_hl7_mllp((out / rel).read_bytes())
    assert len(msgs) > 100
    ids = {}
    bad = 0
    for m, term in msgs:
        if not term:
            bad += 1
            continue
        segs = m.split(b"\r")
        assert segs[-1] == b""
        segs = [s.decode() for s in segs[:-1]]
        problems = []
        if not segs or not segs[0].startswith("MSH|^~\\&|"):
            problems.append("msh")
        else:
            f = segs[0].split("|")
            if f[8] != "ORU^R01^ORU_R01" or f[11] != "2.5.1":
                problems.append("msh9/12")
            ids[f[9]] = ids.get(f[9], 0) + 1
        seen_obr = False
        for s in segs:
            if s.startswith("OBR|"):
                seen_obr = True
            if s.startswith("OBX|") and not seen_obr:
                problems.append("obx_without_obr")
            if s.startswith("OBX|"):
                seen_obr = False  # 每個 OBX 前必須有自己的 OBR（本模擬每個項目一組 OBR+OBX）
        for s in segs:
            if s.startswith("OBX|"):
                f = s.split("|")
                if f[2] == "NM" and f[5] != "":
                    try:
                        float(f[5])
                    except ValueError:
                        problems.append("nm_not_numeric")
        if problems:
            bad += 1
    inj_bad = sum(1 for e in gt if e.get("file") == rel.replace(".mllp", ".hl7") and e["code"] in ("TRUNCATED", "MISSING_RECORD", "NONNUMERIC_FOR_NM"))
    # 重複 MSH-10 僅由 DUPLICATE 造成
    dup_ids = sum(1 for v in ids.values() if v > 1)
    dup_ledger = sum(1 for e in gt if e.get("file") == rel.replace(".mllp", ".hl7") and e["code"] == "DUPLICATE")
    assert dup_ids == dup_ledger, (dup_ids, dup_ledger)
    assert bad == inj_bad, (rel, bad, inj_bad)


def test_sim_gen_13_csv_variants(sim_out):
    out, _ = sim_out
    gt = read_jsonl(out / "ground_truth.jsonl")
    spec = {"csv/SIM-FILE-01.csv": ("utf-8-sig", ","), "csv/SIM-FILE-01.big5.csv": ("big5", ","),
            "csv/SIM-FILE-01.semi.csv": ("utf-8", ";")}
    total = 0
    for rel, (enc, delim) in spec.items():
        raw = (out / rel).read_bytes()
        if enc == "utf-8-sig":
            assert raw.startswith(b"\xef\xbb\xbf")
        text = raw.decode(enc)
        rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=delim))
        assert rows[0][0] == "accession" and len(rows[0]) == 17
        assert all(len(r) == 17 for r in rows), rel
        total += len(rows) - 1
        if delim == ";":
            vals = [r[3] for r in rows[1:] if r[3]]
            assert any("," in v for v in vals)  # 小數逗號
    assert total >= 40
    assert (out / "csv/SIM-FILE-01.big5.csv").read_bytes()
    # Big5 位元組直接以 UTF-8 解碼必須失敗（BAD_ENCODING 偵測的前提）
    raw = (out / "csv/SIM-FILE-01.big5.csv").read_bytes()
    if any(b > 0x7F for b in raw):
        with pytest.raises(UnicodeDecodeError):
            raw.decode("utf-8")


def test_sim_gen_15_ground_truth_complete(sim_out):
    out, _ = sim_out
    gt = read_jsonl(out / "ground_truth.jsonl")
    rows = read_jsonl(out / "samples.jsonl")
    codes = {e["code"] for e in gt}
    assert codes >= {"BAD_CHECKSUM", "TRUNCATED", "MISSING_FIELD", "MISSING_RECORD", "DUPLICATE", "UNIT_MISMATCH",
                     "TIME_INVERSION", "TZ_SKEW", "UNKNOWN_ACCESSION", "NONNUMERIC_FOR_NM", "INJECTED_COMMENT",
                     "OUT_OF_ORDER_MICRO"}
    from collections import Counter
    cnt = Counter(e["code"] for e in gt)
    for c in codes:
        assert cnt[c] >= 5, (c, cnt[c])  # 每個錯誤碼至少 5 次
    ids = {e["error_id"] for e in gt}
    assert len(ids) == len(gt)
    for e in gt:
        assert "file" in e and "ordinal" in e, e
    row_err = {eid for r in rows for eid in r["error_ids"]}
    for e in gt:
        if e["affected_rows"]:
            assert e["error_id"] in row_err
    # 被拒絕／隔離的列 loaded=False，且都登記在 ledger
    for r in rows:
        if r["skip_reason"] and r["skip_reason"].startswith("error:"):
            assert r["error_ids"], r["row_id"]
            assert not r["loaded"]
