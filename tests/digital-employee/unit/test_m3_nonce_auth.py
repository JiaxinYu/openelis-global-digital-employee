"""M3: bridge replay protection (nonce store), nonce/timestamp rules, DEMO switch, and the shape of the scoped-DB context.  No database needed."""
import asyncio
import time
import uuid

import pytest

from app.core import nonce as nonce_mod
from app.core.auth import AgentUserContext, get_current_user, sign_bridge_context, verify_bridge_headers
from app.core.config import Settings
from app.core.errors import AgentError

SECRET = "unit-test-secret"


def _settings(**kw):
    base = dict(BRIDGE_SHARED_SECRET=SECRET, BRIDGE_MAX_SKEW_SECONDS=30, DATABASE_URL="sqlite://", LLM_PROVIDER="mock")
    base.update(kw)
    return Settings(**base)


def _hdr(payload=None, ts=None):
    p = {"user_id": "42", "login_name": "u42", "roles": ["Results"], "lab_units": ["1"], "locale": "en", "nonce": str(uuid.uuid4())}
    p.update(payload or {})
    return sign_bridge_context(p, SECRET, timestamp=ts)


def _verify(h, st, store, now=None):
    return verify_bridge_headers(h["X-OE-Agent-Context"], h["X-OE-Agent-Timestamp"], h["X-OE-Agent-Signature"], st, nonce_store=store, now_ts=now)


def test_second_use_of_same_headers_is_a_replay():
    st = _settings(); store = nonce_mod.NonceStore(nonce_mod.nonce_ttl_seconds(st))
    h = _hdr()
    assert _verify(h, st, store).user_id == "42"
    with pytest.raises(AgentError) as ei:
        _verify(h, st, store)
    assert ei.value.code == "BRIDGE_REPLAY" and ei.value.status_code == 409
    assert ei.value.audit_actor["user_id"] == "42"


def test_fresh_nonce_each_time_is_fine():
    st = _settings(); store = nonce_mod.NonceStore(60)
    for _ in range(50):
        _verify(_hdr(), st, store)


def test_expired_timestamp_rejected_before_nonce_is_consumed():
    st = _settings(); store = nonce_mod.NonceStore(60)
    h = _hdr(ts=int(time.time()) - 120)
    with pytest.raises(AgentError) as ei:
        _verify(h, st, store)
    assert ei.value.status_code == 401
    assert len(store._seen) == 0


def test_future_timestamp_rejected():
    st = _settings(); store = nonce_mod.NonceStore(60)
    with pytest.raises(AgentError) as ei:
        _verify(_hdr(ts=int(time.time()) + 120), st, store)
    assert ei.value.status_code == 401


def test_bad_signature_does_not_consume_nonce():
    st = _settings(); store = nonce_mod.NonceStore(60)
    h = _hdr(); good = dict(h); h["X-OE-Agent-Signature"] = "sha256=" + "0" * 64
    with pytest.raises(AgentError):
        _verify(h, st, store)
    assert _verify(good, st, store).user_id == "42"      # the attacker could not burn the victim's nonce


def test_missing_nonce_rejected_by_default_but_allowed_when_disabled():
    h = sign_bridge_context({"user_id": "42", "login_name": "u", "roles": []}, SECRET)
    with pytest.raises(AgentError) as ei:
        _verify(h, _settings(), nonce_mod.NonceStore(60))
    assert ei.value.status_code == 401
    assert _verify(h, _settings(BRIDGE_REQUIRE_NONCE="false"), nonce_mod.NonceStore(60)).user_id == "42"


def test_ttl_is_at_least_twice_the_skew_window():
    for skew in (5, 30, 120):
        assert nonce_mod.nonce_ttl_seconds(_settings(BRIDGE_MAX_SKEW_SECONDS=skew)) >= 2 * skew


def test_nonce_survives_the_whole_skew_window_then_expires():
    store = nonce_mod.NonceStore(60); t0 = 1_000_000.0
    assert store.check_and_store("n", now=t0)
    assert not store.check_and_store("n", now=t0 + 59)      # inside 2x30s window: still remembered
    assert store.check_and_store("n", now=t0 + 61)          # TTL over (the timestamp check has long refused such an old request)


def test_store_full_fails_closed():
    store = nonce_mod.NonceStore(60, max_entries=3); t0 = 1_000_000.0
    for i in range(3):
        assert store.check_and_store(f"n{i}", now=t0)
    with pytest.raises(AgentError) as ei:
        store.check_and_store("overflow", now=t0)
    assert ei.value.status_code == 503


def test_concurrent_replay_exactly_one_wins():
    import threading
    store = nonce_mod.NonceStore(60); wins = []; lock = threading.Lock()
    def go():
        r = store.check_and_store("same")
        with lock: wins.append(r)
    ts = [threading.Thread(target=go) for _ in range(40)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert wins.count(True) == 1


class _Req:
    def __init__(self, headers):
        self.headers = headers; self.client = None; self.state = type("S", (), {})(); self.url = type("U", (), {"path": "/x"})(); self.method = "GET"


def _run(coro):
    return asyncio.get_event_loop_policy().new_event_loop().run_until_complete(coro)


def test_demo_login_refused_when_acl_allow_demo_false_and_accepted_when_true():
    nonce_mod.reset_nonce_store()
    h = _hdr({"login_name": "astai2026", "user_id": "7"})
    req = _Req({"X-OE-Agent-Context": h["X-OE-Agent-Context"], "X-OE-Agent-Timestamp": h["X-OE-Agent-Timestamp"], "X-OE-Agent-Signature": h["X-OE-Agent-Signature"]})
    with pytest.raises(AgentError) as ei:
        _run(get_current_user(req, _settings(ACL_ALLOW_DEMO="false")))
    assert ei.value.code == "DEMO_DISABLED" and ei.value.status_code == 403
    h = _hdr({"login_name": "astai2026", "user_id": "7"})
    req = _Req({"X-OE-Agent-Context": h["X-OE-Agent-Context"], "X-OE-Agent-Timestamp": h["X-OE-Agent-Timestamp"], "X-OE-Agent-Signature": h["X-OE-Agent-Signature"]})
    ctx = _run(get_current_user(req, _settings(ACL_ALLOW_DEMO="true")))
    assert ctx.is_demo and not ctx.scope_all and ctx.lab_units == []     # OWC1-01: DEMO is never whole-hospital; no ACL_DEMO_UNIT -> no unit scope


def test_non_demo_ordinary_user_does_not_request_all_scope():
    nonce_mod.reset_nonce_store()
    h = _hdr()
    ctx = verify_bridge_headers(h["X-OE-Agent-Context"], h["X-OE-Agent-Timestamp"], h["X-OE-Agent-Signature"], _settings(), nonce_store=nonce_mod.NonceStore(60))
    assert not ctx.is_demo and not ctx.scope_all
    assert AgentUserContext(user_id="1", login_name="a", roles=["Global Administrator"]).scope_all


def test_forged_lab_units_claim_cannot_widen_scope():
    """lab_units in the signed context is informational: scope_all (the only widening request) depends on admin role / DEMO login, not on lab_units."""
    ctx = AgentUserContext(user_id="9", login_name="x", roles=["Results"], lab_units=["AllLabUnits", "ALL"])
    assert not ctx.scope_all


def test_scoped_flag_values():
    from app.db.scoped import scope_all_flag
    assert scope_all_flag(AgentUserContext(user_id="1", login_name="a", roles=["Results"])) == ""
    assert scope_all_flag(AgentUserContext(user_id="1", login_name="a", roles=["Global Administrator"])) == "ALL"
    assert scope_all_flag(AgentUserContext(user_id="1", login_name="a", roles=["Results"], is_demo=True)) == ""      # OWC1-01
