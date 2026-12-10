"""T33-B1-09 (NF-2 family): a non-ASCII Cookie pair (another app on the same host) must not make the session lookup fail (it was 503 oe_session_unreachable for EVERY /api request)."""
from __future__ import annotations

import pytest

from conftest import API, Browser

BAD = "zz=" + "測試".encode("utf-8").decode("latin-1")          # how http.server hands a UTF-8 cookie value to the sidecar (latin-1 decoded header)


def test_ascii_cookie_helper(gw):
    f = gw.la.ascii_cookie
    assert f("JSESSIONID=abc; x=1") == "JSESSIONID=abc; x=1"
    assert f("") == "" and f(None) is None
    assert f("JSESSIONID=abc; " + BAD + "; k=v") == "JSESSIONID=abc; k=v"
    assert f(BAD) == ""
    assert f("JSESSIONID=abc;\u200b x=1") == "JSESSIONID=abc"          # a non-printable pair is dropped, the clean JSESSIONID pair stays


@pytest.mark.parametrize("anonymous", [False, True])
def test_non_ascii_cookie_pair_does_not_break_auth(gw, anonymous):
    b = Browser(gw)
    if not anonymous:
        assert b.login("alice", "pw-a")[0] == 200
    cookie = ("" if anonymous else "JSESSIONID=" + b.sid + "; ") + BAD
    st, hd, _ = b._req("GET", "/_acl/auth", None, b._headers({"X-Original-URI": API + "/rest/menu", "X-Original-Method": "GET", "Cookie": cookie}))
    assert st == 200, (st, hd.get("x-acl-reason"))
    assert "unreachable" not in hd.get("x-acl-reason", "")


def test_session_still_identified_when_bad_pair_is_present(gw):
    b = Browser(gw)
    assert b.login("alice", "pw-a")[0] == 200
    sess = gw.app.get_session("JSESSIONID=" + b.sid + "; " + BAD)
    assert sess and sess.get("loginName") == "alice"
