"""把解析後的合成資料寫入沙盒 clinlims 形狀表（superuser DSN）。所有寫入列 accession 皆 SIM26- 前綴。

欄位對應（本沙盒 schema＝tests/digital-employee/fixtures/seed_clinlims.sql）：
  sample.entered_date / received_date ← received；analysis.started_date ← received 與 analyzed 的中點（僅 analyzed 存在時）；
  analysis.completed_date ← analyzed（微生物＝最早 prelim 時間）；analysis.released_date ← reported（微生物＝F 時間）；
  result.value/min_normal/max_normal ← 值與參考範圍；result.lastupdated ← analyzed。
  單位／旗標／儀器／備註等放旁路表 sim_lab.result_meta（agent 的 oe_agent_ro 無權限讀取）。
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

import sqlalchemy
from sqlalchemy import text

from ..catalog import ALL_CODES, CATEGORIES, CULTURES
from .common import tzinfo
from .normalize import ingest_directory
from .safety import ACC_PREFIX, check_gate

CULT = {c[0]: c[1] for c in CULTURES}


def _section_of(test):
    if test in CULT:
        return "Microbiology"
    return CATEGORIES[ALL_CODES[test][0]]["section"]


def _name_of(test):
    return CULT.get(test) or ALL_CODES[test][1]["name"]


DDL = """
CREATE SCHEMA IF NOT EXISTS sim_lab;
CREATE TABLE IF NOT EXISTS sim_lab.result_meta (
  accession VARCHAR(64), test VARCHAR(32), unit VARCHAR(32), flag VARCHAR(8), instrument VARCHAR(32),
  run_id VARCHAR(64), remark TEXT, priority VARCHAR(4), source_file VARCHAR(128), rebase_seconds DOUBLE PRECISION,
  state VARCHAR(32), PRIMARY KEY (accession, test));
CREATE TABLE IF NOT EXISTS sim_lab.load_log (id SERIAL PRIMARY KEY, loaded_at TIMESTAMPTZ DEFAULT NOW(), info TEXT);
"""


def _shift(s, delta):
    return (datetime.fromisoformat(s) + delta) if s else None


def clean(conn):
    conn.execute(text("""DELETE FROM clinlims.result WHERE analysis_id IN (SELECT a.id FROM clinlims.analysis a
        JOIN clinlims.sample_item si ON si.id=a.sampitem_id JOIN clinlims.sample s ON s.id=si.samp_id
        WHERE s.accession_number LIKE :p)"""), {"p": ACC_PREFIX + "%"})
    conn.execute(text("""DELETE FROM clinlims.analysis WHERE sampitem_id IN (SELECT si.id FROM clinlims.sample_item si
        JOIN clinlims.sample s ON s.id=si.samp_id WHERE s.accession_number LIKE :p)"""), {"p": ACC_PREFIX + "%"})
    conn.execute(text("""DELETE FROM clinlims.sample_item WHERE samp_id IN (SELECT id FROM clinlims.sample
        WHERE accession_number LIKE :p)"""), {"p": ACC_PREFIX + "%"})
    conn.execute(text("DELETE FROM clinlims.sample WHERE accession_number LIKE :p"), {"p": ACC_PREFIX + "%"})
    conn.execute(text("DELETE FROM sim_lab.result_meta WHERE accession LIKE :p"), {"p": ACC_PREFIX + "%"})


def load_dataset(dsn, data_dir, rebase_now=False, now=None, tz="+08:00", clean_only=False):
    check_gate(dsn)  # 先過閘，再建立連線
    data_dir = Path(data_dir)
    manifest = json.loads((data_dir / "manifest.json").read_text(encoding="utf-8"))
    cutoff = datetime.fromisoformat(manifest["snapshot_cutoff"])
    delta = timedelta(0)
    if rebase_now:
        now = now or datetime.now(tzinfo(tz))
        delta = now - cutoff
    parsed = None if clean_only else ingest_directory(data_dir, tz=tz)
    eng = sqlalchemy.create_engine(dsn)
    summary = dict(rebase_delta_seconds=delta.total_seconds(), snapshot_cutoff=manifest["snapshot_cutoff"])
    with eng.begin() as c:
        c.execute(text(DDL))
        clean(c)
        if clean_only:
            return dict(summary, cleaned=True)
        nid = lambda tbl: (c.execute(text(f"SELECT COALESCE(MAX(id),0) FROM clinlims.{tbl}")).scalar() or 0) + 1
        sec_id = {}
        for r in c.execute(text("SELECT id,name FROM clinlims.test_section")):
            sec_id[r[1]] = r[0]
        next_sec = nid("test_section")
        test_id = {}
        for r in c.execute(text("SELECT id,name,description FROM clinlims.test")):
            test_id[(r[1], r[2])] = r[0]  # 以 (代碼, 描述) 辨識，避免誤用 QA seed 的同名項目（如 K＝Serum Potassium）
        next_test = nid("test")
        for row in parsed.accepted:
            s = _section_of(row["test"])
            if s not in sec_id:
                c.execute(text("INSERT INTO clinlims.test_section(id,name,description,is_active) VALUES(:i,:n,:n,'Y')"),
                          {"i": next_sec, "n": s})
                sec_id[s] = next_sec
                next_sec += 1
            code = row["test"]
            if (code, _name_of(code)) not in test_id:
                c.execute(text("INSERT INTO clinlims.test(id,name,description,test_section_id,is_active) VALUES(:i,:c,:d,:s,'Y')"),
                          {"i": next_test, "c": code, "d": _name_of(code), "s": sec_id[s]})
                test_id[(code, _name_of(code))] = next_test
                next_test += 1
        samp_id, item_id, ana_id, res_id = nid("sample"), nid("sample_item"), nid("analysis"), nid("result")
        sample_ids = {}
        samples, items, anas, ress, metas = [], [], [], [], []
        for row in parsed.accepted:
            acc = row["accession"]
            assert acc.startswith(ACC_PREFIX)
            received = _shift(row["received"], delta)
            if acc not in sample_ids:
                sample_ids[acc] = (samp_id, item_id)
                samples.append(dict(i=samp_id, a=acc, r=received))
                items.append(dict(i=item_id, s=samp_id, t=3 if row["test"] == "BLOODCX" else 1))
                samp_id += 1
                item_id += 1
            sid, iid = sample_ids[acc]
            an = _shift(row["analyzed"], delta)
            rp = _shift(row["reported"], delta)
            started = (received + (an - received) / 2) if an else None
            anas.append(dict(i=ana_id, si=iid, t=test_id[(row["test"], _name_of(row["test"]))], s=sec_id[_section_of(row["test"])], st=started,
                             c=an, r=rp, lu=rp or an or received))
            if row["value"] is not None:
                micro = row["test"] in CULT
                ress.append(dict(i=res_id, a=ana_id, t="T" if micro else "N", v=row["value"], lo=row["ref_low"],
                                 hi=row["ref_high"], lu=an or received))
                res_id += 1
            metas.append(dict(a=acc, t=row["test"], u=row["unit"], f=row["flag"], ins=row["instrument"],
                              run=row["run_id"], rem=row["remark"], pr=row["priority"], src=row["source"],
                              rs=delta.total_seconds(), st=row["state"]))
            ana_id += 1
        c.execute(text("INSERT INTO clinlims.sample(id,accession_number,entered_date,received_date,lastupdated) "
                       "VALUES(:i,:a,:r,:r,:r)"), samples)
        c.execute(text("INSERT INTO clinlims.sample_item(id,samp_id,typeosamp_id) VALUES(:i,:s,:t)"), items)
        c.execute(text("INSERT INTO clinlims.analysis(id,sampitem_id,test_id,test_sect_id,started_date,completed_date,"
                       "released_date,lastupdated) VALUES(:i,:si,:t,:s,:st,:c,:r,:lu)"), anas)
        if ress:
            c.execute(text("INSERT INTO clinlims.result(id,analysis_id,result_type,value,min_normal,max_normal,lastupdated) "
                           "VALUES(:i,:a,:t,:v,:lo,:hi,:lu)"), ress)
        c.execute(text("INSERT INTO sim_lab.result_meta(accession,test,unit,flag,instrument,run_id,remark,priority,"
                       "source_file,rebase_seconds,state) VALUES(:a,:t,:u,:f,:ins,:run,:rem,:pr,:src,:rs,:st)"), metas)
        c.execute(text("INSERT INTO sim_lab.load_log(info) VALUES(:i)"),
                  {"i": json.dumps(dict(seed=manifest["seed"], rows=len(anas)))})
        summary.update(samples=len(samples), analyses=len(anas), results=len(ress), quarantined_or_rejected=len(parsed.issues),
                       duplicates_ignored=parsed.duplicates)
    eng.dispose()
    return summary
