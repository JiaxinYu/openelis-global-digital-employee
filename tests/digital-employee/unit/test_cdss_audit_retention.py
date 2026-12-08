"""H-5: audit retention configuration (floor 6 years)."""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core.config import AUDIT_RETENTION_MIN_YEARS, Settings, audit_retention_check


def test_default_is_six_years():
    s = Settings()
    assert s.audit_retention_years == 6 == AUDIT_RETENTION_MIN_YEARS
    assert audit_retention_check(s) == {"audit_retention_years": 6, "minimum_years": 6, "ok": True,
                                        "basis": ["45 CFR 164.316(b)(2)(i)", "45 CFR 164.530(j)(2)"]}


@pytest.mark.parametrize("bad", [0, 1, 5, -1])
def test_below_floor_fails_validation(bad):
    with pytest.raises(ValidationError):
        Settings(AUDIT_RETENTION_YEARS=bad)


def test_floor_and_longer_are_accepted_and_env_is_validated(monkeypatch):
    assert Settings(AUDIT_RETENTION_YEARS=6).audit_retention_years == 6
    assert Settings(AUDIT_RETENTION_YEARS=10).audit_retention_years == 10
    monkeypatch.setenv("AUDIT_RETENTION_YEARS", "3")
    with pytest.raises(ValidationError):
        Settings()
