"""開發者自測（self-test），不是 QA 驗收。sim 測試共用 fixtures。

沿用 tests/digital-employee/conftest.py 的 PG 連線慣例；本目錄只新增，不修改既有 QA 檔。
環境變數：QA_PG_HOST / QA_PG_PORT、SIM_PG_DB（預設 clinlims_sim，無 QA seed 樣本，確保 oracle 精確）。
"""
from __future__ import annotations

import os

import pytest

import simlib  # noqa: F401  (設定 sys.path)
from simlib import read_jsonl


# SIM_SEED（預設 42）：整個 sim 套件以該 seed 的資料執行（R3 以 42 與 43 各完整驗證一次）；sim_out43 固定為「另一個 seed」
SIM_SEED = int(os.environ.get("SIM_SEED", "42"))
OTHER_SEED = 43 if SIM_SEED == 42 else 42


@pytest.fixture(scope="session")
def sim_out(tmp_path_factory):
    """seed 42 / small profile 完整輸出（session 內只產生一次）。"""
    from labsim.generate import generate
    out = tmp_path_factory.mktemp("labsim42")
    return out, generate(seed=SIM_SEED, profile="small", out_dir=out)


@pytest.fixture(scope="session")
def sim_out43(tmp_path_factory):
    from labsim.generate import generate
    out = tmp_path_factory.mktemp("labsim43")
    return out, generate(seed=OTHER_SEED, profile="small", out_dir=out)


@pytest.fixture(scope="session")
def rows42(sim_out):
    return read_jsonl(sim_out[0] / "samples.jsonl")


# ---------------------------------------------------------------------------
# 沙盒：載入 seed 42 資料到 clinlims_sim（rebase 到載入當下），並提供接到該庫的 agent app
# ---------------------------------------------------------------------------
import os
from datetime import datetime, timedelta

import httpx
import pytest_asyncio


@pytest.fixture(scope="session")
def loaded_db(sim_out):
    from labsim.ingest.loader import load_dataset
    from labsim.ingest.common import tzinfo
    os.environ["LABSIM_ALLOW_LOAD"] = "1"
    out, manifest = sim_out
    now = datetime.now(tzinfo("+08:00")).replace(microsecond=0)
    summary = load_dataset(simlib.SIM_SUPER_DSN, out, rebase_now=True, now=now)
    return dict(out=out, load_now=now, summary=summary,
                delta=timedelta(seconds=summary["rebase_delta_seconds"]))


@pytest.fixture(scope="function")
def sim_app(loaded_db, tmp_path):
    from sqlalchemy import create_engine, text
    from app.main import create_app
    eng = create_engine(simlib.SIM_SUPER_DSN)
    with eng.begin() as c:
        c.execute(text("TRUNCATE agent_meta.webhook_deliveries, agent_meta.notifications, agent_meta.schedule_runs, "
                       "agent_meta.schedules, agent_meta.webhooks, agent_meta.pending_actions, agent_meta.messages, "
                       "agent_meta.conversations, agent_meta.audit_logs CASCADE"))
    eng.dispose()
    app = create_app(settings=simlib.make_settings(tmp_path / "exports"))
    yield app
    app.state.db_manager.dispose()


@pytest_asyncio.fixture(scope="function")
async def sim_client(sim_app):
    transport = httpx.ASGITransport(app=sim_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://sim-bridge.local") as client:
        yield client


# ---------------------------------------------------------------------------
# 記錄外掛（計畫 §6.1）：events.jsonl（hash 鏈）、每個失敗/xfail 的原始輸出、summary.txt、results.json
# ---------------------------------------------------------------------------
import hashlib
import json
import re
import time

ROUND = os.environ.get("SIM_ROUND", "R1")
ATTEMPT = os.environ.get("SIM_ATTEMPT", "1")
LOG_DIR = simlib.SIM_DIR / "logs" / ROUND
_state = {"seq": 0, "prev": "0" * 64, "results": []}
_RAW = {}
_ev = LOG_DIR / "events.jsonl"
if _ev.exists() and _ev.stat().st_size:  # 同一 round 的後續 pytest 程序接續既有 hash 鏈
    _lines = _ev.read_text(encoding="utf-8").splitlines()
    _state["seq"] = json.loads(_lines[-1])["seq"]
    _state["prev"] = hashlib.sha256(_lines[-1].encode()).hexdigest()


def _tid(name):
    m = re.search(r"(sim_[a-z0-9]+_\d+[a-z]?)", name)
    return m.group(1).upper().replace("SIM_", "SIM-").replace("_", "-") if m else name


@pytest.fixture
def record_raw(request):
    """測試把 agent 原始回應（原樣）存下來：record_raw(label, obj)。失敗／非預期時寫入 logs。"""
    store = _RAW.setdefault(request.node.nodeid, [])

    def _rec(label, obj, prompt=None, persona=None, status=None):
        store.append(dict(label=label, prompt=prompt, persona=persona, http_status=status, raw=obj))
    return _rec


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    rep = outcome.get_result()
    if rep.when != "call" and not (rep.when == "setup" and rep.failed):
        return
    gap = item.get_closest_marker("xfail")
    if rep.skipped and gap is not None:
        verdict, cls = "KNOWN_GAP", "K"
    elif rep.passed:
        verdict, cls = "PASS", "-"
    elif rep.failed:
        verdict, cls = "FAIL", item.get_closest_marker("failclass").args[0] if item.get_closest_marker("failclass") else "?"
    else:
        verdict, cls = rep.outcome.upper(), "-"
    tid = _tid(item.name)
    d = LOG_DIR / re.sub(r"[^A-Za-z0-9_.-]", "_", item.name) / ATTEMPT
    raws = _RAW.get(item.nodeid, [])
    if verdict in ("FAIL", "KNOWN_GAP") or any(x.get("unexpected") for x in raws):
        why = ""
        if call.excinfo is not None:
            why = "".join(__import__("traceback").format_exception(call.excinfo.type, call.excinfo.value, call.excinfo.tb))
        _write(d / "stdout.txt", "".join(s for n, s in rep.sections if "stdout" in n))
        _write(d / "stderr.txt", "".join(s for n, s in rep.sections if "stderr" in n or "log" in n) + "\n" + why)
        _write(d / "cmd.txt", f"SIM_ROUND={ROUND} SIM_ATTEMPT={ATTEMPT} pytest '{item.nodeid}'\n")
        _write(d / "agent_response_raw.json", json.dumps(raws, ensure_ascii=False, indent=2, default=str))
        sha = hashlib.sha256((d / "agent_response_raw.json").read_bytes()).hexdigest()
        _write(d / "sha256.txt", f"agent_response_raw.json {sha}\n")
    if verdict in ("FAIL", "KNOWN_GAP") and raws:   # SIM-LOG-02：agent 輸出不符預期 → 每筆原始回應登錄一行
        why = ("".join(__import__("traceback").format_exception_only(call.excinfo.type, call.excinfo.value)).strip()
               if call.excinfo is not None else "xfail(strict) known gap")
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        with open(LOG_DIR / "unexpected_outputs.jsonl", "a", encoding="utf-8") as fh:
            for x in raws:
                fh.write(json.dumps(dict(test_id=tid, nodeid=item.nodeid, attempt=int(ATTEMPT), verdict=verdict,
                                         prompt=x.get("prompt"), persona=x.get("persona"), http_status=x.get("http_status"),
                                         raw_response=x.get("raw"), judgment=why[:500]), ensure_ascii=False, default=str) + "\n")
    _state["seq"] += 1
    ev = dict(seq=_state["seq"], ts_utc=datetime.utcnow().isoformat(timespec="milliseconds") + "Z", round=ROUND,
              test_id=tid, nodeid=item.nodeid, attempt=int(ATTEMPT), verdict=verdict, **{"class": cls},
              duration_ms=int(rep.duration * 1000), raw_ref=str(d.relative_to(simlib.SIM_DIR)) if d.exists() else None,
              prev_sha256=_state["prev"])
    line = json.dumps(ev, ensure_ascii=False, sort_keys=True)
    _state["prev"] = hashlib.sha256(line.encode()).hexdigest()
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    with open(LOG_DIR / "events.jsonl", "a", encoding="utf-8") as fh:
        fh.write(line + "\n")
    _state["results"].append(ev)


def pytest_sessionfinish(session, exitstatus):
    res = _state["results"]
    if not res:
        return
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    lines = [f"{'TEST_ID':<16}{'VERDICT':<10}{'ATT':<4}{'CLASS':<6}NODE", "-" * 78]
    for e in res:
        lines.append(f"{e['test_id']:<16}{e['verdict']:<10}{e['attempt']:<4}{e['class']:<6}{e['nodeid'].split('::', 1)[-1][:60]}")
    from collections import Counter
    c = Counter(e["verdict"] for e in res)
    lines += ["-" * 78, "TOTAL " + "  ".join(f"{k}={v}" for k, v in sorted(c.items()))]
    with open(LOG_DIR / f"summary_{int(time.time())}.txt", "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    with open(LOG_DIR / f"results_{int(time.time())}.json", "w", encoding="utf-8") as fh:
        json.dump([dict(round=e["round"], test_id=e["test_id"], title=e["nodeid"], **{"class": e["class"]},
                        verdict=e["verdict"], attempts=e["attempt"], duration_ms=e["duration_ms"],
                        evidence_paths=[e["raw_ref"]] if e["raw_ref"] else [], notes="") for e in res], fh,
                  ensure_ascii=False, indent=1)
