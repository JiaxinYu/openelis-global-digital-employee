"""fix2 NF-4: analytics/run numeric params are validated (422), never 500/503."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from fixtures.auth_helpers import QA_BRIDGE_SECRET, build_signed_headers

TEMPLATE = "REPORT_LAB_VOLUME"


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("de")
    s = Settings(BRIDGE_SHARED_SECRET=QA_BRIDGE_SECRET, BRIDGE_MAX_SKEW_SECONDS=30, DATABASE_URL=f"sqlite:///{tmp}/a.db",
                 CLINLIMS_RO_DATABASE_URL=f"sqlite:///{tmp}/b.db", LLM_PROVIDER="mock", LLM_MODEL="mock-v1", ENABLE_SCHEDULER=False)
    with TestClient(create_app(settings=s), raise_server_exceptions=False) as c:
        yield c


def run(client, params):
    return client.post("/internal/v1/analytics/run", headers=build_signed_headers("qa_admin"), json={"template_code": TEMPLATE, "params": params})


@pytest.mark.parametrize("bad", ["abc", "", [1], {"a": 1}, None, True, 1.5, 0, -1, 10 ** 7, 10 ** 30, "1e9", "９９", " ", "7; DROP"])
@pytest.mark.parametrize("key", ["days", "threshold_hours", "threshold_days"])
def test_bad_numeric_params_are_422(client, key, bad):
    r = run(client, {key: bad})
    assert r.status_code == 422, (key, bad, r.status_code, r.text[:200])


@pytest.mark.parametrize("good", [1, 7, 3650, "30"])
def test_valid_days_not_rejected_by_validation(client, good):
    assert run(client, {"days": good}).status_code != 422


@pytest.mark.parametrize("key,over", [("days", 3651), ("threshold_days", 3651), ("threshold_hours", 87601), ("threshold_minutes", 5256001)])
def test_over_the_upper_bound_is_422(client, key, over):
    assert run(client, {key: over}).status_code == 422
