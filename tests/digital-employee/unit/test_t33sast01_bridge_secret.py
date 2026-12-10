"""T33-SAST-01: the production app must not start with the published dev bridge secret / a placeholder / a short secret."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import app.main as main_mod
from app.core.config import Settings
from app.core.privacy import validate_bridge_secret_on_startup

GOOD = "x7Kq9Zr2Vb4Nm8Lp1Tc6Yd3Hs5Gw0Jf"


def S(secret, allow=False, tmp="/tmp"):
    return Settings(BRIDGE_SHARED_SECRET=secret, DE_ALLOW_DEV_BRIDGE_SECRET=allow, DATABASE_URL=f"sqlite:///{tmp}/a.db",
                    CLINLIMS_RO_DATABASE_URL=f"sqlite:///{tmp}/b.db", LLM_PROVIDER="mock", ENABLE_SCHEDULER=False)


@pytest.mark.parametrize("bad", ["dev-only-bridge-secret-change-in-production", "DEV-ONLY-BRIDGE-SECRET-CHANGE-IN-PRODUCTION", "change-me", "", "short", "a" * 15])
def test_weak_secret_refused(bad):
    with pytest.raises(RuntimeError, match="FAIL-CLOSED"):
        validate_bridge_secret_on_startup(S(bad))


def test_strong_secret_accepted():
    validate_bridge_secret_on_startup(S(GOOD))
    validate_bridge_secret_on_startup(S("a" * 16))


def test_explicit_dev_opt_out():
    validate_bridge_secret_on_startup(S("dev-only-bridge-secret-change-in-production", allow=True))


def test_production_app_refuses_to_start_with_default_secret(tmp_path, monkeypatch):
    monkeypatch.setattr(main_mod, "get_settings", lambda: S("dev-only-bridge-secret-change-in-production", tmp=tmp_path))
    app = main_mod.create_app()                      # settings from the environment = the production path
    with pytest.raises(RuntimeError, match="FAIL-CLOSED"):
        with TestClient(app):
            pass


def test_production_app_starts_with_strong_secret(tmp_path, monkeypatch):
    monkeypatch.setattr(main_mod, "get_settings", lambda: S(GOOD, tmp=tmp_path))
    app = main_mod.create_app()
    with TestClient(app) as c:
        assert c.get("/health").status_code == 200
