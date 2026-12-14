"""Fixtures for the local-knowledge-1214 deploy tests.  Synthetic data only; 127.0.0.1 stubs only; no docker, no network host.
No autouse fixtures (other test files in this directory must not be affected).  Shared code lives in helpers_v1.py."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from helpers_v1 import KEY, StubKb, StubOmlx, start_gateway_kb, write  # noqa: E402


@pytest.fixture
def kb_keyfile(tmp_path):
    p = str(tmp_path / "gw.key")
    write(p, KEY + "\n", 0o600)
    return p


@pytest.fixture
def stub_omlx():
    s = StubOmlx().start()
    yield s
    s.stop()


@pytest.fixture
def stub_kb():
    s = StubKb().start()
    yield s
    s.stop()


@pytest.fixture
def kb_gateway(kb_keyfile, stub_omlx, stub_kb, tmp_path):
    """Factory: kb_gateway(*extra_flags) -> url of a running mg_gateway_kb_v1.py (log in tmp_path/gw.log)."""
    procs = []

    def _start(*extra):
        p, url = start_gateway_kb(kb_keyfile, stub_omlx.url, stub_kb.url, extra=extra, log_file=str(tmp_path / "gw.log"))
        procs.append(p)
        return url

    yield _start
    for p in procs:
        p.terminate()
        p.wait(10)
