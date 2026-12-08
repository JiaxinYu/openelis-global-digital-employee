"""把解析後的合成資料寫入沙盒 clinlims 形狀表（superuser DSN）。所有寫入列 accession 皆 SIM26- 前綴。

欄位對應（本沙盒 schema＝tests/digital-employee/fixtures/seed_clinlims.sql）：
  sample.entered_date / received_date ← received；sample.collection_date（真實 OE 同名同型別；QA seed 沙盒補欄）← collected（真實 schema 另寫 sample_item.collection_date timestamptz）；
  analysis.started_date ← stages.derive_started(received, analyzed)（儀器檔無開始欄位，決定性推導；僅 analyzed 存在時）；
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


def _is_real_schema(conn) -> bool:
    """真實 OE schema：clinlims.sample 具有 is_confirmation 欄（QA seed 沒有）。"""
    return bool(conn.execute(text("SELECT 1 FROM information_schema.columns WHERE table_schema='clinlims' AND "
                                  "table_name='sample' AND column_name='is_confirmation'")).scalar())


def _utc_naive(dt):
    """真實 OE 的日期欄是 timestamp WITHOUT time zone（容器 DB 時區 Etc/UTC）→ 寫入 UTC naive。"""
    from datetime import timezone
    return dt.astimezone(timezone.utc).replace(tzinfo=None) if dt else None


def clean(conn):
    # 真實 OE schema：oe_ui_link.sql 之類的後處理會把合成檢體掛到 sample_human（FK samphuman_sample_fk）→ 先解除，才能重載
    if conn.execute(text("SELECT to_regclass('clinlims.sample_human')")).scalar() is not None:
        conn.execute(text("""DELETE FROM clinlims.sample_human WHERE samp_id IN
            (SELECT id FROM clinlims.sample WHERE accession_number LIKE :p)"""), {"p": ACC_PREFIX + "%"})
    conn.execute(text("""DELETE FROM clinlims.result WHERE analysis_id IN (SELECT a.id FROM clinlims.analysis a
        JOIN clinlims.sample_item si ON si.id=a.sampitem_id JOIN clinlims.sample s ON s.id=si.samp_id
        WHERE s.accession_number LIKE :p)"""), {"p": ACC_PREFIX + "%"})
    conn.execute(text("""DELETE FROM clinlims.analysis WHERE sampitem_id IN (SELECT si.id FROM clinlims.sample_item si
        JOIN clinlims.sample s ON s.id=si.samp_id WHERE s.accession_number LIKE :p)"""), {"p": ACC_PREFIX + "%"})
    conn.execute(text("""DELETE FROM clinlims.sample_item WHERE samp_id IN (SELECT id FROM clinlims.sample
        WHERE accession_number LIKE :p)"""), {"p": ACC_PREFIX + "%"})
    conn.execute(text("DELETE FROM clinlims.sample WHERE accession_number LIKE :p"), {"p": ACC_PREFIX + "%"})
    conn.execute(text("DELETE FROM sim_lab.result_meta WHERE accession LIKE :p"), {"p": ACC_PREFIX + "%"})



def _localization_style(c):
    """localization 表的兩種 schema：
    - "columns"：舊 schema，localization 本身有 english/french 欄（沙盒 QA seed、舊版 OE）
    - "values"：OE 3.4 schema，english/french 欄已移除，譯文改存 clinlims.localization_value(localization_id, locale, value)
    """
    has_cols = c.execute(text("SELECT 1 FROM information_schema.columns WHERE table_schema='clinlims' AND "
                              "table_name='localization' AND column_name='english'")).scalar()
    return "columns" if has_cols else "values"


def _insert_localization(c, loc_id, name, style):
    """新增一筆 localization（en/fr 名稱皆為 name），依 schema 寫入對應位置。"""
    p = {"i": loc_id, "n": name}
    if style == "columns":
        c.execute(text("INSERT INTO clinlims.localization(id,description,english,french) VALUES(:i,:n,:n,:n)"), p)
        return
    c.execute(text("INSERT INTO clinlims.localization(id,description,lastupdated) VALUES(:i,:n,now())"), p)
    # OE（Hibernate）用 localization_value_seq 取 id；直接用 nextval 才不會和之後 OE 自己新增的譯文撞號。
    # 沒有該 sequence 的資料庫才退回 MAX(id)+1。
    if c.execute(text("SELECT to_regclass('clinlims.localization_value_seq')")).scalar() is not None:
        id_expr = "nextval('clinlims.localization_value_seq')"
    else:
        id_expr = "(SELECT COALESCE(MAX(id),0) + 1 FROM clinlims.localization_value)"
    for loc in ("en", "fr"):
        c.execute(text("INSERT INTO clinlims.localization_value(id,localization_id,locale,value,last_updated,origin) "
                       f"VALUES({id_expr},:i,:l,:n,now(),'SITE')"), dict(p, l=loc))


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
        real = _is_real_schema(c)
        loc_style = _localization_style(c) if real else None
        summary["schema_mode"] = "real_oe" if real else "qa_seed"
        conv = _utc_naive if real else (lambda d: d)
        if clean_only:
            return dict(summary, cleaned=True)
        nid = lambda tbl: (c.execute(text(f"SELECT COALESCE(MAX(id),0) FROM clinlims.{tbl}")).scalar() or 0) + 1
        sec_id = {}
        for r in c.execute(text("SELECT id,name FROM clinlims.test_section")):
            sec_id[r[1]] = r[0]
        next_sec = nid("test_section")
        next_loc = nid("localization") if real else None
        type_ids = {}
        test_id = {}
        for r in c.execute(text("SELECT id,name,description FROM clinlims.test")):
            test_id[(r[1], r[2])] = r[0]  # 以 (代碼, 描述) 辨識，避免誤用 QA seed 的同名項目（如 K＝Serum Potassium）
        next_test = nid("test")
        for row in parsed.accepted:
            s = _section_of(row["test"])
            if s not in sec_id:
                if real:
                    _insert_localization(c, next_loc, s, loc_style)
                    c.execute(text("INSERT INTO clinlims.test_section(id,name,description,is_active,name_localization_id) "
                                   "VALUES(:i,:n,:n,'Y',:l)"), {"i": next_sec, "n": s, "l": next_loc})
                    next_loc += 1
                else:
                    c.execute(text("INSERT INTO clinlims.test_section(id,name,description,is_active) VALUES(:i,:n,:n,'Y')"),
                              {"i": next_sec, "n": s})
                sec_id[s] = next_sec
                next_sec += 1
            code = row["test"]
            if (code, _name_of(code)) not in test_id:
                if real:
                    _insert_localization(c, next_loc, _name_of(code), loc_style)
                    c.execute(text("INSERT INTO clinlims.test(id,name,description,test_section_id,is_active,guid,name_localization_id) "
                                   "VALUES(:i,:c,:d,:s,'Y',:g,:l)"),
                              {"i": next_test, "c": code, "d": _name_of(code), "s": sec_id[s], "g": f"sim26-{code}", "l": next_loc})
                    next_loc += 1
                else:
                    c.execute(text("INSERT INTO clinlims.test(id,name,description,test_section_id,is_active) VALUES(:i,:c,:d,:s,'Y')"),
                              {"i": next_test, "c": code, "d": _name_of(code), "s": sec_id[s]})
                test_id[(code, _name_of(code))] = next_test
                next_test += 1
        tos = 1
        if real:
            row = c.execute(text("SELECT id FROM clinlims.type_of_sample ORDER BY id LIMIT 1")).first()
            if row is None:
                tos = nid("type_of_sample")
                _insert_localization(c, next_loc, "SIM whole blood", loc_style)
                c.execute(text("INSERT INTO clinlims.type_of_sample(id,description,domain,name_localization_id,is_active) VALUES(:i,'SIM Whole Blood','H',:l,'Y')"), {"i": tos, "l": next_loc})
                next_loc += 1
            else:
                tos = row[0]
        samp_id, item_id, ana_id, res_id = nid("sample"), nid("sample_item"), nid("analysis"), nid("result")
        sample_ids = {}
        samples, items, anas, ress, metas = [], [], [], [], []
        for row in parsed.accepted:
            acc = row["accession"]
            assert acc.startswith(ACC_PREFIX)
            received = conv(_shift(row["received"], delta))
            if acc not in sample_ids:
                sample_ids[acc] = (samp_id, item_id)
                col = conv(_shift(row["collected"], delta))
                samples.append(dict(i=samp_id, a=acc, r=received, col=col))
                items.append(dict(i=item_id, s=samp_id, t=tos if real else (3 if row["test"] == "BLOODCX" else 1),
                                  col=(col.replace(tzinfo=__import__("datetime").timezone.utc) if (real and col) else col)))
                samp_id += 1
                item_id += 1
            sid, iid = sample_ids[acc]
            an = conv(_shift(row["analyzed"], delta))
            rp = conv(_shift(row["reported"], delta))
            from ..stages import derive_started
            started = (conv(derive_started(f"{acc}|{row['test']}", datetime.fromisoformat(row["received"]),
                                           datetime.fromisoformat(row["analyzed"])) + delta) if row["analyzed"] else None)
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
        if not real:   # QA seed schema 沒有 sample.collection_date：沙盒補欄（型別與真實 OE 相同：timestamp without time zone）
            had = c.execute(text("SELECT 1 FROM information_schema.columns WHERE table_schema='clinlims' AND table_name='sample' "
                                 "AND column_name='collection_date'")).scalar()
            if not had:
                c.execute(text("ALTER TABLE clinlims.sample ADD COLUMN collection_date timestamp without time zone"))
                summary["sandbox_added_columns"] = ["clinlims.sample.collection_date timestamp without time zone"]
        if not real and c.execute(text("SELECT current_database()")).scalar() == "clinlims_sim":
            # 沙盒（clinlims_sim）：analysis.started_date 與真實 OE 同型別（timestamp without time zone）。以 DB 時區換算成牆上時間，
            # 與其他 timestamptz 欄位比較時（依 session 時區轉換）語意不變。其他 DB（例如 QA 用的 clinlims）不動。
            dt = c.execute(text("SELECT data_type FROM information_schema.columns WHERE table_schema='clinlims' AND "
                                "table_name='analysis' AND column_name='started_date'")).scalar()
            if dt == "timestamp with time zone":
                c.execute(text("ALTER TABLE clinlims.analysis ALTER COLUMN started_date TYPE timestamp without time zone "
                               "USING (started_date AT TIME ZONE current_setting('TimeZone'))"))
                summary.setdefault("sandbox_altered_columns", []).append("clinlims.analysis.started_date -> timestamp without time zone")
        c.execute(text("INSERT INTO clinlims.sample(id,accession_number,entered_date,received_date,collection_date,lastupdated"
                       + (",is_confirmation" if real else "") + ") VALUES(:i,:a,:r,:r,:col,:r" + (",false" if real else "") + ")"), samples)
        c.execute(text("INSERT INTO clinlims.sample_item(id,samp_id,typeosamp_id" + (",sort_order,status_id,collection_date" if real else "")
                       + ") VALUES(:i,:s,:t" + (",1,1,:col" if real else "") + ")"), items)
        c.execute(text("INSERT INTO clinlims.analysis(id,sampitem_id,test_id,test_sect_id,started_date,completed_date,"
                       "released_date,lastupdated" + (",analysis_type" if real else "") + ") VALUES(:i,:si,:t,:s,:st,:c,:r,:lu"
                       + (",'MANUAL'" if real else "") + ")"), anas)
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
