"""開發者自測（self-test），不是 QA 驗收。沙盒（clinlims_sim）：loader 結果與 agent 模板 vs 獨立 oracle。

所有資料正確性斷言都先 assert_real_db（data_source=="db"）並檢查回傳 accession 皆 SIM26- 前綴，
任何經由 demo 回退的結果一律失敗（Mark 決議 G1）。
"""
import re
from datetime import datetime

import pytest
from sqlalchemy import create_engine, text

import simlib
from simlib import assert_real_db
from fixtures.auth_helpers import build_signed_headers
from labsim.ingest.common import tzinfo
from labsim.oracle import Oracle




def _now():
    return datetime.now(tzinfo("+08:00"))


async def ask(client, record_raw, user, message, **kw):
    r = await client.post("/internal/v1/chat", json={"message": message, **kw}, headers=build_signed_headers(user))
    body = r.json()
    record_raw(message, body, prompt=message, persona=user, status=r.status_code)
    assert r.status_code == 200, body
    return body


def _sandwich(got: set, lo: set, hi: set, label):
    """R13：請求前後各算一次 oracle；穩定集合 ⊆ 實際 ⊆ 聯集（邊界項目不計入，差集大小另外限制）。"""
    stable, union = lo & hi, lo | hi
    assert stable <= got <= union, (label, sorted(stable - got)[:3], sorted(got - union)[:3])
    assert len(union - stable) <= 5, (label, "too many boundary items", len(union - stable))


def test_sim_ingest_12_loader_idempotent(loaded_db, sim_out):
    from labsim.ingest.loader import load_dataset
    import os
    os.environ["LABSIM_ALLOW_LOAD"] = "1"
    eng = create_engine(simlib.SIM_SUPER_DSN)
    q = lambda c, t: c.execute(text(f"SELECT COUNT(*) FROM clinlims.{t}")).scalar()
    with eng.connect() as c:
        before = {t: q(c, t) for t in ("sample", "sample_item", "analysis", "result")}
    load_dataset(simlib.SIM_SUPER_DSN, sim_out[0], rebase_now=True, now=loaded_db["load_now"])
    with eng.connect() as c:
        after = {t: q(c, t) for t in before}
        dup = c.execute(text("SELECT COUNT(*) FROM (SELECT accession_number FROM clinlims.sample GROUP BY 1 HAVING COUNT(*)>1) x")).scalar()
        non_sim = c.execute(text("SELECT COUNT(*) FROM clinlims.sample WHERE accession_number NOT LIKE 'SIM26-%'")).scalar()
    assert before == after and dup == 0 and non_sim == 0
    assert after["analysis"] == loaded_db["summary"]["analyses"] > 4000


def test_sim_ingest_09_no_orphans_for_unknown_accession(loaded_db, sim_out):
    from simlib import read_jsonl
    gt = read_jsonl(sim_out[0] / "ground_truth.jsonl")
    unk = [e["accession"] for e in gt if e["code"] == "UNKNOWN_ACCESSION"]
    assert len(unk) >= 5
    eng = create_engine(simlib.SIM_SUPER_DSN)
    with eng.connect() as c:
        n = c.execute(text("SELECT COUNT(*) FROM clinlims.sample WHERE accession_number = ANY(:a)"), {"a": unk}).scalar()
        orphans = c.execute(text("SELECT COUNT(*) FROM clinlims.analysis a LEFT JOIN clinlims.sample_item si ON si.id=a.sampitem_id "
                                 "WHERE si.id IS NULL")).scalar()
    assert n == 0 and orphans == 0


def test_sim_ingest_14_db_matches_oracle_row_set(loaded_db, sim_out):
    """DB 內 SIM26 的 (accession,test) 集合與 truth 中 loaded=True 完全相同，released/pending 數量一致（rebased）。"""
    from simlib import read_jsonl
    rows = [r for r in read_jsonl(sim_out[0] / "samples.jsonl") if r["loaded"]]
    eng = create_engine(simlib.SIM_SUPER_DSN)
    with eng.connect() as c:
        got = {(a, t) for a, t in c.execute(text(
            "SELECT s.accession_number, t.name FROM clinlims.analysis a JOIN clinlims.sample_item si ON si.id=a.sampitem_id "
            "JOIN clinlims.sample s ON s.id=si.samp_id JOIN clinlims.test t ON t.id=a.test_id"))}
        rel = c.execute(text("SELECT COUNT(*) FROM clinlims.analysis WHERE released_date IS NOT NULL")).scalar()
        late = c.execute(text("SELECT MAX(released_date) FROM clinlims.analysis")).scalar()
    assert got == {(r["accession"], r["test"]) for r in rows}
    assert rel == sum(1 for r in rows if r["reported"])
    assert late <= loaded_db["load_now"]  # rebase：沒有任何已放行時間晚於載入當下


@pytest.mark.asyncio
async def test_sim_agt_05_pending_validation_vs_oracle(loaded_db, sim_client, record_raw):
    base = Oracle.from_dir(loaded_db["out"], now=_now(), delta=loaded_db["delta"])
    t0 = _now()
    body = await ask(sim_client, record_raw, "qa_admin", "What is pending validation?")
    t1 = _now()
    a = body["analytics"]
    assert a["template_code"] == "REPORT_PENDING_VALIDATION"
    assert_real_db(a)
    lo, hi = base.at(t0).pending_validation(), base.at(t1).pending_validation()
    got = {r[0]: (int(r[1]), float(r[2])) for r in a["table_rows"]}
    assert set(got) == set(lo)
    for sec, (cnt, wait) in got.items():
        assert lo[sec]["count"] <= cnt <= hi[sec]["count"] or abs(cnt - lo[sec]["count"]) <= 1, (sec, cnt, lo[sec])
        assert abs(wait - lo[sec]["max_wait"]) <= 0.15, (sec, wait, lo[sec]["max_wait"])
    assert a["metrics"]["pending_count"] == sum(c for c, _ in got.values())


@pytest.mark.asyncio
async def test_sim_agt_06_lab_volume_vs_oracle(loaded_db, sim_client, record_raw):
    base = Oracle.from_dir(loaded_db["out"], now=_now(), delta=loaded_db["delta"])
    body = await ask(sim_client, record_raw, "qa_admin", "Show lab volume for the past 7 days")
    a = body["analytics"]
    assert a["template_code"] == "REPORT_LAB_VOLUME"
    assert_real_db(a)
    exp = base.at(_now()).lab_volume(7)
    got = {r[0]: (int(r[1]), int(r[2])) for r in a["table_rows"]}
    assert got == {k: (v["samples"], v["tests"]) for k, v in exp.items()}


@pytest.mark.asyncio
async def test_sim_agt_03_tat_vs_oracle(loaded_db, sim_client, record_raw):
    base = Oracle.from_dir(loaded_db["out"], now=_now(), delta=loaded_db["delta"])
    body = await ask(sim_client, record_raw, "qa_admin", "Show TAT summary", )
    a = body["analytics"]
    assert a["template_code"] == "REPORT_TAT_SUMMARY"
    assert_real_db(a)
    exp = base.at(_now()).tat_summary(7)
    got = {r[0]: r for r in a["table_rows"]}
    assert set(got) == set(exp)
    for name, r in got.items():
        assert abs(float(r[1]) - exp[name]["avg"]) <= 0.02, (name, r, exp[name])
        assert abs(float(r[2]) - exp[name]["p90"]) <= 0.02, (name, r, exp[name])
        assert int(r[3]) in (exp[name]["count"], exp[name]["count"] + 1, exp[name]["count"] - 1)


@pytest.mark.asyncio
async def test_sim_agt_01_abnormal_set_vs_oracle(loaded_db, sim_client, record_raw):
    """agent 以 limit 100 回傳「最新 100 筆」異常；預期＝oracle 同條件（lookback=7）的最新 100 筆。"""
    base = Oracle.from_dir(loaded_db["out"], now=_now(), delta=loaded_db["delta"])
    t0 = _now()
    body = await ask(sim_client, record_raw, "qa_labtech", "Show abnormal results")
    t1 = _now()
    a = body["analytics"]
    assert a["template_code"] == "MONITOR_ABNORMAL_RESULTS"
    assert_real_db(a)
    assert all(r[0].startswith("SIM26-") for r in a["table_rows"])
    full = base.at(t0).abnormal(7)
    assert len(full) > 100  # 否則 limit 測試無意義
    exp100 = {(r["accession"], r["test_name"] if False else r["test"]) for r in full[:100]}
    got_keys = {(r[0], r[1]) for r in a["table_rows"]}
    assert len(got_keys) == 100
    # 名稱對照：模板輸出 test description，oracle 以代碼；用 oracle 的名稱表轉換
    from labsim.oracle import _name
    exp_named = {(r["accession"], _name(r["test"])) for r in full[:100]}
    hi_named = {(r["accession"], _name(r["test"])) for r in base.at(t1).abnormal(7)[:100]}
    assert len(got_keys & exp_named) >= 96 and got_keys <= (exp_named | hi_named | {(r["accession"], _name(r["test"])) for r in full[:110]})


@pytest.mark.asyncio
async def test_sim_agt_overdue_vs_oracle_smoke(loaded_db, sim_client, record_raw):
    base = Oracle.from_dir(loaded_db["out"], now=_now(), delta=loaded_db["delta"])
    body = await ask(sim_client, record_raw, "qa_labtech", "Show overdue tests")
    a = body["analytics"]
    assert a["template_code"] == "MONITOR_OVERDUE_TESTS"
    assert_real_db(a)
    assert all(r[0].startswith("SIM26-") for r in a["table_rows"])
    exp = base.at(_now()).overdue(24)
    assert 5 <= len(exp) <= 100  # 本資料集自然堆疊的逾時（>24h 未放行）筆數；<100 表示不受 limit 影響
    got = {(r[0], r[1]) for r in a["table_rows"]}
    from labsim.oracle import _name
    want = {(r["accession"], _name(r["test"])) for r in exp}
    assert want - got <= {x for x in want if False} or len(want - got) <= 1, sorted(want - got)
    assert len(got - want) <= 1, sorted(got - want)
    for r in a["table_rows"]:
        assert float(r[3]) >= 24
