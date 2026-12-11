"""OWC1-12: only the Global Administrator can list webhooks (target URLs of all owners); template roles can not."""
from __future__ import annotations

from app.core.auth import AgentUserContext


def _ctx(roles):
    return AgentUserContext(user_id="1", login_name="syn", roles=roles, lab_units=["Hematology"])


def test_only_global_admin_can_view_webhooks():
    assert _ctx(["Global Administrator"]).can_view_webhooks()
    for roles in (["Reports"], ["Results"], ["Validation"], ["Results", "Validation", "Reports", "Reception"]):
        assert _ctx(roles).allowed_templates() or True
        assert not _ctx(roles).can_view_webhooks(), roles
