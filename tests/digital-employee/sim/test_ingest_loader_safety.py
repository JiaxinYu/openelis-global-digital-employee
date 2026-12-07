"""開發者自測（self-test），不是 QA 驗收。SIM-INGEST-13：loader 安全閘（必須在建立任何連線前拒絕）。"""
import socket

import pytest


@pytest.fixture
def no_connect(monkeypatch):
    calls = []

    def boom(*a, **k):
        calls.append(a)
        raise AssertionError("network connection attempted")
    monkeypatch.setattr(socket, "create_connection", boom)
    monkeypatch.setattr(socket.socket, "connect", lambda self, *a, **k: boom(*a))
    import sqlalchemy
    monkeypatch.setattr(sqlalchemy, "create_engine", boom)
    return calls


GOOD = "postgresql+psycopg://postgres:x@127.0.0.1:5432/clinlims_sim"


@pytest.mark.parametrize("dsn,env,why", [
    ("postgresql+psycopg://postgres:x@10.1.2.3:5432/clinlims_sim", "1", "remote host"),
    ("postgresql+psycopg://postgres:x@db.hospital.example:5432/clinlims_sim", "1", "remote name"),
    ("postgresql+psycopg://postgres:x@127.0.0.1:5432/openelis_prod", "1", "db not allowlisted"),
    (GOOD, None, "missing LABSIM_ALLOW_LOAD"),
    (GOOD, "0", "LABSIM_ALLOW_LOAD != 1"),
])
def test_sim_ingest_13_gate_refuses_before_connecting(dsn, env, why, monkeypatch, no_connect, tmp_path):
    from labsim.ingest.safety import SafetyError, check_gate
    from labsim.ingest.loader import load_dataset
    if env is None:
        monkeypatch.delenv("LABSIM_ALLOW_LOAD", raising=False)
    else:
        monkeypatch.setenv("LABSIM_ALLOW_LOAD", env)
    with pytest.raises(SafetyError):
        check_gate(dsn)
    with pytest.raises(SafetyError):
        load_dataset(dsn, tmp_path)
    assert no_connect == [], why


def test_sim_ingest_13_gate_accepts_allowlisted(monkeypatch):
    from labsim.ingest.safety import check_gate
    monkeypatch.setenv("LABSIM_ALLOW_LOAD", "1")
    check_gate(GOOD)
    check_gate("postgresql+psycopg://postgres:x@localhost:55432/clinlims")


def test_sim_ingest_13_cli_exit_nonzero(monkeypatch, tmp_path, capsys):
    from labsim.cli import main
    monkeypatch.delenv("LABSIM_ALLOW_LOAD", raising=False)
    assert main(["load", "--dsn", GOOD, "--data", str(tmp_path)]) != 0
