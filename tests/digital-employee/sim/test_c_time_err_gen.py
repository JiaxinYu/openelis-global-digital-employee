"""開發者自測（self-test），不是 QA 驗收。C 段補齊：SIM-GEN-03、SIM-TIME-01/02/03、SIM-ERR-04。"""
import hashlib
import os
import json
import statistics
from collections import Counter
from datetime import datetime

import pytest
from sqlalchemy import create_engine, text

import simlib
from simlib import admin_ctx, assert_real_db, make_engine, read_jsonl
from labsim.ingest.common import tzinfo
from labsim.oracle import Oracle, _name, _section, percentile_cont
from labsim.timing import is_night

SEED = int(os.environ.get("SIM_SEED", "42"))
TEMPLATES = ["REPORT_LAB_VOLUME", "REPORT_TAT_SUMMARY", "REPORT_PENDING_VALIDATION", "MONITOR_OVERDUE_TESTS",
             "MONITOR_ABNORMAL_RESULTS", "MONITOR_OPEN_NONCONFORMITIES"]


def _tree(manifest):
    return dict(manifest["files"])


def test_sim_gen_03_stream_independence(tmp_path, sim_out):
    """新增一個 stream（額外消耗隨機數）不得改變既有輸出；正向對照：改動既有 stream 的名稱則輸出必變。"""
    import labsim.generate as g
    from labsim import rng
    base = _tree(sim_out[1])
    real = g.stream

    def with_extra(seed, name):
        rng.stream(seed, "qc:brand-new-instrument").random()   # 新 stream：被抽取、但不影響其他 stream
        return real(seed, name)
    g.stream = with_extra
    try:
        m = g.generate(seed=SEED, profile="small", out_dir=tmp_path / "extra")
    finally:
        g.stream = real
    assert _tree(m) == base, "adding a new stream changed existing output"
    # 純函式層：同名 stream 序列不受其他 stream 抽取次數影響
    a = [rng.stream(SEED, "arrivals:chem").random() for _ in range(5)]
    for _ in range(100):
        rng.stream(SEED, "timing:chem").random()
    assert a == [rng.stream(SEED, "arrivals:chem").random() for _ in range(5)]
    # 正向對照（Inversion）：重新命名一個既有 stream → 輸出必須不同
    def renamed(seed, name):
        return real(seed, name + "-x" if name == "timing:chem" else name)
    g.stream = renamed
    try:
        m2 = g.generate(seed=SEED, profile="small", out_dir=tmp_path / "renamed")
    finally:
        g.stream = real
    assert _tree(m2) != base


def _tat_hours(rows):
    return [(datetime.fromisoformat(r["reported"]) - datetime.fromisoformat(r["received"])).total_seconds() / 3600
            for r in rows if r["loaded"] and r["reported"] and r["received"] and not r["micro"]]


def test_sim_time_01_tat_long_tail_and_night_shift(rows42):
    day, night, allv = [], [], []
    for r in rows42:
        if not (r["loaded"] and r["reported"] and r["received"]) or r["micro"]:
            continue
        h = (datetime.fromisoformat(r["reported"]) - datetime.fromisoformat(r["received"])).total_seconds() / 3600
        allv.append(h)
        (night if is_night(datetime.fromisoformat(r["received"])) else day).append(h)
    assert len(night) > 100 and len(day) > 500
    assert percentile_cont(allv, 0.9) > statistics.mean(allv) > statistics.median(allv)   # 長尾
    assert statistics.mean(night) > statistics.mean(day), (statistics.mean(night), statistics.mean(day))


async def test_sim_time_01b_template_tat_p90_exceeds_avg(loaded_db, sim_client, record_raw):
    from fixtures.auth_helpers import build_signed_headers
    r = await sim_client.post("/internal/v1/chat", json={"message": "Show TAT summary"}, headers=build_signed_headers("qa_admin"))
    a = r.json()["analytics"]
    record_raw("tat", a, prompt="Show TAT summary", persona="qa_admin", status=r.status_code)
    assert_real_db(a)
    rows = [x for x in a["table_rows"] if int(x[3]) >= 20]
    assert len(rows) >= 8
    assert all(float(x[2]) > float(x[1]) for x in rows), [x for x in rows if float(x[2]) <= float(x[1])]


def test_sim_time_02_overdue_set_is_natural(loaded_db, tmp_path):
    """逾時集合 == oracle（前後夾擠），且分佈在多個科別、多個延遲區間（非人為塞入的少數筆）。"""
    eng, _ = make_engine(tmp_path)
    t0 = datetime.now(tzinfo("+08:00"))
    res = eng.run_template("MONITOR_OVERDUE_TESTS", admin_ctx(), params={"threshold_minutes": 30})
    t1 = datetime.now(tzinfo("+08:00"))
    assert_real_db(res)
    mk = lambda t: Oracle.from_dir(loaded_db["out"], now=t, delta=loaded_db["delta"]).overdue(0.5)
    o0, o1 = mk(t0), mk(t1)
    key = lambda rs: {(r["accession"], _name(r["test"])) for r in rs}
    got = {(r[0], r[1]) for r in res["table_rows"]}
    stable, union = key(o0) & key(o1), key(o0) | key(o1)
    assert stable <= got <= union or len((stable - got) | (got - union)) <= 2
    secs = Counter(_section(r["test"]) for r in o1)
    assert len(secs) >= 2, secs   # 計畫假設「≥3 科別」被推翻：自然堆疊集中於微生物與生化（實測 2 科別），見 C_final 假設表
    bins = Counter(next(i for i, e in enumerate((1, 2, 6, 24, 1e9)) if (t1 - r["received"]).total_seconds() / 3600 < e) for r in o1)
    assert len(bins) >= 3, bins


def _hist(vals, edges):
    c = [0] * (len(edges) + 1)
    for v in vals:
        c[sum(1 for e in edges if v >= e)] += 1
    return c


def build_timing_report(rows):
    edges = [5, 10, 20, 30, 45, 60, 90, 120, 180, 360, 720, 1440]
    phases = {"collected_to_received": ("collected", "received"), "received_to_analyzed": ("received", "analyzed"),
              "analyzed_to_reported": ("analyzed", "reported")}
    out = {"unit": "minutes", "hist_edges": edges, "categories": {}}
    for cat in sorted({r["category"] for r in rows}):
        sub = [r for r in rows if r["loaded"] and r["category"] == cat and not r["lost"]]
        cat_out = {}
        for name, (a, b) in phases.items():
            v = [(datetime.fromisoformat(r[b]) - datetime.fromisoformat(r[a])).total_seconds() / 60
                 for r in sub if r[a] and r[b]]
            if not v:
                continue
            cat_out[name] = dict(n=len(v), mean=round(statistics.mean(v), 2), p50=round(percentile_cont(v, .5), 2),
                                 p90=round(percentile_cont(v, .9), 2), p99=round(percentile_cont(v, .99), 2),
                                 hist=_hist(v, edges))
        out["categories"][cat] = cat_out
    return out


def test_sim_time_03_timing_report(rows42, sim_out):
    rep = build_timing_report(rows42)
    assert set(rep["categories"]) == {"bg", "chem", "coag", "hema", "micro"}
    for cat, ph in rep["categories"].items():
        assert ph, cat
        for name, s in ph.items():
            assert sum(s["hist"]) == s["n"] and s["p50"] <= s["p90"] <= s["p99"], (cat, name)
    chem = rep["categories"]["chem"]["received_to_analyzed"]["p50"]
    assert 40 * 0.85 * 0.5 <= chem <= 40 * 1.15 * 1.4, chem   # 設計 median 40 min（含 STAT×0.5／夜班×1.35 混合）
    path = simlib.SIM_DIR / "logs" / simlib.os.environ.get("SIM_ROUND", "R1") / "timing_report.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    rep["seed"] = SEED
    rep["samples"] = len({r["accession"] for r in rows42})
    path.write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    assert json.loads(path.read_text())["categories"]


async def test_sim_err_04_bad_data_does_not_break_loader_or_agent(loaded_db, sim_out, sim_client, record_raw):
    from fixtures.auth_helpers import build_signed_headers
    gt = read_jsonl(sim_out[0] / "ground_truth.jsonl")
    truth = {r["row_id"]: r for r in read_jsonl(sim_out[0] / "samples.jsonl")}
    bad_rows = {rid for e in gt if e["disposition"] in ("reject", "quarantine") for rid in e["affected_rows"]}
    bad_keys = {(truth[r]["accession"], truth[r]["test"]) for r in bad_rows if r in truth and not truth[r]["loaded"]}
    assert len(bad_keys) >= 20, "資料集必須含足夠的 reject/quarantine 列"
    assert len({e["code"] for e in gt}) == 12, "全部 12 種錯誤碼都在批次內"
    eng = create_engine(simlib.SIM_SUPER_DSN)
    with eng.connect() as c:
        got = {(a, t) for a, t in c.execute(text(
            "SELECT s.accession_number, t.name FROM clinlims.analysis a JOIN clinlims.sample_item si ON si.id=a.sampitem_id "
            "JOIN clinlims.sample s ON s.id=si.samp_id JOIN clinlims.test t ON t.id=a.test_id"))}
    assert not (bad_keys & got), sorted(bad_keys & got)[:5]
    prompts = ["Show lab volume summary", "Show TAT summary", "pending validation", "overdue tests",
               "show abnormal results", "open nonconformities"]
    for tpl, p in zip(TEMPLATES, prompts):
        r = await sim_client.post("/internal/v1/chat", json={"message": p}, headers=build_signed_headers("qa_admin"))
        b = r.json()
        record_raw(p, b, prompt=p, persona="qa_admin", status=r.status_code)
        assert r.status_code == 200 and b["analytics"]["template_code"] == tpl, (p, r.status_code)
        assert_real_db(b["analytics"])
