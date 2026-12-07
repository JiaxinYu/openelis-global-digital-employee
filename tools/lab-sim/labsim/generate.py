"""單一產生器：先產「事件真相」samples.jsonl，再由 writers 渲染成各協定。"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta
from pathlib import Path

from . import __version__
from .catalog import (ALL_CODES, CATEGORIES, CONTAMINATED_RATE, CSV_INSTRUMENT, CULTURES, ORGANISMS,
                      PROFILES, TESTS)
from .rng import stream
from .timing import TZ, downtime_windows, draw_arrival, draw_phases, is_night, lognormal_minutes, sec
from .values import classify, draw_value, fmt_value

ANCHOR = datetime(2026, 12, 1, 0, 0, 0, tzinfo=TZ)
SNAPSHOT_OFFSET = timedelta(hours=10, minutes=30)  # 快照時點 = anchor + days 天 + 10:30（原為午夜，非微生物科在製品僅 1–2 支）
ACC_PREFIX = "SIM26"


def iso(dt):
    return dt.isoformat(timespec="seconds") if dt else None


def _acc(seed, n, suffix=""):
    return f"{ACC_PREFIX}-{seed}-{n:06d}{suffix}"


def _micro_stages(r, test_code, outcome, received, cutoff):
    """P1 Gram → P2 24h → P3 ID/AST 預備 → F；偶有 C 更正。回傳 (stages, outlier5d)。"""
    blood = test_code == "BLOODCX"
    if blood and outcome == "positive":
        p1 = lognormal_minutes(r, 12 * 60, 0.35)
    else:
        p1 = lognormal_minutes(r, 3 * 60, 0.4)
    p2 = lognormal_minutes(r, 24 * 60, 0.25)
    p3 = lognormal_minutes(r, 44 * 60, 0.25)
    out5 = False
    if outcome == "negative" and blood:
        f = lognormal_minutes(r, 72 * 60, 0.05)
    else:
        f = lognormal_minutes(r, 56 * 60, 0.2)
    if r.random() < 0.03:
        f = 5 * 24 * 60 * r.uniform(0.97, 1.03)
        out5 = True
    offs = [p1, max(p2, p1 + 30), max(p3, p1 + 90), max(f, p3 + 90, p1 + 120)]
    for i in range(1, 4):
        offs[i] = max(offs[i], offs[i - 1] + 20)
    org = r.choice(ORGANISMS) if outcome == "positive" else None
    ast = None
    mrsa = False
    if org:
        ast = {a: r.choice("SSSIR") for a in ("AMP", "CIP", "GEN", "CTX")}
        mrsa = org == "S. aureus" and r.random() < 0.3
    if outcome == "positive" and blood:
        t1 = r.choice(["Gram-positive cocci in clusters", "Gram-negative bacilli", "Yeast cells"])
        t1 = f"Gram stain: {t1} (CRITICAL positive blood culture)"
    elif outcome == "positive":
        t1 = "Gram stain: organisms seen"
    else:
        t1 = "Gram stain: no organisms seen"
    if outcome == "positive":
        t2 = "Growth detected, ID pending"
        t3 = f"Organism: {org}; AST prelim: " + ", ".join(f"{k} {v}" for k, v in ast.items())
        tf = f"Organism: {org}; AST final: " + ", ".join(f"{k} {v}" for k, v in ast.items()) + ("; MRSA" if mrsa else "")
    elif outcome == "contaminated":
        t2 = "Mixed growth, possible contamination"
        t3 = "Mixed flora, recollect suggested"
        tf = "Mixed growth: probable contaminant"
    else:
        t2 = "No growth at 24h"
        t3 = "No growth at 44h"
        tf = "No growth at final read"
    texts = [t1, t2, t3, tf]
    names = ["P1", "P2", "P3", "F"]
    stages = []
    for i, (nm, off, tx) in enumerate(zip(names, offs, texts)):
        tt = received + sec(off)
        if tt > cutoff:
            break
        stages.append({"stage": nm, "status": "F" if nm == "F" else "P", "time": iso(tt), "text": tx})
    if stages and stages[-1]["stage"] == "F" and r.random() < 0.02:
        tc = datetime.fromisoformat(stages[-1]["time"]) + timedelta(minutes=r.uniform(30, 600))
        if tc <= cutoff:
            stages.append({"stage": "C", "status": "C", "time": iso(tc), "text": "Corrected report: " + tf})
    return stages, out5, org


def generate(seed: int, profile: str, out_dir, anchor: datetime = ANCHOR):
    from .errors import plan_and_render  # 延後匯入避免循環

    prof = PROFILES[profile]
    days = prof["days"]
    cutoff = anchor + timedelta(days=days) + SNAPSHOT_OFFSET   # 快照落在白天尖峰（預設 10:30），各科都有在製品
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    counter = [0]
    rows = []
    sample_cat_count = {}
    downs = {cat: downtime_windows(stream(seed, f"down:{cat}"), anchor, days) for cat in CATEGORIES}

    def new_acc(suffix=""):
        counter[0] += 1
        return _acc(seed, counter[0], suffix)

    pat_pool = {}
    for cat, per_day in prof["per_day"].items():
        n_samples = per_day * days
        sample_cat_count[cat] = 0
        r_arr = stream(seed, f"arrivals:{cat}")
        r_tim = stream(seed, f"timing:{cat}")
        r_val = stream(seed, f"values:{cat}")
        r_pat = stream(seed, f"patients:{cat}")
        r_oth = stream(seed, f"other:{cat}")
        r_mic = stream(seed, "micro")
        spec = CATEGORIES[cat]
        for _ in range(n_samples):
            sample_cat_count[cat] += 1
            collected = draw_arrival(r_arr, anchor, days, flat=(cat == "bg"), tail=SNAPSHOT_OFFSET).replace(microsecond=0)
            acc = new_acc()
            pid_n = r_pat.randrange(max(50, n_samples * 3 // 5))
            patient_id = f"SIMPID{cat[:2].upper()}{pid_n:05d}"
            sex = "M" if (pid_n % 2 == 0) else "F"
            pname = f"SIM^PATIENT{cat[:2].upper()}{pid_n:05d}"
            night_c = is_night(collected)
            stat = r_tim.random() < (spec["stat_night"] if night_c else spec["stat_day"])
            ward_batch = r_tim.random() < 0.3
            lost = r_oth.random() < 0.005
            recollect = (not lost) and r_oth.random() < 0.003
            operator = f"SIMOP{r_oth.randrange(1, 9):02d}"
            base = dict(seed=seed, accession=acc, patient_id=patient_id, patient_name=pname, sex=sex, category=cat,
                        instrument=spec["instrument"], channel=spec["proto"], section=spec["section"],
                        priority="S" if stat else "R", stat=stat, batch=bool(ward_batch and not stat),
                        operator=operator, collected=iso(collected), lost=lost, recollect=recollect,
                        remark="", error_ids=[], loaded=True, skip_reason=None, downtime=False,
                        outlier=False, state=None)
            if lost or recollect:
                tests = _pick_tests(cat, r_oth)
                for t in tests:
                    rows.append(dict(base, row_id=f"{acc}|{t[0]}", test=t[0], test_name=t[1], unit="", ref_low=None,
                                     ref_high=None, value=None, value_num=None, flag=None, abnormal=False,
                                     critical=False, received=None, analyzed=None, reported=None, status=None,
                                     shift="night" if night_c else "day", micro=None, loaded=False,
                                     skip_reason="lost" if lost else "recollect", state=base_state(lost, recollect),
                                     run_id=None))
                if recollect:  # 新 accession 重新採檢
                    racc = new_acc("R")
                    c2 = collected + timedelta(minutes=r_oth.uniform(40, 240))
                    _emit_sample(rows, r_tim, r_val, r_mic, dict(base, accession=racc, collected=iso(c2),
                                 recollect=False, recollect_of=acc), cat, spec, c2, stat, ward_batch, downs[cat],
                                 _pick_tests(cat, r_oth), cutoff, seed)
                continue
            _emit_sample(rows, r_tim, r_val, r_mic, base, cat, spec, collected, stat, ward_batch, downs[cat],
                         _pick_tests(cat, r_oth), cutoff, seed)

    from .stages import derive_started
    for r in rows:   # 分段 TAT：started（分析開始）＝由 received/analyzed 決定性推導（儀器檔無此欄）
        r["started"] = (iso(derive_started(r["row_id"], datetime.fromisoformat(r["received"]), datetime.fromisoformat(r["analyzed"])))
                        if r.get("received") and r.get("analyzed") else None)
    rows.sort(key=lambda x: (x["collected"], x["accession"], x["test"]))
    return plan_and_render(seed, profile, out_dir, rows, anchor, cutoff, days)


def base_state(lost, recollect):
    return "lost" if lost else "recollect"


def _pick_tests(cat, r):
    if cat == "micro":
        w = [c[2] for c in CULTURES]
        c = r.choices(CULTURES, weights=w)[0]
        return [(c[0], c[1])]
    allt = TESTS[cat]
    if cat == "chem":
        k = r.choice([3, 4, 6, 8, 10])
        chosen = r.sample(allt, k)
        order = {t["code"]: i for i, t in enumerate(allt)}
        chosen.sort(key=lambda t: order[t["code"]])
        return [(t["code"], t["name"]) for t in chosen]
    return [(t["code"], t["name"]) for t in allt]


def _emit_sample(rows, r_tim, r_val, r_mic, base, cat, spec, collected, stat, ward_batch, windows, tests, cutoff, seed):
    received, analyzed, reported, outlier = draw_phases(r_tim, spec, collected, stat, ward_batch, windows)
    received = received.replace(microsecond=0)
    in_down = False
    # 停機窗標記：analyzed 落在 windows 結束後的 Exp 區間內（以重新抽樣前是否落窗判斷不可得，改以間距標記）
    for (a, b) in windows:
        if b <= analyzed <= b + timedelta(minutes=60) and (analyzed - received) > timedelta(minutes=0):
            if received < b and analyzed >= b:
                in_down = True
    shift = "night" if is_night(received) else "day"
    if received > cutoff:
        for t in tests:
            rows.append(dict(base, row_id=f"{base['accession']}|{t[0]}", test=t[0], test_name=t[1], unit="",
                             ref_low=None, ref_high=None, value=None, value_num=None, flag=None, abnormal=False,
                             critical=False, received=None, analyzed=None, reported=None, status=None, shift=shift,
                             micro=None, loaded=False, skip_reason="in_transit", state="in_transit", run_id=None,
                             outlier=bool(outlier), downtime=in_down))
        return
    sample_analyzed = []
    run_id = f"{spec['instrument']}-{collected:%Y%m%d}-{collected.hour // 6}"
    per = []
    a_offs = r_tim.sample(range(0, 12 if cat == "bg" else 150), len(tests))  # 同一檢體各項目的分析時間錯開（不重複）
    r_offs = r_tim.sample(range(0, 180), len(tests))
    for ti, (code, name) in enumerate(tests):
        if cat == "micro":
            continue
        a_t = (analyzed + timedelta(seconds=a_offs[ti])).replace(microsecond=0)
        sample_analyzed.append(a_t)
        per.append((code, name, a_t))
    if cat != "micro":
        rep_base = max(sample_analyzed) + timedelta(seconds=max(1.0, (reported - analyzed).total_seconds()))
        rep_base = rep_base.replace(microsecond=0)
    for ti, item in enumerate(per if cat != "micro" else [(t[0], t[1], None) for t in tests]):
        code, name, a_t = item
        row = dict(base, row_id=f"{base['accession']}|{code}", test=code, test_name=name, run_id=run_id,
                   received=iso(received), shift=shift, outlier=bool(outlier), downtime=in_down)
        if cat == "micro":
            pos = {c[0]: c[3] for c in CULTURES}[code]
            u = r_mic.random()
            outcome = "positive" if u < pos else ("contaminated" if u < pos + CONTAMINATED_RATE else "negative")
            stages, out5, org = _micro_stages(r_mic, code, outcome, received, cutoff)
            crit = (code == "BLOODCX" and outcome == "positive")
            if not stages:
                state = "pending_analysis"
            elif stages[-1]["status"] in ("F", "C") or any(s["status"] == "F" for s in stages):
                state = "reported"
            else:
                state = "validating"
            fin = next((s for s in stages if s["status"] == "F"), None)
            first = stages[0] if stages else None
            latest = stages[-1] if stages else None
            row.update(unit="", ref_low=None, ref_high=None, value=latest["text"] if latest else None,
                       value_num=None, flag="A" if crit else "N", abnormal=crit, critical=crit,
                       analyzed=first["time"] if first else None, reported=fin["time"] if fin else None,
                       status="F" if fin else ("P" if stages else "I"), state=state,
                       micro={"outcome": outcome, "organism": org, "stages": stages, "outlier5d": out5})
            rows.append(row)
            continue
        cat_, t = ALL_CODES[code]
        v, flag, abn, crit = draw_value(r_val, t, base["sex"])
        from .values import ref_for
        lo, hi = ref_for(t, base["sex"])
        rep = rep_base + timedelta(seconds=r_offs[ti])
        row.update(unit=t["unit"], ref_low=lo, ref_high=hi, micro=None)
        if a_t > cutoff:
            row.update(value=None, value_num=None, flag=None, abnormal=False, critical=False, analyzed=None,
                       reported=None, status="I", state="pending_analysis")
        else:
            reported_ok = rep <= cutoff
            row.update(value=fmt_value(v, t["dec"]), value_num=v, flag=flag, abnormal=abn, critical=crit,
                       analyzed=iso(a_t), reported=iso(rep) if reported_ok else None,
                       status="F" if reported_ok else "P", state="reported" if reported_ok else "validating")
        rows.append(row)
