"""fix2 F2-22 / P-08: bridge -> DE keep-alive race.  Pooled upstream connections expire before uvicorn's 5 s idle close; idempotent requests get ONE retry on a stale connection, POST never."""
from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[2]


def load():
    os.environ.setdefault("BRIDGE_SHARED_SECRET", "x" * 32)
    spec = importlib.util.spec_from_file_location("de_bridge_fix2", ROOT / "deploy" / "trial-full" / "de_bridge.py")
    mod = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(mod)
    except SystemExit:
        pytest.skip("de_bridge needs more environment to import")
    return mod


class Stub:
    def __init__(self, fail_times, exc=httpx.ReadError):
        self.fail, self.exc, self.sent = fail_times, exc, 0

    def build_request(self, method, url, headers=None, content=None):
        return (method, url)

    def send(self, req, stream=False):
        self.sent += 1
        if self.sent <= self.fail:
            raise self.exc("stale")
        return "ok"


def test_keepalive_expiry_is_below_uvicorn_default():
    m = load()
    assert m.API_KEEPALIVE_EXPIRY < 5.0
    pool = m.api._transport._pool
    assert pool._keepalive_expiry == m.API_KEEPALIVE_EXPIRY


@pytest.mark.parametrize("exc", [httpx.ReadError, httpx.RemoteProtocolError])
def test_get_is_retried_once(exc):
    m = load(); c = Stub(1, exc)
    assert m.send_upstream(c, "GET", "http://x/", {}, None) == "ok" and c.sent == 2


def test_get_gives_up_after_one_retry():
    m = load(); c = Stub(2)
    with pytest.raises(httpx.ReadError):
        m.send_upstream(c, "GET", "http://x/", {}, None)
    assert c.sent == 2


def test_post_is_never_replayed():
    m = load(); c = Stub(1)
    with pytest.raises(httpx.ReadError):
        m.send_upstream(c, "POST", "http://x/", {}, b"{}")
    assert c.sent == 1


def test_other_errors_are_not_retried():
    m = load(); c = Stub(1, httpx.ConnectTimeout)
    with pytest.raises(httpx.ConnectTimeout):
        m.send_upstream(c, "GET", "http://x/", {}, None)
    assert c.sent == 1
