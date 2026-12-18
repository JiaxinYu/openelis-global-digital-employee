"""Superseded-session UI endpoints: GET /gw-session/superseded (time + IP) and POST /gw-session/relogin (expire stale cookie)."""
from __future__ import annotations

import json
import time

from conftest import API, Browser

OLD_CF, NEW_CF = "198.51.100.10", "203.0.113.77"
BASE = API + "/gw-session"


def _two_places(gw, user="alice", pw="pw-a"):
    a = Browser(gw, cf_ip=OLD_CF, ua="Mozilla/5.0 (Mac) Safari/605")
    b = Browser(gw, cf_ip=NEW_CF, ua="Mozilla/5.0 (Win) Chrome/124")
    assert a.login(user, pw)[0] == 200 and a.auth()[0] == 200
    assert b.login(user, pw)[0] == 200
    gw.la.drain()
    return a, b


def test_superseded_info_returns_time_and_ip_only_to_replaced_cookie(gw):
    t0 = time.time()
    a, b = _two_places(gw)

    # Replaced browser gets time + IP + no-store
    st, hd, body = a._req("GET", BASE + "/superseded", None, a._headers())
    assert st == 200
    assert hd.get("cache-control") == "no-store"
    doc = json.loads(body)
    assert doc["superseded"] is True
    assert doc["ip"] == NEW_CF
    assert abs(doc["at"] - t0) < 10

    # Active browser (b) and anonymous caller see {"superseded": false}
    st_b, _, body_b = b._req("GET", BASE + "/superseded", None, b._headers())
    assert st_b == 200 and json.loads(body_b) == {"superseded": False}

    anon = Browser(gw, cf_ip="198.51.100.99")
    st_n, _, body_n = anon._req("GET", BASE + "/superseded", None, anon._headers())
    assert st_n == 200 and json.loads(body_n) == {"superseded": False}


def test_relogin_requires_header_and_only_expires_superseded_cookie(gw):
    a, b = _two_places(gw)

    # Missing X-Astai-Relogin header -> 400, no Set-Cookie
    st, hd, _ = a._req("POST", BASE + "/relogin", b"", a._headers())
    assert st == 400 and "set-cookie" not in hd

    # Active session (b) -> 409, cookie untouched
    st_b, hd_b, _ = b._req("POST", BASE + "/relogin", b"", b._headers({"X-Astai-Relogin": "1"}))
    assert st_b == 409 and "set-cookie" not in hd_b

    # Replaced session (a) -> 200 + expired JSESSIONID cookie
    st_a, hd_a, body_a = a._req("POST", BASE + "/relogin", b"", a._headers({"X-Astai-Relogin": "1"}))
    assert st_a == 200 and json.loads(body_a) == {"ok": True, "cleared": True}
    sc = hd_a.get("set-cookie", "")
    assert sc.startswith("JSESSIONID=;") and "Max-Age=0" in sc and "Path=/api/OpenELIS-Global" in sc and "HttpOnly" in sc and "Secure" in sc


def test_superseded_methods_and_ip_toggle(gw, monkeypatch):
    a, _ = _two_places(gw)

    assert a._req("POST", BASE + "/superseded", b"", a._headers())[0] == 405
    assert a._req("GET", BASE + "/relogin", None, a._headers())[0] == 405
    assert a._req("GET", BASE + "/unknown", None, a._headers())[0] == 404

    monkeypatch.setattr(gw.la, "SHOW_SUP_IP", False)
    st, _, body = a._req("GET", BASE + "/superseded", None, a._headers())
    assert st == 200
    doc = json.loads(body)
    assert doc["superseded"] is True and doc["ip"] == ""
