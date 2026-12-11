"""OWC3-04: administrator / all-scope accounts get a progressive delay instead of a hard lock; regular accounts keep the lockout.  Synthetic accounts, fake OE / DE of conftest.py."""
from __future__ import annotations

import json
import time

import pytest

from conftest import FakeDE, FakeOE
from test_account_lockout import N, attempt, fail_n, jbody, machine


@pytest.fixture()
def adm(gw, monkeypatch):
    """alice = administrator (as privileged_login would classify her), everybody else regular"""
    monkeypatch.setattr(gw.app, "privileged_login", lambda name: str(name).strip().lower() == "alice")
    return gw


def entry(gw, name):
    return gw.la._fails.get(gw.la._lkey(name))


def test_admin_is_not_hard_locked_but_delayed_and_correct_password_works_after_the_wait(adm):
    fail_n(adm, "alice", N)                                                   # threshold reached: episode starts
    e = entry(adm, "alice")
    assert e["adm"] and e["level"] == 0
    st, hd, data, _ = attempt(adm, "alice", "pw-a", 200)                       # inside the wait: refused before OE, even with the right password
    assert st == 403 and json.loads(data)["reason"] == "login_locked" and int(hd["retry-after"]) >= 1
    assert not any(s["login"] == "alice" for s in FakeOE.sessions.values())
    e["until"] = time.time() - 1                                               # the wait is over
    assert attempt(adm, "alice", "pw-a", 201)[0] == 200                        # NOT locked: the correct password logs in
    assert entry(adm, "alice") is None                                         # success resets the whole episode


def test_delay_doubles_up_to_the_cap_and_a_wrong_password_during_the_wait_is_not_counted(adm, monkeypatch):
    monkeypatch.setattr(adm.la, "ADMIN_DELAY_BASE", 2); monkeypatch.setattr(adm.la, "ADMIN_DELAY_MAX", 60)
    fail_n(adm, "alice", N)
    waits = []
    for i in range(7):
        e = entry(adm, "alice"); waits.append(round(e["until"] - time.time()))
        assert attempt(adm, "alice", "wrong", 300 + i)[0] == 403              # inside the wait: not forwarded, not escalated
        assert entry(adm, "alice")["level"] == i
        e["until"] = time.time() - 1
        assert attempt(adm, "alice", "wrong", 310 + i)[0] == 401              # after the wait OE is asked again -> wrong -> next level
    assert waits == [2, 4, 8, 16, 32, 60, 60]
    assert adm.la.admin_delay_s(0) == 2 and adm.la.admin_delay_s(40) == 60


def test_one_audit_row_and_one_alert_per_episode(adm):
    fail_n(adm, "alice", N)
    for i in range(4):
        entry(adm, "alice")["until"] = time.time() - 1
        attempt(adm, "alice", "wrong", 400 + i)
    adm.la.drain()
    rows = adm.rows("LOGIN_THROTTLE")
    assert len(rows) == 1 and rows[0]["reason_code"] == "login_throttled" and rows[0]["who"]["login_name"] == "alice"
    assert adm.rows("LOGIN_LOCKOUT") == []
    assert [a["kind"] for a in FakeDE.alerts] == ["login_throttle"] and FakeDE.alerts[0]["login"] == "alice"
    assert "wrong" not in json.dumps(rows) and "pw-a" not in json.dumps(rows)


def test_regular_account_keeps_the_exact_lockout(adm):
    fail_n(adm, "bob", N)
    e = entry(adm, "bob")
    assert not e.get("adm") and e["until"] - time.time() > 800                  # ~900 s fixed lock
    st, hd, data, _ = attempt(adm, "bob", "pw-b", 220)
    assert st == 403 and json.loads(data)["reason"] == "login_locked" and int(hd["retry-after"]) > 800
    adm.la.drain()
    assert len(adm.rows("LOGIN_LOCKOUT")) == 1 and adm.rows("LOGIN_THROTTLE") == []
    st, doc = machine(adm, "POST", "/_acl/lockout/unlock", {"login": "bob"})
    assert doc["was_locked"] is True and attempt(adm, "bob", "pw-b", 221)[0] == 200      # unlock path unchanged


def test_below_threshold_admin_regular_and_unknown_look_identical(adm):
    out = {}
    for n in ("alice", "bob", "nobody-here"):
        out[n] = [attempt(adm, n, "wrong-%d" % i, 10 + i) for i in range(N - 1)]
    for i in range(N - 1):
        sig = {(o[i][0], o[i][2], tuple(sorted(k for k in o[i][1] if k not in ("date", "content-length", "set-cookie")))) for o in out.values()}
        assert len(sig) == 1                                                   # same status, body and header set for all three names


def test_at_and_after_threshold_body_shape_is_identical_for_admin_regular_and_unknown(adm):
    for n in ("alice", "bob", "nobody-here"):
        fail_n(adm, n, N)
    res = {n: attempt(adm, n, "pw-x", 230) for n in ("alice", "bob", "nobody-here")}
    assert len({r[0] for r in res.values()}) == 1
    assert len({json.dumps(jbody(r[2]), sort_keys=True) for r in res.values()}) == 1
    assert all("alice" not in r[2].decode() and "nobody" not in r[2].decode() for r in res.values())
    # documented residual: only Retry-After magnitude differs (admin short / regular long)
    assert int(res["alice"][1]["retry-after"]) < 10 < int(res["bob"][1]["retry-after"])
    assert int(res["nobody-here"][1]["retry-after"]) > 800                      # unknown names are treated like regular ones


def test_classification_runs_once_for_known_and_unknown_names_at_the_threshold(adm, monkeypatch):
    calls = []
    monkeypatch.setattr(adm.app, "privileged_login", lambda name: calls.append(name) or False)
    fail_n(adm, "bob", N); fail_n(adm, "ghost", N)
    attempt(adm, "bob", "x", 1); attempt(adm, "ghost", "x", 2)
    assert calls == ["bob", "ghost"]                                            # exactly one lookup each, none before the threshold, none afterwards


def test_classification_error_falls_back_to_the_regular_lock(adm, monkeypatch):
    def boom(name): raise RuntimeError("db down")
    monkeypatch.setattr(adm.app, "privileged_login", boom)
    fail_n(adm, "alice", N)
    assert not entry(adm, "alice").get("adm") and attempt(adm, "alice", "pw-a", 5)[0] == 403


def test_case_variants_share_the_counter_and_the_classification(adm):
    for i, n in enumerate(["alice", "ALICE", "Alice", "alice", "ALICE"] * 2):
        attempt(adm, n, "wrong", i)
    assert entry(adm, "alice")["adm"]


def test_episode_decays_after_a_quiet_window(adm):
    fail_n(adm, "alice", N)
    e = entry(adm, "alice"); e["until"] = time.time() - 1; e["last"] = time.time() - adm.la.LOCK_WINDOW - 5
    assert attempt(adm, "alice", "wrong", 9)[0] == 401
    e2 = entry(adm, "alice")
    assert not e2.get("adm") and len(e2["t"]) == 1                             # counting starts again from one failure


def test_admin_unlock_endpoint_clears_a_delay_and_state_survives_a_restart(adm):
    fail_n(adm, "alice", N)
    assert machine(adm, "GET", "/_acl/lockout/list")[1]["locked"][0]["mode"] == "delay"
    adm.la._persist(); adm.la._fails.clear(); adm.la.load()
    assert entry(adm, "alice")["adm"] and attempt(adm, "alice", "pw-a", 77)[0] == 403
    machine(adm, "POST", "/_acl/lockout/unlock", {"login": "alice"})
    assert attempt(adm, "alice", "pw-a", 78)[0] == 200


def test_disabled_flag_gives_the_regular_lock_for_everybody(adm, monkeypatch):
    monkeypatch.setattr(adm.la, "ADMIN_DELAY", False)
    fail_n(adm, "alice", N)
    assert not entry(adm, "alice").get("adm") and entry(adm, "alice")["until"] - time.time() > 800
