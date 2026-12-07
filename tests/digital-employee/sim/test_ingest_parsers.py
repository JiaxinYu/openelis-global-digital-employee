"""開發者自測（self-test），不是 QA 驗收。SIM-INGEST-01–08/10/11：解析器 vs ground truth。

斷言策略：解析器輸出（接受列＋拒絕/隔離 issue）必須與 samples.jsonl/ground_truth.jsonl 的「預期」逐列相等，
不可以只比筆數；每個 ledger 項目必須在 issue 中以正確原因碼出現，且沒有 ledger 以外的 issue（無漏報／誤報）。
"""
from collections import Counter

import pytest

from simlib import read_jsonl


@pytest.fixture(scope="module")
def parsed(sim_out):
    from labsim.ingest.normalize import ingest_directory
    out, _ = sim_out
    return ingest_directory(out)


@pytest.fixture(scope="module")
def truth(sim_out):
    out, _ = sim_out
    return read_jsonl(out / "samples.jsonl"), read_jsonl(out / "ground_truth.jsonl")


def _key(r):
    return (r["accession"], r["test"])


def test_sim_ingest_01_04_10_accepted_equals_truth(parsed, truth):
    rows, gt = truth
    expected = {_key(r): r for r in rows if r["loaded"]}
    got = {_key(r): r for r in parsed.accepted}
    assert set(got) == set(expected), (len(got), len(expected), sorted(set(got) ^ set(expected))[:5])
    bad = 0
    for k, e in expected.items():
        g = got[k]
        if e["micro"]:
            assert g["value"] == e["value"], (k, g["value"], e["value"])
            assert g["state"] == e["state"], (k, g["state"], e["state"])
            for f in ("received", "reported"):
                assert g[f] == e[f], (k, f)
            assert g["analyzed"] == e["analyzed"], (k, "analyzed")
            continue
        # 僅有「訂單、尚無結果」的列（pending_analysis）訊息本身不帶 unit/flag/參考範圍，只比對時間與狀態
        fields = ("value", "unit", "flag", "collected", "received", "analyzed", "reported") if e["value"] is not None \
            else ("value", "collected", "received", "analyzed", "reported")
        for f in fields:
            if g[f] != e[f]:
                bad += 1
                raise AssertionError((k, f, g[f], e[f]))
        if e["value"] is not None:
            assert (g["ref_low"], g["ref_high"]) == (e["ref_low"], e["ref_high"]), k
        assert g["patient_id"] == e["patient_id"]
        assert g["state"] == e["state"], (k, g["state"], e["state"])
    assert bad == 0


def test_sim_ingest_02_03_05_07_08_issues_match_ledger(parsed, truth):
    """每個 reject/quarantine 型 ledger 都以正確原因碼被偵測；沒有 ledger 以外的 issue。"""
    rows, gt = truth
    exp = Counter()
    for e in gt:
        if e["disposition"] in ("reject", "quarantine"):
            exp[(e["code"], e["expected_reason"])] += 1
    got = Counter((i["error_code"], i["reason"]) for i in parsed.issues if i["disposition"] in ("reject", "quarantine"))
    # issue 的 error_code 由 ledger 對應（以 error_id 反查）：parser 不知道 ledger，故只比 reason 計數
    exp_reason = Counter(e["expected_reason"] for e in gt if e["disposition"] in ("reject", "quarantine"))
    got_reason = Counter(i["reason"] for i in parsed.issues if i["disposition"] in ("reject", "quarantine"))
    assert got_reason == exp_reason, (got_reason, exp_reason)


def test_sim_ingest_02_each_issue_located(parsed, truth):
    """能定位 accession 的 issue 必須與 ledger 的 (accession, 原因) 完全一致；
    框架層錯誤（無法取得 accession：ASTM_CHECKSUM / TRUNCATED / MISSING_RECORD）以原因計數比對。"""
    rows, gt = truth
    FRAME = {"ASTM_CHECKSUM", "TRUNCATED", "MISSING_RECORD"}
    exp = Counter((e["accession"], e["expected_reason"]) for e in gt
                  if e["disposition"] in ("reject", "quarantine") and e["expected_reason"] not in FRAME)
    got = Counter((i["accession"], i["reason"]) for i in parsed.issues
                  if i["disposition"] in ("reject", "quarantine") and i["reason"] not in FRAME)
    assert got == exp
    exp_f = Counter(e["expected_reason"] for e in gt if e["expected_reason"] in FRAME)
    got_f = Counter(i["reason"] for i in parsed.issues if i["reason"] in FRAME)
    assert got_f == exp_f


def test_sim_ingest_06_duplicates_counted_not_loaded(parsed, truth):
    rows, gt = truth
    n_dup = sum(1 for e in gt if e["code"] == "DUPLICATE")
    assert parsed.duplicates == n_dup, (parsed.duplicates, n_dup)
    keys = [_key(r) for r in parsed.accepted]
    assert len(keys) == len(set(keys))


def test_sim_ingest_09_unknown_accession_rejected(parsed, truth, sim_out):
    out, _ = sim_out
    orders = set((out / "orders.txt").read_text().split())
    unk = [i for i in parsed.issues if i["reason"] == "UNKNOWN_ACCESSION"]
    assert unk and all(i["accession"] not in orders for i in unk)
    assert all(r["accession"] in orders for r in parsed.accepted)


def test_sim_ingest_11_micro_out_of_order(parsed, truth):
    rows, gt = truth
    ooo = [e for e in gt if e["code"] == "OUT_OF_ORDER_MICRO"]
    assert len(ooo) >= 5
    got = {_key(r): r for r in parsed.accepted}
    truth_by = {r["row_id"]: r for r in rows}
    for e in ooo:
        rid = e["affected_rows"][0]
        acc, test = rid.split("|")
        t = truth_by[rid]
        g = got[(acc, test)]
        assert g["value"] == t["value"], (rid, e["subtype"], g["value"], t["value"])
        if any(s["status"] == "F" for s in t["micro"]["stages"]):
            assert g["reported"] == t["reported"] and g["state"] == "reported", (rid, e["subtype"])


def test_sim_ingest_10_csv_encoding_error_detected(sim_out):
    from labsim.ingest.csv_parser import parse_csv
    out, _ = sim_out
    raw = (out / "csv/SIM-FILE-01.big5.csv").read_bytes()
    orders = set((out / "orders.txt").read_text().split())
    res = parse_csv(raw, encoding="utf-8", delimiter=",", decimal=".", orders=orders, source="x")
    assert res.accepted == []
    assert [i["reason"] for i in res.issues] == ["BAD_ENCODING"]
    ok = parse_csv(raw, encoding="big5", delimiter=",", decimal=".", orders=orders, source="x")
    assert ok.accepted


def test_sim_ingest_10_csv_decimal_comma(sim_out, truth):
    from labsim.ingest.csv_parser import parse_csv
    out, _ = sim_out
    rows, _ = truth
    truth_by = {r["row_id"]: r for r in rows}
    orders = set((out / "orders.txt").read_text().split())
    res = parse_csv((out / "csv/SIM-FILE-01.semi.csv").read_bytes(), encoding="utf-8", delimiter=";", decimal=",",
                    orders=orders, source="semi")
    assert res.accepted
    for r in res.accepted:
        t = truth_by[f"{r['accession']}|{r['test']}"]
        assert r["value"] == t["value"] and r["ref_low"] == t["ref_low"]
