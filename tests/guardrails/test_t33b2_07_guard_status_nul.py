"""T33-B2-07: GET /internal/guard/status with a U+0000 in login answers 422 (not 500) and the gateway sidecar never sends such a login."""
from __future__ import annotations

from conftest import GUARD_TOKEN

from test_sidecar_guard import FakeDE, gw  # noqa: F401  (fixture reuse)


def test_status_nul_login_is_422(client):
    r = client.get("/internal/guard/status", params={"login": "acl_mt_a\x00"}, headers={"X-Guard-Token": GUARD_TOKEN})
    assert r.status_code == 422, r.text


def test_status_nul_login_still_needs_token(client):
    r = client.get("/internal/guard/status", params={"login": "acl_mt_a\x00"}, headers={"X-Guard-Token": "wrong"})
    assert r.status_code == 401


def test_status_normal_login_unchanged(client):
    r = client.get("/internal/guard/status", params={"login": "acl_mt_a"}, headers={"X-Guard-Token": GUARD_TOKEN})
    assert r.status_code == 200 and r.json()["suspended"] is False


def test_sidecar_does_not_query_for_nul_login(gw):  # noqa: F811
    app, gc, killed = gw
    FakeDE.calls.clear()
    assert gc.check("acl_mt_a\x00") is None
    assert FakeDE.calls == []
    assert gc.check("acl_mt_a")["suspended"] is False and len(FakeDE.calls) == 1
