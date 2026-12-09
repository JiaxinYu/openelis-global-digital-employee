"""Tests with a fake psql (a python script that answers the SELECTs from a JSON state file). No database needed."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import export_head as E  # noqa: E402

FAKE = r'''
import json, sys
st = json.load(open(sys.argv[1]))
sql = sys.argv[sys.argv.index("-c") + 1]
rows = st["rows"]
if "verify_chain" in sql:
    print("%s|%s" % ("t" if st["ok"] else "f", st["msg"]))
elif "count(*)" in sql:
    print(len(rows))
elif "order by seq desc" in sql:
    r = rows[-1]; print("%d|%s|%s" % (r[0], r[1], "2026-12-09T00:00:00.000000Z")) if rows else None
elif "where seq =" in sql:
    seq = int(sql.split("seq =")[1].strip(" ;"))
    print(*[r[1] for r in rows if r[0] == seq])
else:
    sys.exit(3)
'''


@pytest.fixture()
def fake(tmp_path):
    script = tmp_path / "fakepsql.py"
    script.write_text(FAKE)
    state = tmp_path / "state.json"

    def write(rows, ok=True, msg="OK chain intact"):
        state.write_text(json.dumps({"rows": rows, "ok": ok, "msg": msg}))
    write([[1, "aa"], [2, "bb"], [3, "cc"]])
    return [sys.executable, str(script), str(state)], write


def test_export_head(fake):
    cmd, _ = fake
    h = E.export_head(cmd)
    assert h["verify_chain_ok"] and h["row_count"] == 3 and h["head_seq"] == 3 and h["head_hash"] == "cc"


def test_compare_detects_growth_truncation_and_rewrite(fake):
    cmd, write = fake
    old = E.export_head(cmd)
    write([[1, "aa"], [2, "bb"], [3, "cc"], [4, "dd"]])
    assert E.compare(cmd, old)[0]
    write([[1, "aa"], [2, "bb"]])                                                  # tail truncated, chain still "OK"
    ok, why = E.compare(cmd, old)
    assert not ok and "SHORTER" in why
    write([[1, "aa"], [2, "XX"], [3, "YY"], [4, "ZZ"]])                            # rewritten from row 2, still internally consistent
    ok, why = E.compare(cmd, old)
    assert not ok and "changed" in why
    write([[1, "aa"], [2, "bb"], [3, "cc"]], ok=False, msg="BROKEN at 2")
    assert not E.compare(cmd, old)[0]


def test_cli_never_overwrites_and_only_selects(fake, tmp_path, capsys):
    cmd, _ = fake
    out = tmp_path / "head_v1.json"
    argv = ["--psql", " ".join(cmd), "--out", str(out)]
    assert E.main(argv) == 0 and json.loads(out.read_text())["head_seq"] == 3
    assert E.main(argv) == 2                                                       # existing file: refused
    for sql in (E.SQL_VERIFY, E.SQL_COUNT, E.SQL_HEAD, E.SQL_AT):
        assert sql.lstrip().lower().startswith("select")


def test_connection_error_is_exit_2(tmp_path):
    assert E.main(["--psql", f"{sys.executable} -c 'import sys; sys.exit(1)'"]) == 2
