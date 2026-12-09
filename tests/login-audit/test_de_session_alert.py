"""DE api: POST /internal/guard/session-alert -> an alert row visible in /admin/guard/alerts (account, old IP, new IP, time); token protected; nothing else changes."""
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
def client(tmp_path):
    from fastapi.testclient import TestClient
    from app.core.config import Settings
    from app.main import create_app
    s = Settings(DATABASE_URL=f"sqlite:///{tmp_path}/de.db", BRIDGE_SHARED_SECRET=SECRET, LLM_PROVIDER="mock", ENABLE_SCHEDULER=False, ACL_ALLOW_DEMO=True, ACL_DEMO_LOGINS="astai2026",
                 GUARD_STATUS_TOKEN=TOKEN, EXPORT_DIR=str(tmp_path / "exp"), OE_AUDIT_SPOOL_FILE=str(tmp_path / "spool"), BRIDGE_REQUIRE_NONCE=False, DE_SCOPED_ROLE="")
    with TestClient(create_app(s)) as c:
        yield c


def hdr(login, roles, lab_units=()):
    from app.core.auth import sign_bridge_context
    return sign_bridge_context({"user_id": "u-" + login, "login_name": login, "roles": list(roles), "lab_units": list(lab_units), "locale": "en", "nonce": uuid.uuid4().hex}, SECRET)


def admin(): return hdr("acl_admin_m", ("Global Administrator",))


def post(client, token=TOKEN, **kw):
    body = {"login": "alice", "old_ip": "198.51.100.10", "new_ip": "203.0.113.77", "ts": "2026-12-09T08:00:00Z", "kind": "session_superseded", **kw}
    return client.post("/internal/guard/session-alert", json=body, headers={"X-Guard-Token": token})


def test_alert_appears_in_admin_alerts_with_account_ips_and_time(client):
    r = post(client)
    assert r.status_code == 200 and r.json()["ok"] is True
    al = client.get(A + "/alerts", headers=admin()).json()["alerts"]
    assert len(al) == 1
    a = al[0]
    assert (a["login"], a["category"], a["strike_no"], a["cleared"]) == ("alice", "session_superseded", 0, False)
    assert "old_ip=198.51.100.10" in a["excerpt"] and "new_ip=203.0.113.77" in a["excerpt"] and "2026-12-09T08:00:00Z" in a["excerpt"] and a["created_at"]
    assert a["suspended_until"] is None and not a["week_ban_applied"]
    assert client.post(A + "/alerts/clear", json={}, headers=admin()).json()["cleared"] == 1       # cleared like any guard alert
    assert client.get(A + "/alerts", headers=admin()).json()["count"] == 0


def test_token_required_and_non_admin_cannot_read(client):
    assert post(client, token="wrong").status_code == 401 and post(client, token="").status_code == 401
    assert client.post("/internal/v1/session-alert", json={}, headers=hdr("alice", ("Results",))).status_code in (404, 405)      # not on the bridge prefix
    assert client.get(A + "/alerts", headers=hdr("alice", ("Results",))).status_code == 403


def test_alert_does_not_touch_suspension_state_or_strike_counts_and_chain_stays_valid(client):
    post(client); post(client, login="bob")
    st = client.get("/internal/guard/status", params={"login": "alice"}, headers={"X-Guard-Token": TOKEN}).json()
    assert st["suspended"] is False and st["strike_count"] == 0
    assert client.get(A + "/suspensions", headers=admin()).json()["count"] == 0
    assert client.get(A + "/events/verify", headers=admin()).json()["ok"] is True


def test_input_is_sanitised_and_bounded(client):
    r = post(client, old_ip="1.2.3.4\n<script>", new_ip="x" * 500, login="a" * 129)
    assert r.status_code == 422                                                                            # login > 128
    r = post(client, old_ip="1.2.3.4\n<script>", new_ip="9.9.9.9")
    assert r.status_code == 200
    ex = client.get(A + "/alerts", headers=admin()).json()["alerts"][0]["excerpt"]
    assert "<" not in ex and "\n" not in ex and len(ex) <= 200
