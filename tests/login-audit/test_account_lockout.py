"""OWC1-03: per-account login lockout across client IPs (sidecar).  Synthetic accounts only; the fake OE / fake DE of conftest.py."""
from __future__ import annotations

import http.client
import json
import time

from conftest import API, TOKEN, Browser, FakeDE, FakeOE

N = 10          # default ACL_LOCKOUT_THRESHOLD


def attempt(gw, user, pw, i):
    """one login from its own client IP (nginx passes CF-Connecting-IP from the trusted tunnel peer)"""
    b = Browser(gw, cf_ip="203.0.113.%d" % (i % 250 + 1))
    st, hd, data = b.login(user, pw)
    return st, hd, data, b


def fail_n(gw, user, n, start=0):
    return [attempt(gw, user, "wrong-%d" % i, start + i)[0] for i in range(n)]


def jbody(data):
    j = json.loads(data); j.pop("retry_after", None); return j


def machine(gw, method, path, body=None, token=TOKEN):
    c = http.client.HTTPConnection("127.0.0.1", gw.port, timeout=10)
    c.request(method, path, body=json.dumps(body).encode() if body is not None else None, headers={"X-Guard-Token": token, "Content-Type": "application/json"})
    r = c.getresponse(); return r.status, json.loads(r.read() or b"{}")


def test_threshold_across_ips_blocks_even_the_correct_password(gw):
    assert fail_n(gw, "alice", N - 1) == [401] * (N - 1)                       # still OE's own answer below the threshold
    assert attempt(gw, "alice", "wrong-last", 50)[0] == 401                  # the N-th failure sets the lock
    st, hd, data, _ = attempt(gw, "alice", "pw-a", 99)                       # correct password, yet another IP
    j = json.loads(data)
    assert st == 403 and j["reason"] == "login_locked" and hd["x-acl-reason"] == "login_locked" and int(hd["retry-after"]) > 0
    assert not any(s["login"] == "alice" for s in FakeOE.sessions.values())   # OE never even saw the correct password


def test_unknown_account_is_counted_and_answered_like_a_known_one(gw):
    fail_n(gw, "alice", N); fail_n(gw, "nobody-here", N)
    a = attempt(gw, "alice", "pw-a", 120); u = attempt(gw, "nobody-here", "whatever", 121)
    assert a[0] == u[0] == 403
    assert jbody(a[2]) == jbody(u[2]) and set(a[1]) - {"date"} >= {"retry-after", "x-acl-reason"}
    assert {k: v for k, v in a[1].items() if k in ("x-acl-reason", "content-type")} == {k: v for k, v in u[1].items() if k in ("x-acl-reason", "content-type")}
    assert "alice" not in a[2].decode() and "nobody-here" not in u[2].decode()    # the text does not even echo the name


def test_lock_response_time_is_the_same_for_known_and_unknown_names(gw):
    fail_n(gw, "alice", N); fail_n(gw, "nobody-here", N)
    def med(user):
        ts = []
        for i in range(15):
            t = time.perf_counter(); attempt(gw, user, "x", 130 + i); ts.append(time.perf_counter() - t)
        return sorted(ts)[len(ts) // 2]
    ma, mu = med("alice"), med("nobody-here")
    assert abs(ma - mu) < 0.05, (ma, mu)                                      # both are answered locally, no OE round trip


def test_failures_below_threshold_do_not_lock_and_success_resets_the_counter(gw):
    fail_n(gw, "bob", N - 1)
    assert attempt(gw, "bob", "pw-b", 70)[0] == 200                          # correct login clears the counter
    gw.la.drain()
    fail_n(gw, "bob", N - 1, start=80)
    assert attempt(gw, "bob", "pw-b", 95)[0] == 200                          # still not locked: 9 + 9 failures were never 10 in a row


def test_name_variants_share_one_counter(gw):
    for i, v in enumerate(["carol", "CAROL", " Carol ", "carol", "cArOl", "ＣＡＲＯＬ", "carol", "CAROL", "carol", "carol"]):
        attempt(gw, v, "bad", i)
    assert attempt(gw, "carol", "pw-c", 77)[1].get("x-acl-reason") == "login_locked"


def test_lock_is_time_limited_and_not_extended_by_attempts_during_the_lock(gw):
    fail_n(gw, "dave", N)
    k = gw.la._lkey("dave"); until = gw.la._fails[k]["until"]
    assert 0 < until - time.time() <= gw.la.LOCK_SECONDS + 1
    for i in range(30):                                                      # an attacker hammering a locked administrator
        assert attempt(gw, "dave", "x%d" % i, 150 + i)[0] == 403
    assert gw.la._fails[k]["until"] == until                                 # never extended: it ends on schedule
    gw.la._fails[k]["until"] = time.time() - 1                               # lock time over
    assert attempt(gw, "dave", "pw-d", 200)[0] == 200                        # the correct password works again
    gw.la.drain()


def test_admin_unlock_endpoint_needs_the_token_and_lifts_the_lock_at_once(gw):
    fail_n(gw, "erin", N)
    assert machine(gw, "POST", "/_acl/lockout/unlock", {"login": "erin"}, token="wrong")[0] == 403
    assert machine(gw, "GET", "/_acl/lockout/list", token="")[0] == 403
    st, doc = machine(gw, "GET", "/_acl/lockout/list")
    assert st == 200 and [x["login"] for x in doc["locked"]] == ["erin"] and doc["threshold"] == N
    assert attempt(gw, "erin", "pw-e", 210)[0] == 403                        # a plain client can not reach /_acl/... as a login
    st, doc = machine(gw, "POST", "/_acl/lockout/unlock", {"login": "erin", "by": "other-admin"})
    assert st == 200 and doc["was_locked"] is True
    assert attempt(gw, "erin", "pw-e", 211)[0] == 200
    assert machine(gw, "POST", "/_acl/lockout/unlock", {"login": "erin"})[1]["was_locked"] is False
    assert machine(gw, "POST", "/_acl/lockout/unlock", {})[0] == 422
    unlock_rows = gw.rows("LOGIN_UNLOCK")
    assert unlock_rows and unlock_rows[0]["unlocked_by"] == "other-admin" and unlock_rows[0]["who"]["login_name"] == "erin"


def test_lock_writes_audit_row_and_admin_alert_without_secrets(gw):
    fail_n(gw, "alice", N)
    gw.la.drain()
    rows = gw.rows("LOGIN_LOCKOUT")
    assert len(rows) == 1 and rows[0]["result"] == "DENY" and rows[0]["reason_code"] == "account_locked" and rows[0]["who"]["login_name"] == "alice"
    assert rows[0]["threshold"] == N and rows[0]["lock_s"] == gw.la.LOCK_SECONDS
    locks = [a for a in FakeDE.alerts if a.get("kind") == "account_locked"]
    assert len(locks) == 1 and locks[0]["login"] == "alice" and locks[0]["until"].endswith("Z") and locks[0]["new_ip"]
    blob = open(gw.jsonl, encoding="utf-8").read() + json.dumps(FakeDE.alerts)
    assert "wrong-" not in blob and "pw-a" not in blob                       # never a password
    attempt(gw, "alice", "pw-a", 300)
    assert len(gw.rows("LOGIN_LOCKOUT")) == 1 and gw.rows("LOGIN")[-1]["reason_code"] == "login_locked"    # refused attempts are audited as blocked logins, no second lock event


def test_alert_failure_never_changes_the_lock(gw):
    FakeDE.fail_alert[0] = True
    fail_n(gw, "alice", N); gw.la.drain()
    assert attempt(gw, "alice", "pw-a", 310)[1].get("x-acl-reason") == "login_locked"


def test_lock_survives_a_sidecar_restart_but_counters_do_not_matter(gw):
    fail_n(gw, "alice", N); gw.la.drain()
    gw.la._fails.clear(); gw.la.load()
    assert attempt(gw, "alice", "pw-a", 320)[1].get("x-acl-reason") == "login_locked"


def test_oe_outage_is_not_a_wrong_password(gw):
    FakeOE.fail_status[0] = 503
    fail_n(gw, "alice", N + 3)
    FakeOE.fail_status[0] = 401
    assert attempt(gw, "alice", "pw-a", 330)[0] == 200


def test_lockout_can_be_switched_off(gw):
    gw.la.LOCKOUT = False
    fail_n(gw, "alice", N + 5)
    assert attempt(gw, "alice", "pw-a", 340)[0] == 200


def test_memory_is_bounded_for_unknown_names(gw):
    for i in range(gw.la.MAX_ENTRIES + 50):
        gw.la._fails["h%d" % i] = {"t": [time.time() - i], "until": 0.0, "login": ""}
    attempt(gw, "x1", "bad", 1); fail_n(gw, "x2", 1)
    assert len(gw.la._fails) <= gw.la.MAX_ENTRIES + 3
