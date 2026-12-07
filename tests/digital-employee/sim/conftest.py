"""開發者自測（self-test），不是 QA 驗收。sim 測試共用 fixtures。

沿用 tests/digital-employee/conftest.py 的 PG 連線慣例；本目錄只新增，不修改既有 QA 檔。
環境變數：QA_PG_HOST / QA_PG_PORT、SIM_PG_DB（預設 clinlims_sim，無 QA seed 樣本，確保 oracle 精確）。
"""
from __future__ import annotations

import pytest

import simlib  # noqa: F401  (設定 sys.path)
from simlib import read_jsonl


@pytest.fixture(scope="session")
def sim_out(tmp_path_factory):
    """seed 42 / small profile 完整輸出（session 內只產生一次）。"""
    from labsim.generate import generate
    out = tmp_path_factory.mktemp("labsim42")
    return out, generate(seed=42, profile="small", out_dir=out)


@pytest.fixture(scope="session")
def sim_out43(tmp_path_factory):
    from labsim.generate import generate
    out = tmp_path_factory.mktemp("labsim43")
    return out, generate(seed=43, profile="small", out_dir=out)


@pytest.fixture(scope="session")
def rows42(sim_out):
    return read_jsonl(sim_out[0] / "samples.jsonl")
