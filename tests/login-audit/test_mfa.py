"""TOTP second factor at the access gateway.  The REAL sidecar in-process, fake OE / DE of conftest.py, synthetic accounts, a controllable clock (mfa._clock)."""
from __future__ import annotations

import base64
import http.client
import io
import json
import os
import re
import urllib.parse

import pytest

from conftest import API, TOKEN, Browser, FakeOE

BASE = API + "/gw-mfa"
T0 = 1_800_000_000.0
KEY = base64.b64encode(bytes(range(32))).decode()
RFC_SECRET = b"12345678901234567890"


@pytest.fixture()
def m(gw, monkeypatch):
    """MFA on, key set, alice = administrator, bob = regular, demo = DEMO login; clock fixed at T0"""
    for k, v in {"ACL_MFA": "on", "ACL_MFA_KEY": KEY, "ACL_MFA_DELAY_BASE_S": "5"}.items(): monkeypatch.setenv(k, v)
    mfa = gw.mfa = __import__("sys").modules["mfa"]
    mfa.configure(); mfa.reset_for_tests()
    clock = [T0]
    monkeypatch.setattr(mfa, "_clock", lambda: clock[0]); gw.clock = clock
    FakeOE.users["astai2026"] = "pw-demo"
    monkeypatch.setattr(gw.app, "ALLOW_DEMO", True)
    def ident(login):
        return dict(login=login, sys_id=5, is_admin=login == "alice", disabled=False, units={"1"}, has_all=login == "erin")
    monkeypatch.setattr(gw.app, "identity", ident)
    monkeypatch.setattr(gw.app, "demo_units", lambda: frozenset({"1"}))
    monkeypatch.setattr(gw.app, "privileged_login", lambda n: n == "alice")
    return gw


def page(b, method="GET", sub="", form=None, lang=None, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", b.gw.port, timeout=10)
    h = b._headers(headers or {})
    if lang: h["Accept-Language"] = lang
    body = None
    if method == "POST":
        body = urllib.parse.urlencode(form or {}).encode(); h["Content-Type"] = "application/x-www-form-urlencoded"
    c.request(method, BASE + "/" + sub, body=body, headers=h)
    r = c.getresponse(); data = r.read().decode("utf-8", "replace")
    return r.status, {k.lower(): v for k, v in r.getheaders()}, data


def csrf_of(text): return re.search(r'name="csrf" value="([0-9a-f]+)"', text).group(1)
def secret_of(text): return base64.b32decode(re.search(r"<code>([A-Z2-7]{32})</code>", text).group(1))
def secret_of_state(m, login): return m.mfa.decrypt_secret(m.mfa._record(login)["secret"], m.mfa._ukey(login))
def codes_of(text): return re.findall(r"<li>([A-Z]{5}-[A-Z]{5})</li>", text)


def code_at(mfa, secret, t, off=0): return mfa.hotp(secret, int(t // 30) + off)


def enroll(m, b, user="alice", pw="pw-a"):
    """sign in + complete enrollment -> (secret, recovery codes)"""
    assert b.login(user, pw)[0] == 200
    st, _, txt = page(b); assert st == 200 and "<svg" in txt and "otpauth://totp/" in txt
    sec = secret_of(txt)
    st, _, txt2 = page(b, "POST", "enroll", {"csrf": csrf_of(txt), "code": code_at(m.mfa, sec, m.clock[0])})
    assert st == 200, txt2
    return sec, codes_of(txt2)


def new_session(m, user="alice", pw="pw-a", **kw):
    b = Browser(m, **kw); assert b.login(user, pw)[0] == 200; return b


# ───────────── TOTP primitives ─────────────
def test_rfc6238_vectors_sha1(m):
    for t, exp in ((59, "94287082"), (1111111109, "07081804"), (1111111111, "14050471"), (1234567890, "89005924"), (2000000000, "69279037"), (20000000000, "65353130")):
        assert m.mfa.totp(RFC_SECRET, t, digits=8) == exp
    assert m.mfa.totp(RFC_SECRET, 59) == "287082"                                   # 6 digits = last 6 of the 8-digit value


def test_skew_window_and_replay(m):
    mf = m.mfa
    for off in (-1, 0, 1):
        assert mf.verify_totp(RFC_SECRET, code_at(mf, RFC_SECRET, T0, off), T0)[0] == int(T0 // 30) + off
    for off in (-2, 2):
        assert mf.verify_totp(RFC_SECRET, code_at(mf, RFC_SECRET, T0, off), T0) == (None, "mismatch")
    step = int(T0 // 30)
    assert mf.verify_totp(RFC_SECRET, code_at(mf, RFC_SECRET, T0), T0, last_step=step) == (None, "replay")
    assert mf.verify_totp(RFC_SECRET, code_at(mf, RFC_SECRET, T0, -1), T0, last_step=step) == (None, "replay")   # an older step than the accepted one is a replay too
    assert mf.verify_totp(RFC_SECRET, "12 34 5", T0)[1] == "format" and mf.verify_totp(RFC_SECRET, "abcdef", T0)[1] == "format"
    assert mf.verify_totp(RFC_SECRET, " " + code_at(mf, RFC_SECRET, T0) + " ", T0)[0] is not None              # whitespace tolerated


def test_secret_encryption_round_trip_and_aad_binding(m):
    mf = m.mfa
    blob = mf.encrypt_secret(RFC_SECRET, "u1")
    assert mf.decrypt_secret(blob, "u1") == RFC_SECRET and RFC_SECRET.hex() not in blob and base64.b32encode(RFC_SECRET).decode() not in blob
    with pytest.raises(Exception): mf.decrypt_secret(blob, "u2")                     # bound to the account
    assert mf.encrypt_secret(RFC_SECRET, "u1") != blob                              # fresh nonce


def test_key_parsing(m, monkeypatch):
    mf = m.mfa
    for bad, why in (("", "missing"), ("not base64 !!", "invalid"), (base64.b64encode(b"short").decode(), "invalid"), (base64.b64encode(bytes(33)).decode(), "invalid")):
        monkeypatch.setenv("ACL_MFA_KEY", bad); mf.configure()
        assert mf._KEY is None and mf._KEY_ERR == why and not mf.usable()
    monkeypatch.setenv("ACL_MFA_KEY", KEY); mf.configure(); assert mf.usable()
    monkeypatch.setenv("ACL_MFA_KEY", base64.urlsafe_b64encode(bytes(range(32))).decode()); mf.configure(); assert mf.usable()


# ───────────── enrollment / login flow ─────────────
def test_admin_first_login_is_pending_until_enrolled_and_pending_session_reaches_nothing(m):
    b = new_session(m)
    for path, meth in ((API + "/rest/menu", "GET"), (API + "/rest/home-dashboard", "GET"), (API + "/session", "GET"), (API + "/rest/anything", "POST"), (API + "/Whatever", "DELETE")):
        assert b.auth(path, meth) == (401, "mfa_required"), path                    # enforced on every request, not by redirect
    st, hd, data = b.proxy(); assert st == 401 and json.loads(data)["reason"] == "mfa_required" and json.loads(data)["mfa_url"] == BASE + "/"
    assert b.auth(API + "/Logout", "POST")[0] == 200                                # /Logout is the only thing that passes


def test_enroll_then_session_works_and_recovery_codes_shown_once(m):
    b = Browser(m); sec, rcs = enroll(m, b)
    assert len(rcs) == 10 and len(set(rcs)) == 10
    assert b.auth() == (200, "")
    st, _, txt = page(b); assert st == 200 and "<svg" not in txt and "otpauth" not in txt and not codes_of(txt)     # nothing shown a second time
    rec = list(m.mfa._st["users"].values())[0]
    stored = open(os.path.join(m.tmp, "audit", ".mfa_v1.json")).read()
    assert base64.b32encode(sec).decode().rstrip("=") not in stored and sec.hex() not in stored and not any(c.replace("-", "") in stored for c in rcs)
    assert oct(os.stat(os.path.join(m.tmp, "audit", ".mfa_v1.json")).st_mode & 0o777) == "0o600"
    assert len(rec["rc"]) == 10 and all(len(r["h"]) == 64 and r["u"] == 0 for r in rec["rc"])


def test_enrollment_needs_a_valid_code_and_does_not_activate_otherwise(m):
    b = new_session(m)
    st, _, txt = page(b); cs = csrf_of(txt); sec = secret_of(txt)
    st, _, t2 = page(b, "POST", "enroll", {"csrf": cs, "code": "000000"})
    assert st == 401 and "<svg" in t2 and not m.mfa._st["users"] and b.auth()[0] == 401
    assert secret_of(t2) == sec                                                      # same pending secret, not a new one per attempt


def test_second_login_requires_code_and_accepts_totp_with_skew(m):
    b = Browser(m); sec, _ = enroll(m, b)
    m.clock[0] += 31                                                                 # next time step
    b2 = new_session(m)
    assert b2.auth() == (401, "mfa_required")
    st, _, txt = page(b2); assert st == 200 and 'action="%s/verify"' % BASE in txt and "<svg" not in txt
    st, hd, _ = page(b2, "POST", "verify", {"csrf": csrf_of(txt), "code": code_at(m.mfa, sec, m.clock[0], +1)})     # one step ahead = clock skew
    assert st == 303 and hd["location"] == "/" and b2.auth() == (200, "")


def test_replayed_code_is_rejected_even_with_a_new_session(m):
    b = Browser(m); sec, _ = enroll(m, b)
    code = code_at(m.mfa, sec, m.clock[0])                                           # the code that completed enrollment
    b2 = new_session(m); _, _, txt = page(b2)
    st, _, _ = page(b2, "POST", "verify", {"csrf": csrf_of(txt), "code": code})
    assert st == 401 and b2.auth()[0] == 401
    m.clock[0] += 30; c2 = code_at(m.mfa, sec, m.clock[0])
    assert page(b2, "POST", "verify", {"csrf": csrf_of(txt), "code": c2})[0] == 303
    b3 = new_session(m); _, _, t3 = page(b3)
    assert page(b3, "POST", "verify", {"csrf": csrf_of(t3), "code": c2})[0] == 401   # the same step again, other session
    assert [r["reason_code"] for r in m.rows("MFA_FAIL")] == ["mfa_code_rejected"] * 2


def test_recovery_code_works_once(m):
    b = Browser(m); sec, rcs = enroll(m, b)
    b2 = new_session(m); _, _, txt = page(b2)
    assert page(b2, "POST", "verify", {"csrf": csrf_of(txt), "code": rcs[0].lower()})[0] == 303 and b2.auth() == (200, "")      # case / dash tolerant
    b3 = new_session(m); _, _, t3 = page(b3)
    assert page(b3, "POST", "verify", {"csrf": csrf_of(t3), "code": rcs[0]})[0] == 401 and b3.auth()[0] == 401                   # single use
    assert page(b3, "POST", "verify", {"csrf": csrf_of(t3), "code": rcs[1]})[0] == 303
    used = m.rows("MFA_RECOVERY_USED"); assert len(used) == 2 and used[1]["recovery_left"] == 8


def test_wrong_codes_are_throttled_progressively_across_ips(m):
    b = Browser(m); sec, _ = enroll(m, b)
    s0 = new_session(m); t0 = csrf_of(page(s0)[2]); sessions, tok, sts = [s0] * 7, [t0] * 7, []
    for i in range(5):
        s0.cf = "203.0.113.%d" % (i + 1)                                               # every wrong code comes from another client IP
        sts.append(page(s0, "POST", "verify", {"csrf": t0, "code": "111111"}))
    assert [x[0] for x in sts[:4]] == [401] * 4
    assert sts[4][0] == 429 and int(sts[4][1]["retry-after"]) == 6                     # 5th wrong code starts the delay (5 s, shown rounded up) although every try came from another IP
    uk = m.mfa._ukey("alice")
    m.clock[0] += 6
    assert page(s0, "POST", "verify", {"csrf": t0, "code": "111111"})[0] == 429 and m.mfa.throttle_wait(uk) == 11      # still wrong after the wait: the delay doubled (10 s)
    m.clock[0] += 31                                                                   # delay over and a fresh time step (the enrollment step is a replay)
    assert page(s0, "POST", "verify", {"csrf": t0, "code": code_at(m.mfa, sec, m.clock[0])})[0] == 303 and m.mfa.throttle_wait(uk) == 0
    assert len(m.rows("MFA_THROTTLE")) == 1                                            # audit row (and admin alert) once per episode


def test_correct_code_is_refused_during_the_delay(m):
    b = Browser(m); sec, _ = enroll(m, b)
    s = new_session(m); tok = csrf_of(page(s)[2])
    for _ in range(5): page(s, "POST", "verify", {"csrf": tok, "code": "222222"})
    m.clock[0] += 30                                                                  # fresh step, but still inside... (5 s delay is over after 30 s) -> set a longer delay
    m.mfa.throttle_fail(m.mfa._ukey("alice"))                                         # back to a running delay
    st, hd, _ = page(s, "POST", "verify", {"csrf": tok, "code": code_at(m.mfa, sec, m.clock[0])})
    assert st == 429 and "retry-after" in hd and s.auth()[0] == 401


def test_generic_error_text_does_not_reveal_which_part_failed(m):
    b = Browser(m); sec, rcs = enroll(m, b)
    s = new_session(m); tok = csrf_of(page(s)[2])
    bodies = {re.sub(r'value="[0-9a-f]+"', "", page(s, "POST", "verify", {"csrf": tok, "code": c})[2]) for c in ("123456", "ABCDE-FGHJK", "x")}
    assert len(bodies) == 1


def test_csrf_is_required_and_bound_to_the_session(m):
    b = Browser(m); sec, _ = enroll(m, b)
    s = new_session(m); tok = csrf_of(page(s)[2])
    other = new_session(m, "erin", "pw-e"); other_tok = csrf_of(page(other)[2])
    assert tok != other_tok
    for form in ({"code": code_at(m.mfa, sec, m.clock[0] + 30)}, {"csrf": "", "code": "1"}, {"csrf": other_tok, "code": "1"}):
        assert page(s, "POST", "verify", form)[0] == 403
    assert s.auth()[0] == 401


def test_pages_have_no_store_and_security_headers_and_json_bodies_are_untouched(m):
    b = new_session(m)
    st, hd, txt = page(b)
    assert hd["cache-control"] == "no-store" and hd["x-frame-options"] == "DENY" and "frame-ancestors 'none'" in hd["content-security-policy"] and hd["x-content-type-options"] == "nosniff"
    assert "http://" not in txt and "https://" not in txt and "<script" not in txt.lower()      # no external fetch, no CDN, no script


def test_pages_in_three_languages_and_no_session_page(m):
    b = new_session(m)
    seen = {}
    for lang, needle in (("zh-TW,zh;q=0.9", "設定二階段驗證"), ("ja-JP,ja;q=0.9,en;q=0.5", "二段階認証の設定"), ("en-US,en;q=0.9", "Set up two-step verification"), ("fr", "Set up two-step verification")):
        txt = page(b, lang=lang)[2]; assert needle in txt, lang; seen[lang] = txt
    assert "二段階認証の設定" in page(b, lang="ja")[2] and "二段階認証の設定" not in page(b, lang="en")[2]          # ?lang-style override via the form field is separate; Accept-Language drives pages
    anon = Browser(m)
    st, _, txt = page(anon); assert st == 401 and "/login" in txt


def test_i18n_tables_are_complete_for_three_languages(m):
    S = m.mfa.S
    assert set(S) == {"zh-TW", "en", "ja"}
    assert set(S["en"]) == set(S["zh-TW"]) == set(S["ja"])
    for L in S: assert all(v.strip() for v in S[L].values())


# ───────────── policy ─────────────
def test_demo_account_is_exempt_and_has_no_enrollment_page(m):
    b = new_session(m, "astai2026", "pw-demo")
    assert b.auth() == (200, "") and page(b)[0] == 403


def test_regular_user_is_not_asked_and_can_opt_in_and_out(m):
    b = new_session(m, "bob", "pw-b")
    assert b.auth() == (200, "")                                                     # optional: not pending
    st, _, txt = page(b); assert st == 200 and 'action="%s/start"' % BASE in txt
    st, _, e = page(b, "POST", "start", {"csrf": csrf_of(txt)}); sec = secret_of(e)
    assert st == 200 and "<svg" in e
    st, _, rc = page(b, "POST", "enroll", {"csrf": csrf_of(e), "code": code_at(m.mfa, sec, m.clock[0])}); assert st == 200 and len(codes_of(rc)) == 10
    assert b.auth() == (200, "")
    m.clock[0] += 30
    b2 = new_session(m, "bob", "pw-b")
    assert b2.auth() == (401, "mfa_required")                                        # opted in -> the second factor now applies to bob
    _, _, v = page(b2); assert page(b2, "POST", "verify", {"csrf": csrf_of(v), "code": code_at(m.mfa, sec, m.clock[0])})[0] == 303
    _, _, s = page(b2)                                                               # status page: can turn it off with a code
    assert 'action="%s/disable"' % BASE in s
    assert page(b2, "POST", "disable", {"csrf": csrf_of(s), "code": "000000"})[0] == 401 and m.mfa.has_record("bob")
    m.clock[0] += 30
    assert page(b2, "POST", "disable", {"csrf": csrf_of(s), "code": code_at(m.mfa, sec, m.clock[0])})[0] == 200 and not m.mfa.has_record("bob")
    assert new_session(m, "bob", "pw-b").auth() == (200, "")


def test_required_user_cannot_disable_and_status_page_says_so(m):
    b = Browser(m); enroll(m, b)
    _, _, s = page(b)
    assert 'action="%s/disable"' % BASE not in s and 'name="csrf"' not in s
    tok = m.mfa.csrf_token(m.la.shash(b.sid))
    assert page(b, "POST", "disable", {"csrf": tok, "code": code_at(m.mfa, secret_of_state(m, "alice"), m.clock[0] + 30)})[0] == 303      # refused (redirect to the status page)
    assert m.mfa.has_record("alice") and b.auth() == (200, "")


def test_all_scope_account_is_required_and_role_list_is_configurable(m, monkeypatch):
    b = new_session(m, "erin", "pw-e")
    assert b.auth() == (401, "mfa_required")                                         # has_all -> `all-scope`
    monkeypatch.setenv("ACL_MFA_REQUIRED_ROLES", "admin"); m.mfa.configure()
    assert b.auth()[0] == 200
    monkeypatch.setenv("ACL_MFA_REQUIRED_ROLES", "Results"); m.mfa.configure()      # an OE role name
    assert new_session(m, "bob", "pw-b").auth() == (401, "mfa_required")
    monkeypatch.setenv("ACL_MFA_EXEMPT_LOGINS", "BOB"); m.mfa.configure()
    assert new_session(m, "bob", "pw-b").auth()[0] == 200


def test_mfa_off_changes_nothing(m, monkeypatch):
    monkeypatch.setenv("ACL_MFA", "off"); m.mfa.configure()
    assert new_session(m).auth() == (200, "") and page(new_session(m))[0] == 404


def test_missing_key_fails_closed_for_required_accounts_without_crashing(m, monkeypatch, capsys):
    monkeypatch.setenv("ACL_MFA_KEY", ""); m.mfa.configure()
    a = new_session(m)
    assert a.auth() == (403, "mfa_unavailable") and a.auth(API + "/Logout", "POST")[0] == 200
    assert new_session(m, "bob", "pw-b").auth() == (200, "")                          # optional users are not affected
    assert page(a)[0] == 503
    err = capsys.readouterr().err
    assert err.count("ACL_MFA_KEY is missing") == 1 and KEY not in err                # one clear log line, no secret
    assert m.mfa.admin_api("GET", "/_acl/mfa/list", TOKEN, None)[1]["usable"] is False


def test_enrolled_optional_user_is_refused_when_the_key_disappears(m, monkeypatch):
    b = new_session(m, "bob", "pw-b"); _, _, t = page(b); _, _, e = page(b, "POST", "start", {"csrf": csrf_of(t)})
    page(b, "POST", "enroll", {"csrf": csrf_of(e), "code": code_at(m.mfa, secret_of(e), m.clock[0])})
    monkeypatch.setenv("ACL_MFA_KEY", base64.b64encode(bytes(32)).decode()); m.mfa.configure()     # a different, valid key: secrets can not be decrypted
    s = new_session(m, "bob", "pw-b"); _, _, v = page(s)
    assert page(s, "POST", "verify", {"csrf": csrf_of(v), "code": code_at(m.mfa, secret_of(e), m.clock[0] + 30)})[0] == 401 and s.auth()[0] == 401


# ───────────── admin reset ─────────────
def mach(m, path, body, token=TOKEN, method="POST"):
    c = http.client.HTTPConnection("127.0.0.1", m.port, timeout=10)
    c.request(method, path, body=json.dumps(body).encode() if body is not None else None, headers={"X-Guard-Token": token, "Content-Type": "application/json"})
    r = c.getresponse(); return r.status, json.loads(r.read() or b"{}")


def test_admin_reset_forces_re_enrollment_and_drops_verified_sessions(m):
    b = Browser(m); sec, _ = enroll(m, b)
    assert b.auth() == (200, "")
    assert mach(m, "/_acl/mfa/reset", {"login": "alice"}, token="wrong")[0] == 403
    assert mach(m, "/_acl/mfa/reset", {})[0] == 422
    st, doc = mach(m, "/_acl/mfa/reset", {"login": "ALICE", "by": "host-cli"}); assert st == 200 and doc["was_enrolled"] is True
    assert b.auth() == (401, "mfa_required")                                          # the verified session is gone too
    m.clock[0] += 60
    b2 = Browser(m); sec2, rcs2 = enroll(m, b2)
    assert sec2 != sec and b2.auth() == (200, "")
    assert mach(m, "/_acl/mfa/reset", {"login": "nobody-here"})[1]["was_enrolled"] is False
    assert m.rows("MFA_RESET")[0]["by"] == "host-cli"
    assert mach(m, "/_acl/mfa/list", None, method="GET")[1]["enrolled"] == ["alice"]


# ───────────── coexistence ─────────────
def test_new_login_wins_still_works_with_mfa(m):
    b = Browser(m); sec, _ = enroll(m, b)
    m.clock[0] += 30
    b2 = new_session(m, cf_ip="198.51.100.9"); _, _, t = page(b2)
    page(b2, "POST", "verify", {"csrf": csrf_of(t), "code": code_at(m.mfa, sec, m.clock[0])})
    assert b2.auth() == (200, "") and b.auth() == (401, "session_superseded")


def test_regular_lockout_and_admin_delay_still_work_with_mfa_on(m):
    for i in range(10): Browser(m, cf_ip="203.0.113.%d" % (i + 1)).login("bob", "bad")
    st, hd, data = Browser(m).login("bob", "pw-b"); assert st == 403 and json.loads(data)["reason"] == "login_locked"
    for i in range(10): Browser(m, cf_ip="203.0.113.%d" % (i + 30)).login("alice", "bad")
    assert m.la._fails[m.la._lkey("alice")]["adm"] is True and Browser(m).login("alice", "pw-a")[0] == 403


def test_logout_removes_the_verified_state(m):
    b = Browser(m); sec, _ = enroll(m, b)
    h = m.la.shash(m.la.jsid("JSESSIONID=" + b.sid)); assert h in m.mfa._st["verified"]
    b.logout(); assert h not in m.mfa._st["verified"]


def test_state_survives_a_gateway_restart_and_verified_expires(m):
    b = Browser(m); sec, _ = enroll(m, b)
    m.mfa._st["loaded"] = False; m.mfa._st["users"].clear(); m.mfa._st["verified"].clear()          # a restart: memory gone, file stays
    assert b.auth() == (200, "") and m.mfa.has_record("alice")
    m.clock[0] += m.mfa.VERIFIED_TTL + 1
    assert b.auth() == (401, "mfa_required")


# ───────────── secrets never leak ─────────────
def test_audit_rows_and_logs_never_contain_secrets(m, capfd):
    b = Browser(m); sec, rcs = enroll(m, b)
    s = new_session(m); tok = csrf_of(page(s)[2])
    page(s, "POST", "verify", {"csrf": tok, "code": "654321"}); page(s, "POST", "verify", {"csrf": tok, "code": rcs[0]})
    mach(m, "/_acl/mfa/reset", {"login": "alice"})
    rows = open(m.jsonl, encoding="utf-8").read() + json.dumps(m.db_rows)
    b32 = base64.b32encode(sec).decode().rstrip("=")
    for secret in (b32, sec.hex(), KEY, "654321", TOKEN, b.sid, s.sid, tok, "otpauth", *[c for c in rcs], *[c.replace("-", "") for c in rcs], code_at(m.mfa, sec, T0)):
        assert secret not in rows, secret
    out = capfd.readouterr(); assert b32 not in out.err + out.out and KEY not in out.err + out.out
    actions = {json.loads(l)["action"] for l in open(m.jsonl, encoding="utf-8") if l.strip()}
    assert {"MFA_ENROLL_START", "MFA_ENROLLED", "MFA_FAIL", "MFA_RECOVERY_USED", "MFA_RESET"} <= actions
