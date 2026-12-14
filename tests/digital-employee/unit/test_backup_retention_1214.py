"""retention v2 1214: DB backup retention is an administrator setting (agent_meta.retention_override + DB_BACKUP_RETENTION_DAYS), the service only
stores it; the host script rotates.  SQLite, synthetic data only."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.orm import sessionmaker

from app.core.config import Settings
from app.db.models import AuditLog, Base, RetentionOverride
from app.maintenance import backup_retention as br

SERVICE = Path(__file__).resolve().parents[3] / "services" / "digital-employee"
SECRET = "unit-test-bridge-secret"
NOW = datetime(2026, 12, 14, 12, 0, 0, tzinfo=timezone.utc)


@pytest.fixture()
def eng(tmp_path):
    e = create_engine(f"sqlite:///{tmp_path}/br_v1.db", execution_options={"schema_translate_map": {"agent_meta": None}})
    Base.metadata.create_all(e)
    yield e
    e.dispose()


@pytest.fixture()
def db(eng):
    s = sessionmaker(bind=eng, autoflush=False, expire_on_commit=False)()
    yield s
    s.close()


def S(days=7, **over):
    base = dict(db_backup_retention_days=days, local_kb_content_retention_days=7, snomed_content_retention_days=30,
                local_kb_purge_enabled=True, local_kb_purge_interval_minutes=60)
    base.update(over)                                                   # overrides replace the defaults (no duplicate keyword)
    return SimpleNamespace(**base)


def put_row(db, value, by="syn_admin"):
    db.add(RetentionOverride(key=br.KEY, value=value, updated_by=by, updated_at=NOW))
    db.commit()


# ====================================================================================================================== settings
@pytest.mark.parametrize("bad", [0, -1, "0", "366", 366, "abc", "", "7.5", 7.5, True])
def test_setting_validation(bad):
    with pytest.raises(ValidationError):
        Settings(BRIDGE_SHARED_SECRET=SECRET, DB_BACKUP_RETENTION_DAYS=bad)


def test_setting_default_and_env(monkeypatch):
    f = Settings.model_fields["db_backup_retention_days"]
    assert f.default == 7 and f.alias == "DB_BACKUP_RETENTION_DAYS"
    monkeypatch.setenv("DB_BACKUP_RETENTION_DAYS", " 14 ")
    assert Settings(BRIDGE_SHARED_SECRET=SECRET).db_backup_retention_days == 14
    assert Settings(BRIDGE_SHARED_SECRET=SECRET, DB_BACKUP_RETENTION_DAYS="365").db_backup_retention_days == 365


@pytest.mark.parametrize("v,ok", [(1, 1), (365, 365), ("30", 30), (" 9 ", 9), ("007", 7), (0, None), (366, None), (True, None), (False, None), (7.0, None),
                                  ("7.0", None), ("-3", None), ("", None), ("١٢", None), (None, None), ([7], None)])
def test_parse_days_is_strict(v, ok):
    if ok is None:
        with pytest.raises((ValueError, TypeError)):
            br.parse_days(v)
    else:
        assert br.parse_days(v) == ok


# ====================================================================================================================== effective value
def test_effective_env_then_override_then_invalid_override_falls_back(db):
    e = br.effective(db, S(9))
    assert (e["days"], e["source"], e["env_days"], e["override_valid"], e["store_available"]) == (9, "env", 9, None, True)
    put_row(db, 21)
    e = br.effective(db, S(9))
    assert (e["days"], e["source"], e["override_valid"], e["last_changed_by"]) == (21, "override", True, "syn_admin")
    assert e["last_changed_at"].startswith("2026-12-14T12:00:00")
    for bad in (0, 366, -5):
        db.execute(text("UPDATE retention_override SET value = :v"), {"v": bad})   # a row written around the API (PostgreSQL has a CHECK constraint)
        db.commit()
        db.expire_all()
        e = br.effective(db, S(9))
        assert (e["days"], e["source"], e["override_valid"]) == (9, "env", False), bad
    with pytest.raises(ValueError):
        br.effective(db, S(), key="local_kb_content_retention_days")                # not writable / not an override key


def test_effective_without_the_table(db, eng):
    with eng.begin() as c:
        c.execute(text("DROP TABLE retention_override"))
    e = br.effective(db, S(12))
    assert (e["days"], e["source"], e["store_available"]) == (12, "env", False)
    with pytest.raises(br.RetentionStoreError):
        br.effective(db, S(12), strict=True)
    with pytest.raises(br.RetentionStoreError):
        br.set_override(db, S(12), 30, actor_user_id="1", actor_login="syn_admin")
    assert br.retention_view(db, S(12))["db_backup"]["store_available"] is False


def test_invalid_env_value_on_a_settings_object_falls_back_to_7(db):
    assert br.effective(db, S(0))["days"] == 7 and br.effective(db, SimpleNamespace())["days"] == 7


# ====================================================================================================================== change + audit
def test_set_override_upserts_and_appends_one_audit_row_each_time(db, eng):
    stmts = []
    event.listen(eng, "before_cursor_execute", lambda conn, cur, stmt, params, ctx, many: stmts.append(stmt))
    r1 = br.set_override(db, S(7), 30, actor_user_id="1", actor_login="syn_admin", actor_roles=["Global Administrator"], client_ip="127.0.0.1", now=NOW)
    assert r1 == {"key": br.KEY, "old": 7, "new": 30, "changed": True}
    r2 = br.set_override(db, S(7), 3, actor_user_id="2", actor_login="syn_admin2", now=NOW)
    assert r2 == {"key": br.KEY, "old": 30, "new": 3, "changed": True}
    rows = db.execute(select(RetentionOverride)).scalars().all()
    assert len(rows) == 1 and (rows[0].value, rows[0].updated_by) == (3, "syn_admin2")
    audits = {a.user_id: a for a in db.execute(select(AuditLog).where(AuditLog.action_type == br.ACTION_TYPE)).scalars().all()}
    assert set(audits) == {"1", "2"}
    assert audits["1"].input_summary == {"key": br.KEY, "old": 7, "new": 30} and audits["2"].input_summary == {"key": br.KEY, "old": 30, "new": 3}
    a = audits["1"]
    assert a.login_name == "syn_admin" and a.tool_name == br.TOOL_NAME and a.outcome == "SUCCESS" and a.user_roles == ["Global Administrator"]
    assert not any(re.match(r"\s*(UPDATE|DELETE)\b[^;]*\baudit_logs\b", s, re.I | re.S) for s in stmts)
    assert not any(re.match(r"\s*DELETE\b", s, re.I) for s in stmts)


@pytest.mark.parametrize("bad", [0, 366, True, 7.5, "abc", None])
def test_set_override_rejects_bad_values_and_writes_nothing(db, bad):
    with pytest.raises((ValueError, TypeError)):
        br.set_override(db, S(), bad, actor_user_id="1", actor_login="syn_admin")
    assert not db.execute(select(RetentionOverride)).scalars().all() and not db.execute(select(AuditLog)).scalars().all()


def test_concurrent_insert_is_retried_as_an_update(db, eng):
    other = sessionmaker(bind=eng)()
    other.add(RetentionOverride(key=br.KEY, value=10, updated_by="other_admin", updated_at=NOW))
    other.commit()
    other.close()
    real_get, calls = db.get, []

    def stale_get(model, key, *a, **kw):                     # this session has not seen the other administrator's row yet
        calls.append(1)
        return None if len(calls) <= 2 else real_get(model, key, *a, **kw)
    db.get = stale_get
    res = br.set_override(db, S(7), 14, actor_user_id="1", actor_login="syn_admin", now=NOW)
    assert res["new"] == 14 and len(calls) == 3
    db.get = real_get
    db.expire_all()
    assert db.get(RetentionOverride, br.KEY).value == 14
    assert len(db.execute(select(AuditLog).where(AuditLog.action_type == br.ACTION_TYPE)).scalars().all()) == 1


def test_retention_view_shape(db):
    put_row(db, 40)
    v = br.retention_view(db, S(7, local_kb_purge_enabled=False))
    assert v["guideline_text"] == {"days": 7, "source": "env", "env": "LOCAL_KB_CONTENT_RETENTION_DAYS", "min": 1, "max": 3650, "writable": False}
    assert v["snomed_text"]["days"] == 30 and v["snomed_text"]["writable"] is False
    d = v["db_backup"]
    assert (d["days"], d["source"], d["env_days"], d["min"], d["max"], d["writable"], d["last_changed_by"]) == (40, "override", 7, 1, 365, True, "syn_admin")
    assert v["purge_enabled"] is False and any("host" in n for n in v["notes"]) and any("oe_audit" in n for n in v["notes"])


def test_source_never_touches_audit_rows_or_deletes():
    src = (SERVICE / "app" / "maintenance" / "backup_retention.py").read_text(encoding="utf-8")
    assert "AuditLog" not in src and "GuardEvent" not in src and not re.search(r"\bdelete\s*\(", src, re.I)


# ====================================================================================================================== CLI
@pytest.fixture()
def cli_db(tmp_path, monkeypatch):
    p = tmp_path / "br_cli_v1.db"
    url = f"sqlite:///{p}"
    e = create_engine(url, execution_options={"schema_translate_map": {"agent_meta": None}})
    Base.metadata.create_all(e)
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.delenv("DB_BACKUP_RETENTION_DAYS", raising=False)
    yield SimpleNamespace(url=url, engine=e, path=p)
    e.dispose()


def _cli(argv, capsys):
    rc = br.main(argv)
    out = capsys.readouterr()
    return rc, out.out, out.err


def test_cli_get_and_set(cli_db, capsys, monkeypatch):
    rc, out, err = _cli(["--get"], capsys)
    assert rc == 0 and out == "7\n" and err == ""
    monkeypatch.setenv("DB_BACKUP_RETENTION_DAYS", "14")
    rc, out, _ = _cli(["--get"], capsys)
    assert rc == 0 and out == "14\n"
    rc, out, _ = _cli(["--set", "30", "--by", "syn_operator"], capsys)
    assert rc == 0 and "14 -> 30" in out and "nothing was deleted" in out
    rc, out, _ = _cli(["--get", "--json"], capsys)
    assert rc == 0 and json.loads(out) == {"key": br.KEY, "days": 30, "source": "override"}
    rc, out, _ = _cli(["--set", "5", "--by", "syn_operator", "--json"], capsys)
    assert rc == 0 and json.loads(out) == {"key": br.KEY, "old": 30, "new": 5, "changed": True}
    with sessionmaker(bind=cli_db.engine)() as s:
        a = s.execute(select(AuditLog).where(AuditLog.action_type == br.ACTION_TYPE)).scalars().all()
        assert len(a) == 2 and a[0].login_name == "syn_operator" and a[0].user_id == "operator:syn_operator"


@pytest.mark.parametrize("argv", [[], ["--get", "--set", "5", "--by", "x"], ["--set", "0", "--by", "x"], ["--set", "366", "--by", "x"],
                                  ["--set", "7.5", "--by", "x"], ["--set", "abc", "--by", "x"], ["--set", "-3", "--by", "x"], ["--set", "5"],
                                  ["--set", "5", "--by", "bad name;rm"], ["--set", "5", "--by", ""], ["--get", "--by", "x"], ["--bogus"]])
def test_cli_bad_arguments_exit_2(cli_db, capsys, argv):
    rc, out, err = _cli(argv, capsys)
    assert rc == 2 and out == ""
    with sessionmaker(bind=cli_db.engine)() as s:
        assert not s.execute(select(RetentionOverride)).scalars().all()


def test_cli_errors_exit_1(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/missing_dir/none_v1.db")
    monkeypatch.delenv("DB_BACKUP_RETENTION_DAYS", raising=False)
    rc, out, err = _cli(["--get"], capsys)
    assert rc == 1 and out == "" and "backup-retention: error (OperationalError)" in err
    monkeypatch.setenv("DB_BACKUP_RETENTION_DAYS", "0")
    rc, out, err = _cli(["--get"], capsys)
    assert rc == 1 and "configuration error (DB_BACKUP_RETENTION_DAYS)" in err


def test_cli_as_a_module_prints_only_the_number(cli_db):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("DB_BACKUP_", "HTTP", "HTTPS"))}
    env.update(DATABASE_URL=cli_db.url, PYTHONPATH=str(SERVICE), DB_BACKUP_RETENTION_DAYS="11")
    r = subprocess.run([sys.executable, "-m", "app.maintenance.backup_retention", "--get"], cwd=str(cli_db.path.parent), env=env, capture_output=True,
                       text=True, timeout=120)
    assert r.returncode == 0 and r.stdout == "11\n", r.stderr


# ====================================================================================================================== migration
def test_migration_008_pattern():
    mig = SERVICE / "migrations"
    names = sorted(p.name for p in mig.glob("*.sql"))
    assert names[-1] == "008_retention_override.sql" and not any(n.startswith("008_") and n != names[-1] for n in names)
    sql = (mig / "008_retention_override.sql").read_text(encoding="utf-8")
    assert "CREATE TABLE IF NOT EXISTS agent_meta.retention_override" in sql and re.search(r"\bkey\s+text\s+PRIMARY KEY", sql)
    assert "value BETWEEN 1 AND 365" in sql and "key IN ('db_backup_retention_days')" in sql
    assert "GRANT SELECT, INSERT, UPDATE ON agent_meta.retention_override TO oe_agent_app" in sql and "DELETE ON agent_meta.retention_override" not in sql
    assert sql.count("$r$") == 2 and "information_schema.schemata" in sql
    cols = {c.name for c in RetentionOverride.__table__.columns}
    assert cols == {"key", "value", "updated_by", "updated_at"} and RetentionOverride.__table__.schema == "agent_meta"
