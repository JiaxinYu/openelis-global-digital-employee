"""OWC1-03 (DE side): the lockout alert reaches the admin alert list; another administrator can list / lift lockouts through the DE admin API; no outside delivery."""
from __future__ import annotations

import sys
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "services" / "digital-employee") not in sys.path:
    sys.path.insert(0, str(ROOT / "services" / "digital-employee"))
SECRET, TOKEN = "unit-test-bridge-secret", "unit-test-guard-token"
A = "/internal/v1/admin/guard"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from app.core.config import Settings
    from app.main import create_app
    s = Settings(DATABASE_URL=f"sqlite:///{tmp_path}/de.db", BRIDGE_SHARED_SECRET=SECRET, LLM_PROVIDER="mock", ENABLE_SCHEDULER=False, GUARD_STATUS_TOKEN=TOKEN,
                 ACL_GATEWAY_URL="http://gateway.invalid:8080", EXPORT_DIR=str(tmp_path / "exp"), OE_AUDIT_SPOOL_FILE=str(tmp_path / "spool"), BRIDGE_REQUIRE_NONCE=False, DE_SCOPED_ROLE="")
    calls = []
    from app.api import guard_routes

    def fake(method, url, json=None, headers=None, timeout=None):
        calls.append((method, url, json, headers))
        class R:
            status_code = 200
            def json(self_):
                return {"locked": [{"login": "alice", "seconds_left": 300}], "threshold": 10} if url.endswith("/list") else {"login": (json or {}).get("login"), "was_locked": True}
        return R()
    import httpx
    monkeypatch.setattr(httpx, "request", fake)
    with TestClient(create_app(s)) as c:
        c.calls = calls
        yield c


def hdr(login, roles):
    from app.core.auth import sign_bridge_context
    return sign_bridge_context({"user_id": "u-" + login, "login_name": login, "roles": list(roles), "lab_units": [], "locale": "en", "nonce": uuid.uuid4().hex}, SECRET)


def admin(login="acl_admin_m"): return hdr(login, ("Global Administrator",))


def test_lockout_alert_is_an_admin_visible_notification(client):
    r = client.post("/internal/guard/session-alert", json={"login": "alice", "new_ip": "203.0.113.5", "ts": "2026-12-11T08:00:00Z", "until": "2026-12-11T08:15:00Z", "kind": "account_locked"},
                    headers={"X-Guard-Token": TOKEN})
    assert r.status_code == 200
    a = client.get(A + "/alerts", headers=admin()).json()["alerts"][0]
    assert (a["login"], a["category"], a["strike_no"]) == ("alice", "account_locked", 0)
    assert "locked" in a["excerpt"] and "last_ip=203.0.113.5" in a["excerpt"] and "until=2026-12-11T08:15:00Z" in a["excerpt"]
    assert client.get(A + "/events/verify", headers=admin()).json()["ok"] is True
    unknown = client.post("/internal/guard/session-alert", json={"login": "bob", "kind": "<script>"}, headers={"X-Guard-Token": TOKEN})
    assert unknown.status_code == 200 and client.get(A + "/alerts", headers=admin()).json()["alerts"][0]["category"] == "session_superseded"   # unknown kind never becomes a category


def test_throttle_alerts_are_admin_visible_notifications(client):
    for kind, needle in (("login_throttle", "progressive delay"), ("mfa_throttle", "second-factor")):
        assert client.post("/internal/guard/session-alert", json={"login": "carol", "new_ip": "203.0.113.9", "ts": "2026-12-11T08:00:00Z", "kind": kind}, headers={"X-Guard-Token": TOKEN}).status_code == 200
        a = client.get(A + "/alerts", headers=admin()).json()["alerts"][0]
        assert (a["login"], a["category"]) == ("carol", kind) and needle in a["excerpt"] and "last_ip=203.0.113.9" in a["excerpt"]
    assert client.get(A + "/events/verify", headers=admin()).json()["ok"] is True


def test_another_administrator_can_list_and_unlock(client):
    assert client.get(A + "/lockouts", headers=admin("acl_admin_2")).json()["locked"][0]["login"] == "alice"
    r = client.post(A + "/lockouts/unlock", json={"login": "alice", "reason": "verified by phone"}, headers=admin("acl_admin_2"))
    assert r.status_code == 200 and r.json() == {"login": "alice", "was_locked": True}
    m, url, body, h = client.calls[-1]
    assert m == "POST" and url == "http://gateway.invalid:8080/_acl/lockout/unlock" and body == {"login": "alice", "by": "acl_admin_2"} and h == {"X-Guard-Token": TOKEN}
    assert client.get(A + "/events/verify", headers=admin()).json()["ok"] is True


def test_non_admin_and_demo_cannot_use_lockout_admin(client):
    for h in (hdr("alice", ("Results",)), hdr("astai2026", ("Reception",))):
        assert client.get(A + "/lockouts", headers=h).status_code == 403
        assert client.post(A + "/lockouts/unlock", json={"login": "alice"}, headers=h).status_code == 403
    assert client.calls == []


def test_unconfigured_gateway_is_503_not_a_silent_success(tmp_path):
    from fastapi.testclient import TestClient
    from app.core.config import Settings
    from app.main import create_app
    s = Settings(DATABASE_URL=f"sqlite:///{tmp_path}/de.db", BRIDGE_SHARED_SECRET=SECRET, LLM_PROVIDER="mock", ENABLE_SCHEDULER=False, GUARD_STATUS_TOKEN=TOKEN,
                 EXPORT_DIR=str(tmp_path / "exp"), OE_AUDIT_SPOOL_FILE=str(tmp_path / "spool"), BRIDGE_REQUIRE_NONCE=False, DE_SCOPED_ROLE="")
    with TestClient(create_app(s)) as c:
        assert c.post(A + "/lockouts/unlock", json={"login": "alice"}, headers=admin()).status_code == 503
