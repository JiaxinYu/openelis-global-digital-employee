"""Login audit + single active session (sidecar).  See conftest.py for the fakes."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time

import pytest

from conftest import API, TOKEN, Browser, FakeDE, FakeOE

PY = sys.executable
OLD_CF, NEW_CF = "198.51.100.10", "203.0.113.77"


def two_places(gw, user="alice", pw="pw-a"):
    a, b = Browser(gw, cf_ip=OLD_CF, ua="Mozilla/5.0 (Mac) Safari/605"), Browser(gw, cf_ip=NEW_CF, ua="Mozilla/5.0 (Win) Chrome/124")
    assert a.login(user, pw)[0] == 200 and a.auth()[0] == 200
    assert b.login(user, pw)[0] == 200
    gw.la.drain()
    return a, b


# ───────────── single session: the newest login wins ─────────────
def test_second_login_supersedes_first(gw):
    a, b = two_places(gw)
    st, reason = a.auth()                                     # old browser, any OE page / API
    assert (st, reason) == (401, "session_superseded")
    assert b.auth()[0] == 200                                 # new browser is fine
    st, hd, body = a.proxy()                                  # guard-proxy path: the sidecar itself writes the JSON
    j = json.loads(body)
    assert st == 401 and j["reason"] == "session_superseded" and "您的帳號已在其他地方登入" in j["message"] and "Your account was signed in elsewhere" in j["message"]
    assert j["message_zh"] == "您的帳號已在其他地方登入" and j["message_en"] == "Your account was signed in elsewhere"
    assert hd["x-acl-reason"] == "session_superseded"
    assert a.auth(API + "/rest/digital-employee/context")[1] == "session_superseded"     # DE widget requests use the same auth_request


def test_old_oe_session_is_really_ended_and_admin_alert_has_both_ips(gw):
    a, b = two_places(gw)
    assert a.sid not in FakeOE.sessions and b.sid in FakeOE.sessions          # kill_session ended the OE session of A only
    assert len(FakeDE.alerts) == 1
    al = FakeDE.alerts[0]
    assert (al["login"], al["old_ip"], al["new_ip"], al["kind"]) == ("alice", OLD_CF, NEW_CF, "session_superseded")
    assert al["ts"].endswith("Z") and "sid" not in json.dumps(al).lower() and a.sid not in json.dumps(al)       # no session text in the notification


def test_superseded_old_browser_can_log_in_again_and_logout_is_reachable(gw):
    a, b = two_places(gw)
    assert a.auth(API + "/Logout", "POST")[1] != "session_superseded"       # the stale browser may sign out ...
    assert a.login("alice", "pw-a")[0] == 200 and a.auth()[0] == 200          # ... and sign in again (ValidateLogin is exempt from the block)
    gw.la.drain()
    assert b.auth() == (401, "session_superseded")                           # and now B is the one superseded (newest login wins)


def test_same_session_relogin_is_not_elsewhere(gw):
    a = Browser(gw, cf_ip=OLD_CF)
    a.login("alice", "pw-a"); first = a.sid
    for _ in range(3):
        assert a.login("alice", "pw-a")[0] == 200                              # carries its own cookie (OE fixation replaces the session id)
    gw.la.drain()
    assert a.sid != first and a.auth()[0] == 200
    assert FakeDE.alerts == [] and gw.rows("SESSION_SUPERSEDED") == []
    assert [r["session_kind"] for r in gw.rows("LOGIN")] == ["new", "relogin", "relogin", "relogin"]


def test_four_different_accounts_do_not_affect_each_other(gw):
    users = [("alice", "pw-a"), ("bob", "pw-b"), ("carol", "pw-c"), ("dave", "pw-d")]
    bs = [Browser(gw, cf_ip="192.0.2.%d" % (i + 1)) for i in range(4)]
    errs = []
    def run(b, u):
        try: assert b.login(*u)[0] == 200
        except AssertionError as e: errs.append(e)
    ts = [threading.Thread(target=run, args=(b, u)) for b, u in zip(bs, users)]
    [t.start() for t in ts]; [t.join() for t in ts]
    gw.la.drain()
    assert not errs
    for _ in range(3):
        assert all(b.auth()[0] == 200 for b in bs)
    assert FakeDE.alerts == [] and len(FakeOE.sessions) == 4 and gw.rows("SESSION_SUPERSEDED") == []
    bs[0].login("erin", "pw-e")                                                # alice's browser signs in as ANOTHER account: bob/carol/dave untouched
    gw.la.drain()
    assert all(b.auth()[0] == 200 for b in bs[1:])


def test_account_key_is_case_insensitive(gw):
    """the registry key is the lower-cased login (same rule as the guardrails lookup): 'ALICE' and 'alice' are one account"""
    a = Browser(gw, cf_ip=OLD_CF); a.login("alice", "pw-a")
    FakeOE.users["ALICE"] = "pw-a"
    b = Browser(gw, cf_ip=NEW_CF); b.login("ALICE", "pw-a"); gw.la.drain()
    assert a.auth() == (401, "session_superseded") and b.auth()[0] == 200


def test_logout_clears_state_so_next_login_elsewhere_is_not_a_supersede(gw):
    a = Browser(gw, cf_ip=OLD_CF); a.login("alice", "pw-a"); assert a.logout()[0] == 200
    b = Browser(gw, cf_ip=NEW_CF); b.login("alice", "pw-a"); gw.la.drain()
    assert FakeDE.alerts == [] and b.auth()[0] == 200
    assert gw.rows("SESSION_SUPERSEDED") == []


def test_already_dead_old_session_creates_no_alert(gw):
    a = Browser(gw, cf_ip=OLD_CF); a.login("alice", "pw-a")
    FakeOE.sessions.pop(a.sid)                                                  # OE timed it out by itself
    b = Browser(gw, cf_ip=NEW_CF); b.login("alice", "pw-a"); gw.la.drain()
    assert FakeDE.alerts == [] and b.auth()[0] == 200
    assert len(gw.rows("SESSION_SUPERSEDED")) == 1                              # still audited (the registry did supersede it)


def test_idle_previous_session_is_not_superseded(gw):
    a = Browser(gw, cf_ip=OLD_CF); a.login("alice", "pw-a")
    gw.la._users["alice"]["last"] -= 3600
    b = Browser(gw, cf_ip=NEW_CF); b.login("alice", "pw-a"); gw.la.drain()
    assert gw.rows("SESSION_SUPERSEDED") == [] and FakeDE.alerts == []
    assert [r["session_kind"] for r in gw.rows("LOGIN")] == ["new", "previous_idle"]


def test_superseded_denials_are_audited_once_per_window(gw):
    a, b = two_places(gw)
    for _ in range(25): a.auth()
    deny = [r for r in gw.rows() if r.get("reason_code") == "session_superseded" and r.get("action") != "SESSION_SUPERSEDED"]
    assert len(deny) == 1 and deny[0]["who"]["login_name"] == "alice"


# ───────────── alert is fail-open ─────────────
def test_alert_failure_never_blocks_login_and_is_audited(gw, capsys):
    FakeDE.fail_alert[0] = True
    a, b = two_places(gw)
    assert b.auth()[0] == 200 and a.auth()[1] == "session_superseded"
    assert FakeDE.alerts == []
    assert any(r.get("action") == "SESSION_ALERT" and r["reason_code"] == "alert_failed" for r in gw.rows())
    assert "admin alert failed" in capsys.readouterr().err
    assert len(gw.rows("SESSION_SUPERSEDED")) == 1


def test_alert_not_configured_is_only_a_warning(gw, monkeypatch):
    monkeypatch.setattr(gw.app.guard_client, "URL", "")
    a, b = two_places(gw)
    assert b.auth()[0] == 200 and a.auth()[1] == "session_superseded"


# ───────────── login audit rows ─────────────
def test_success_failure_suspended_rows_carry_ip_ua_and_no_secrets(gw):
    FakeDE.state["bob"] = {"suspended": True, "suspended_until": "2026-12-09T20:00:00+00:00", "strike_count": 1, "remaining_seconds": 900}
    ok = Browser(gw, cf_ip=OLD_CF, ua="UA-ok/1.0")
    bad = Browser(gw, cf_ip=NEW_CF, ua="UA-bad/" + "x" * 500)
    sus = Browser(gw, cf_ip="192.0.2.99", ua="UA-sus/1.0")
    assert ok.login("alice", "pw-a")[0] == 200
    assert bad.login("alice", "WRONG-pw-secret")[0] == 401
    st, hd, body = sus.login("bob", "pw-b")
    assert st == 403 and json.loads(body)["reason"] == "guard_suspended"
    gw.la.drain()
    rows = {r["login_result"]: r for r in gw.rows("LOGIN")}
    assert set(rows) == {"success", "failure", "suspended"}
    s, f, u = rows["success"], rows["failure"], rows["suspended"]
    assert (s["result"], s["reason_code"], s["client_ip"], s["user_agent"], s["who"]["login_name"]) == ("ALLOW", "login_success", OLD_CF, "UA-ok/1.0", "alice")
    assert (f["result"], f["reason_code"], f["client_ip"], f["who"]["login_name"]) == ("DENY", "login_failed", NEW_CF, "alice") and len(f["user_agent"]) == 200
    assert (u["result"], u["reason_code"], u["client_ip"], u["user_agent"], u["who"]["login_name"]) == ("DENY", "guard_suspended", "192.0.2.99", "UA-sus/1.0", "bob")
    assert s["session_hash"] and len(s["session_hash"]) == 32 and s["session_hash"] != ok.sid and "session_hash" not in f
    blob = open(gw.jsonl, encoding="utf-8").read() + json.dumps(gw.db_rows)
    for secret in ("pw-a", "WRONG-pw-secret", "pw-b", ok.sid, "JSESSIONID", "csrf-"):
        assert secret not in blob, secret


def test_failure_with_http_200_body_is_still_a_failure(gw):
    FakeOE.fail_status[0] = 200                                                   # an OE that answers 200 + {"success": false} (no authenticated session)
    b = Browser(gw, cf_ip=OLD_CF); assert b.login("alice", "nope")[0] == 200
    gw.la.drain()
    assert [r["login_result"] for r in gw.rows("LOGIN")] == ["failure"] and gw.rows("SESSION_SUPERSEDED") == []


def test_unknown_login_name_is_recorded_as_attempted(gw):
    Browser(gw, cf_ip=OLD_CF).login("no\x01such'user", "x")
    r = gw.rows("LOGIN")[0]
    assert r["who"]["login_name"] == "nosuch'user" and r["login_result"] == "failure"


def test_db_rows_use_existing_schema_values(gw):
    two_places(gw); Browser(gw, cf_ip=OLD_CF).login("alice", "bad")
    for e in gw.db_rows:
        assert e["source"] == "GATEWAY" and e["result"] in ("ALLOW", "DENY", "ERROR") and e["purpose"] == "UNSPECIFIED" and e["legacy_hash"]
    acts = {e["action"] for e in gw.db_rows}
    assert {"LOGIN", "SESSION_SUPERSEDED"} <= acts
    sup = next(e for e in gw.db_rows if e["action"] == "SESSION_SUPERSEDED")
    assert sup["detail"]["old_ip"] == OLD_CF and sup["detail"]["new_ip"] == NEW_CF and sup["client_ip"] == NEW_CF


def test_hash_chain_jsonl_verifies_with_existing_tool(gw):
    two_places(gw); Browser(gw, cf_ip=OLD_CF).login("alice", "bad")
    tool = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "deploy", "access-control", "scripts", "verify_audit.py")
    r = subprocess.run([PY, tool, gw.jsonl], capture_output=True, text=True)
    assert r.returncode == 0 and "OK chain intact" in r.stdout
    lines = open(gw.jsonl, encoding="utf-8").read().splitlines()
    lines[1] = lines[1].replace("alice", "mallory")                              # tamper with a login row
    open(gw.jsonl, "w", encoding="utf-8").write("\n".join(lines) + "\n")
    assert subprocess.run([PY, tool, gw.jsonl], capture_output=True, text=True).returncode == 1


def test_hash_chain_in_oe_audit_database(gw, pg, monkeypatch):
    """real schema in a throw-away PostgreSQL; chain verified by audit_tool.py verify (python recomputation) and by the DB function audit.verify_chain()."""
    audit_db = sys.modules["audit_db"]
    monkeypatch.setattr(audit_db, "DSN", pg["gw"])
    monkeypatch.setattr(audit_db, "submit", _real_submit(audit_db))
    audit_db.start()
    a, b = two_places(gw); Browser(gw, cf_ip=OLD_CF).login("alice", "bad"); Browser(gw, cf_ip="192.0.2.5").login("zed", "bad")
    assert audit_db.flush(10)
    out = pg["psql"]("-d", "oe_audit", "-At", "-c", "select action||'|'||result||'|'||coalesce(login_name,'')||'|'||coalesce(client_ip,'')||'|'||(detail->>'login_result') from audit.events where action in ('LOGIN','SESSION_SUPERSEDED') order by seq").stdout.split("\n")
    assert "LOGIN|ALLOW|alice|%s|success" % NEW_CF in out and "SESSION_SUPERSEDED|DENY|alice|%s|superseded" % NEW_CF in out and "LOGIN|DENY|zed|192.0.2.5|failure" in out
    assert "t" in pg["psql"]("-d", "oe_audit", "-At", "-c", "select ok from audit.verify_chain()").stdout                       # DB-side function
    tool = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "deploy", "access-control", "sidecar", "tools", "audit_tool.py")
    r = subprocess.run([PY, tool, "verify", "--dsn-env", "AUDIT_DSN", "--json"], capture_output=True, text=True, env=dict(os.environ, AUDIT_DSN=pg["reader"]))
    assert r.returncode == 0 and json.loads(r.stdout)["ok"] is True, r.stdout + r.stderr


def _real_submit(audit_db):
    import queue
    def submit(ev):
        audit_db._q.put_nowait(ev); audit_db.stats["queued"] += 1
    return submit


# ───────────── real client IP trust model ─────────────
@pytest.mark.parametrize("peer,hdrs,expect", [
    ("172.20.9.7", {"CF-Connecting-IP": "203.0.113.5"}, "203.0.113.5"),                                   # trusted docker peer: Cloudflare header wins
    ("172.20.9.7", {"CF-Connecting-IP": "203.0.113.5", "X-Forwarded-For": "1.1.1.1"}, "203.0.113.5"),
    ("172.20.9.7", {"X-Forwarded-For": "198.51.100.9, 172.20.9.3"}, "198.51.100.9"),                       # XFF: first non-trusted from the right
    ("172.20.9.7", {"X-Forwarded-For": "6.6.6.6, 198.51.100.9, 172.20.9.3"}, "198.51.100.9"),             # client-prepended junk on the left is not believed
    ("127.0.0.1", {"CF-Connecting-IP": "203.0.113.5"}, "203.0.113.5"),                                     # loopback (box, local test) is trusted
    ("172.20.9.7", {}, "172.20.9.7"),                                                                       # no forwarding headers: the peer
    ("172.20.9.7", {"X-Forwarded-For": "10.1.1.1, 192.168.1.1"}, "10.1.1.1"),                              # all internal: leftmost
    ("172.20.9.7", {"CF-Connecting-IP": "not-an-ip", "X-Forwarded-For": "198.51.100.9"}, "198.51.100.9"),  # garbage header ignored
    ("198.51.100.200", {"CF-Connecting-IP": "203.0.113.5", "X-Forwarded-For": "203.0.113.6"}, "198.51.100.200"),   # UNtrusted peer: forged headers ignored
    ("2001:db8::5", {"CF-Connecting-IP": "203.0.113.5"}, "2001:db8::5"),
    ("::1", {"CF-Connecting-IP": "2001:db8::9"}, "2001:db8::9"),
])
def test_client_ip_trust_rules(gw, peer, hdrs, expect):
    h = gw.app.Headers({"X-Real-IP": peer, **hdrs})
    assert gw.la.client_ip(h) == expect


def test_trusted_proxies_is_configurable_and_peer_from_socket_when_header_missing(gw, monkeypatch):
    monkeypatch.setattr(gw.la, "TRUSTED", gw.la._nets("203.0.113.0/24"))
    assert gw.la.client_ip(gw.app.Headers({"X-Real-IP": "172.20.9.7", "CF-Connecting-IP": "8.8.8.8"})) == "172.20.9.7"           # docker range no longer trusted
    assert gw.la.client_ip(gw.app.Headers({"X-Real-IP": "203.0.113.2", "CF-Connecting-IP": "8.8.8.8"})) == "8.8.8.8"
    assert gw.la.client_ip(gw.app.Headers({"CF-Connecting-IP": "8.8.8.8"}), "203.0.113.2") == "8.8.8.8"


def test_forged_headers_from_untrusted_peer_end_up_in_audit_as_the_peer(gw):
    b = Browser(gw, peer="198.51.100.200", cf_ip="203.0.113.5", xff="203.0.113.6")
    b.login("alice", "pw-a"); gw.la.drain()
    r = gw.rows("LOGIN")[0]
    assert r["client_ip"] == "198.51.100.200" and r["peer_ip"] == "198.51.100.200"
    st, _ = b.auth(API + "/rest/patient-search-results?lastName=")            # an ordinary DENY row also gets the real IP now
    rows = [x for x in gw.rows() if x.get("path", "").endswith("patient-search-results")]
    assert all(x["client_ip"] == "198.51.100.200" for x in rows)


def test_existing_audit_events_use_real_ip_from_trusted_proxy(gw):
    b = Browser(gw, cf_ip=NEW_CF); b.login("alice", "pw-a")
    b.auth(API + "/rest/patient-search-results?lastName=")
    rows = [x for x in gw.rows() if x.get("path", "").endswith("patient-search-results")]
    assert rows and all(x["client_ip"] == NEW_CF for x in rows)


# ───────────── restart / persistence / flags ─────────────
def test_state_is_hashes_only_and_survives_restart(gw):
    a, b = two_places(gw)
    sf = os.path.join(gw.tmp, "audit", ".login_sessions_v1.json")
    doc = open(sf).read()
    assert a.sid not in doc and b.sid not in doc and "alice" in doc and oct(os.stat(sf).st_mode & 0o777) == "0o600"
    gw.la.reset_for_tests(); assert a.auth()[1] != "session_superseded"            # memory gone ...
    gw.la.load()                                                                   # ... the restarted sidecar reloads the file
    assert a.auth()[1] == "session_superseded"
    assert b.login("alice", "pw-a")[0] == 200                                      # B (relogin: its cookie equals the registered session)
    gw.la.drain(); assert FakeDE.alerts[1:] == []


def test_flag_single_session_off_is_v161_behaviour(gw, monkeypatch):
    monkeypatch.setattr(gw.la, "SINGLE_SESSION", False)
    a, b = two_places(gw)
    assert a.auth()[0] == 200 and b.auth()[0] == 200                                # both sessions live
    assert a.sid in FakeOE.sessions and FakeDE.alerts == []
    assert [r["login_result"] for r in gw.rows("LOGIN")] == ["success", "success"]  # still audited
    assert gw.rows("SESSION_SUPERSEDED") == []


def test_flag_login_audit_off_writes_no_login_rows_and_keeps_old_client_ip(gw, monkeypatch):
    monkeypatch.setattr(gw.la, "LOGIN_AUDIT", False)
    a, b = two_places(gw)
    assert a.auth()[1] == "session_superseded"                                       # single session is independent of the audit flag
    assert gw.rows("LOGIN") == [] and gw.rows("SESSION_SUPERSEDED") == []
    ev = gw.app.audit_event(gw.app.Decision(False, 403, "x"), "GET", API + "/rest/menu", {"X-Forwarded-For": "203.0.113.5, 10.0.0.1", "X-Real-IP": "10.0.0.2", "CF-Connecting-IP": "9.9.9.9"}, "DENY", "x")
    assert ev["client_ip"] == "203.0.113.5"                                          # v1.6.1 value


def test_both_flags_off_is_a_noop(gw, monkeypatch):
    monkeypatch.setattr(gw.la, "LOGIN_AUDIT", False); monkeypatch.setattr(gw.la, "SINGLE_SESSION", False)
    a, b = two_places(gw)
    assert a.auth()[0] == 200 and gw.rows("LOGIN") == [] and not os.path.exists(os.path.join(gw.tmp, "audit", ".login_sessions_v1.json"))


# ───────────── v1.6.1 invariants ─────────────
def test_cookie_jar_policy_is_still_nocookies(gw):
    import httpx
    la = gw.la
    for client in (gw.app.oe, gw.app.guard_client._http, la._client()):
        c2 = httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, headers={"Set-Cookie": "JSESSIONID=zzz; Path=/"})))
        c2.cookies.jar.set_policy(client.cookies.jar._policy)
        c2.get("http://x.invalid/a"); assert list(c2.cookies.jar) == []


def test_suspension_still_blocks_every_request_except_logout(gw):
    a = Browser(gw, cf_ip=OLD_CF); a.login("alice", "pw-a")
    FakeDE.state["alice"] = {"suspended": True, "suspended_until": "2026-12-09T20:00:00+00:00", "strike_count": 1, "remaining_seconds": 900}
    gw.app.guard_client.clear_cache()
    assert a.auth() == (403, "guard_suspended")
    assert a.auth(API + "/Logout", "POST")[0] == 200
    gw.app.guard_client.clear_cache()
    st, hd, body = Browser(gw, cf_ip=NEW_CF).login("alice", "pw-a")
    assert st == 403 and json.loads(body)["reason"] == "guard_suspended"


def test_suspended_wins_over_superseded_ordering_is_defined(gw):
    """a superseded session that belongs to a suspended account: 401 session_superseded (the stale session is simply not valid any more); the NEW session gets 403 guard_suspended."""
    a, b = two_places(gw)
    FakeDE.state["alice"] = {"suspended": True, "suspended_until": "x", "strike_count": 1}
    gw.app.guard_client.clear_cache()
    assert a.auth()[1] == "session_superseded" and b.auth() == (403, "guard_suspended")


def test_hook_failure_never_blocks_login(gw, monkeypatch, capsys):
    monkeypatch.setattr(gw.la, "_register", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    b = Browser(gw, cf_ip=OLD_CF); assert b.login("alice", "pw-a")[0] == 200 and b.sid
    assert "after_login failed" in capsys.readouterr().err


def test_memory_is_bounded(gw, monkeypatch):
    monkeypatch.setattr(gw.la, "MAX_ENTRIES", 50)
    for i in range(80):
        gw.la._users["u%d" % i] = {"sid": "s%d" % i, "ip": "", "ts": time.time() + i, "last": 0, "login": "u%d" % i}
        gw.la._sup["h%d" % i] = {"login": "u", "ts": time.time() + i}
        gw.la._raw["r%d" % i] = "x"
    gw.la._prune(time.time())
    assert len(gw.la._users) <= 50 and len(gw.la._sup) <= 50 and len(gw.la._raw) <= 50


# ───────────── state persistence race (v1.0.3) ─────────────
def test_concurrent_persist_never_collides_on_the_tmp_file(gw, monkeypatch, capsys):
    """box log: 'state file not written: FileNotFoundError' - two request threads shared one tmp name (pid only) and the second os.replace found it gone."""
    la = gw.la
    real_replace = os.replace
    monkeypatch.setattr(os, "replace", lambda a, b: (time.sleep(0.01), real_replace(a, b))[1])      # widen the window: every writer sits between write and rename
    two_places(gw)
    capsys.readouterr()
    errs = []
    def work():
        try:
            for _ in range(8): la._persist()
        except BaseException as e:      # noqa: BLE001
            errs.append(e)
    ts = [threading.Thread(target=work) for _ in range(12)]
    [t.start() for t in ts]; [t.join() for t in ts]
    out = capsys.readouterr()
    assert not errs and "state file not written" not in out.err + out.out
    sf = os.path.join(gw.tmp, "audit", ".login_sessions_v1.json")
    assert json.load(open(sf))["users"]["alice"]["sid"]                                   # complete, parsable
    assert [f for f in os.listdir(os.path.dirname(sf)) if ".tmp" in f] == []              # no tmp leftovers
    assert la._dirty is False


def test_failed_persist_keeps_state_dirty_and_is_retried(gw, monkeypatch):
    la = gw.la
    a, b = two_places(gw)
    sf = os.path.join(gw.tmp, "audit", ".login_sessions_v1.json")
    real_replace = os.replace
    def boom(*x): raise OSError("disk full")
    monkeypatch.setattr(os, "replace", boom)
    la._persist()
    assert la._dirty is True and [f for f in os.listdir(os.path.dirname(sf)) if ".tmp" in f] == []     # state not dropped, tmp cleaned up
    monkeypatch.setattr(os, "replace", real_replace)
    la._last_try[0] = 0.0
    la.touch("JSESSIONID=" + b.sid, "alice", "/x", True)   # any authenticated request retries
    assert la._dirty is False and json.load(open(sf))["users"]["alice"]
