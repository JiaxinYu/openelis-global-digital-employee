"""開發者自測（self-test），不是 QA 驗收。sim 測試共用 fixtures。

沿用 tests/digital-employee/conftest.py 的 PG 連線慣例；本目錄只新增，不修改既有 QA 檔。
環境變數：QA_PG_HOST / QA_PG_PORT（本機預設 5432 的 cluster）、SIM_PG_DB（預設 clinlims_sim）。
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

SIM_DIR = Path(__file__).resolve().parent
REPO_ROOT = SIM_DIR.parents[2]
LABSIM_ROOT = REPO_ROOT / "tools" / "lab-sim"
if str(LABSIM_ROOT) not in sys.path:
    sys.path.insert(0, str(LABSIM_ROOT))

SIM_PG_HOST = os.environ.get("QA_PG_HOST", "127.0.0.1")
SIM_PG_PORT = os.environ.get("QA_PG_PORT", "55432")
SIM_PG_DB = os.environ.get("SIM_PG_DB", "clinlims_sim")
SIM_SUPER_DSN = f"postgresql+psycopg://postgres:postgres@{SIM_PG_HOST}:{SIM_PG_PORT}/{SIM_PG_DB}"
SIM_RO_DSN = f"postgresql+psycopg://oe_agent_ro:oe_agent_ro_change_me@{SIM_PG_HOST}:{SIM_PG_PORT}/{SIM_PG_DB}"
SIM_APP_DSN = f"postgresql+psycopg://oe_agent_app:oe_agent_app_change_me@{SIM_PG_HOST}:{SIM_PG_PORT}/{SIM_PG_DB}"


def read_jsonl(path: Path):
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


@pytest.fixture(scope="session")
def sim_out(tmp_path_factory):
    """seed 42 / small profile 完整輸出（session 內只產生一次）。"""
    from labsim.generate import generate
    out = tmp_path_factory.mktemp("labsim42")
    manifest = generate(seed=42, profile="small", out_dir=out)
    return out, manifest


@pytest.fixture(scope="session")
def sim_out43(tmp_path_factory):
    from labsim.generate import generate
    out = tmp_path_factory.mktemp("labsim43")
    manifest = generate(seed=43, profile="small", out_dir=out)
    return out, manifest


@pytest.fixture(scope="session")
def rows42(sim_out):
    return read_jsonl(sim_out[0] / "samples.jsonl")
