"""The bridge exposes the weekly rating API through the same prefix / session / CSRF / suspension path as every other DE endpoint."""
from __future__ import annotations

import http.client
import json

from test_bridge_guard import FakeUpstream, bridge  # noqa: F401  (fixture)

P = "/api/OpenELIS-Global/rest/digital-employee"


def call(port, method, path, cookie="JSESSIONID=acl_ok", headers=None, body=None):
    c = http.client.HTTPConnection("127.0.0.1", port)
    h = {"Cookie": cookie, **(headers or {})}
    if body is not None:
        h["Content-Type"] = "application/json"
    c.request(method, P + path, body=json.dumps(body) if body is not None else None, headers=h)
    r = c.getresponse()
    return r.status, r.read()


def test_rating_routes_are_proxied_to_internal_v1(bridge):
    assert call(bridge, "GET", "/rating/status")[0] == 200
    assert call(bridge, "GET", "/admin/rating/summary?from_week=2026-W40")[0] == 200
    assert call(bridge, "GET", "/admin/rating/page")[0] == 200
    assert call(bridge, "POST", "/rating/submit", headers={"X-CSRF-Token": "c"}, body={"stars": 2})[0] == 200
    assert call(bridge, "POST", "/rating/skip", headers={"X-CSRF-Token": "c"}, body={})[0] == 200
    assert FakeUpstream.hits == ["/internal/v1/rating/status", "/internal/v1/admin/rating/summary?from_week=2026-W40", "/internal/v1/admin/rating/page",
                                 "POST /internal/v1/rating/submit", "POST /internal/v1/rating/skip"]


def test_rating_requires_login_and_csrf_and_not_suspended(bridge):
    c = http.client.HTTPConnection("127.0.0.1", bridge)
    c.request("GET", P + "/rating/status")                                    # no session cookie
    assert c.getresponse().status == 401
    st, body = call(bridge, "POST", "/rating/submit", body={"stars": 3})      # no CSRF token
    assert st == 403 and json.loads(body)["error"]["code"] == "CSRF_INVALID"
    FakeUpstream.suspended["acl_bad"] = True
    st, body = call(bridge, "GET", "/rating/status", cookie="JSESSIONID=acl_bad")
    assert st == 403 and json.loads(body)["error"]["code"] == "GUARD_SUSPENDED"
    assert FakeUpstream.hits == []                                              # neither the CSRF failure nor the suspended account reached the DE api
