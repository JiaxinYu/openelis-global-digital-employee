"""開發者自測（self-test），不是 QA 驗收。SIM-LOG-01（失敗留原始輸出）、SIM-LOG-03（events.jsonl hash 鏈）。"""
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import simlib


def _run_canary(round_name):
    env = dict(os.environ, SIM_ROUND=round_name, SIM_ATTEMPT="1")
    sim = simlib.SIM_DIR
    import shutil
    shutil.rmtree(sim / "logs" / round_name, ignore_errors=True)
    p = subprocess.run([sys.executable, "-m", "pytest", str(sim / "canary_case.py"), "-q", "-p", "no:cacheprovider",
                        "--rootdir", str(sim.parent), "-c", str(sim.parent / "pytest.ini")],
                       cwd=str(sim.parent), env=env, capture_output=True, text=True)
    return p, sim / "logs" / round_name


def test_sim_log_01_failure_keeps_raw_output():
    p, d = _run_canary("R0canary")
    assert p.returncode == 1, p.stdout + p.stderr  # canary 必須失敗
    att = next(d.glob("test_sim_canary_deliberate_failure/1"))
    for f in ("stdout.txt", "stderr.txt", "agent_response_raw.json", "cmd.txt", "sha256.txt"):
        assert (att / f).exists(), f
    assert "canary-stdout-marker" in (att / "stdout.txt").read_text()
    raw = json.loads((att / "agent_response_raw.json").read_text())
    assert raw[0]["raw"] == {"content": "canary raw agent response", "n": 1}  # 原樣、未遮蔽
    digest = hashlib.sha256((att / "agent_response_raw.json").read_bytes()).hexdigest()
    assert digest in (att / "sha256.txt").read_text()
    assert "deliberate canary failure" in (att / "stderr.txt").read_text()


def test_sim_log_02_unexpected_output_registered():
    p, d = _run_canary("R0canary2")
    assert p.returncode == 1
    lines = [json.loads(x) for x in (d / "unexpected_outputs.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 1, lines          # 只有 1 個失敗、1 筆 raw → 恰 1 筆
    e = lines[0]
    assert e["prompt"] == "canary prompt" and e["persona"] == "qa_admin"
    assert e["raw_response"] == {"content": "canary raw agent response", "n": 1}
    assert "deliberate canary failure" in e["judgment"] and e["verdict"] == "FAIL"


def verify_chain(path: Path):
    prev = "0" * 64
    seqs = []
    for line in path.read_text(encoding="utf-8").splitlines():
        ev = json.loads(line)  # 每行可解析
        assert ev["prev_sha256"] == prev, f"hash chain broken at seq {ev['seq']}"
        prev = hashlib.sha256(line.encode()).hexdigest()
        seqs.append(ev["seq"])
    return seqs


def test_sim_log_03_events_chain_and_tamper_detection():
    p, d = _run_canary("R0canary")
    seqs = verify_chain(d / "events.jsonl")
    assert seqs == list(range(1, len(seqs) + 1)) and len(seqs) == 2
    # 竄改一行必須被偵測
    ev = d / "events.jsonl"
    txt = ev.read_text().replace('"verdict": "PASS"', '"verdict": "FAIL"', 1)
    ev.write_text(txt)
    import pytest
    with pytest.raises(AssertionError):
        verify_chain(ev)
