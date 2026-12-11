"""T33-BR5-2-09: the SELF (non-administrator) audit view hides the internal key id / keyed reference hash of single-lookup rows; the GLOBAL view keeps them."""
from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

from app.audit.service import MASKED, mask_internal_audit_fields, query_audit_logs
from app.core.auth import ROLE_GLOBAL_ADMIN, AgentUserContext


class _Res:
    def __init__(self, rows):
        self._rows = rows

    def scalars(self):
        return self

    def all(self):
        return self._rows


class _DB:
    def __init__(self, rows):
        self.rows = rows

    def execute(self, _stmt):
        return _Res(self.rows)


def _row(summary):
    return SimpleNamespace(id="1", timestamp=datetime(2026, 12, 11, tzinfo=timezone.utc), user_id="u1", login_name="mt_a", user_roles=["x"], action_type="DE_PATIENT_LOOKUP", tier=0,
                           tool_name="lookup_patient_records", input_summary=summary, confirmation_action_id=None, outcome="SUCCESS", error_code=None, duration_ms=3, client_ip="10.0.0.1")


SUMMARY = {"ref_kind": "inf", "ref_hmac_sha256_16": "0123456789abcdef", "key_id": "k1a2b3c4d", "nested": [{"key_id": "k99999999"}], "found": True}


def test_self_view_masks_internal_fields_and_keeps_the_rest():
    ctx = AgentUserContext(user_id="u1", login_name="mt_a", roles=["Reception"])
    out = query_audit_logs(_DB([_row(dict(SUMMARY))]), ctx)
    s = out[0]["input_summary"]
    assert s["ref_hmac_sha256_16"] == MASKED and s["key_id"] == MASKED and s["nested"][0]["key_id"] == MASKED
    assert s["ref_kind"] == "inf" and s["found"] is True
    assert "0123456789abcdef" not in str(out) and "k1a2b3c4d" not in str(out)


def test_global_admin_view_keeps_them():
    ctx = AgentUserContext(user_id="a1", login_name="admin", roles=[ROLE_GLOBAL_ADMIN])
    out = query_audit_logs(_DB([_row(dict(SUMMARY))]), ctx)
    assert out[0]["input_summary"]["ref_hmac_sha256_16"] == "0123456789abcdef" and out[0]["input_summary"]["key_id"] == "k1a2b3c4d"


def test_null_values_and_unrelated_rows_unchanged():
    assert mask_internal_audit_fields({"key_id": None, "ref_hmac_sha256_16": None, "a": 1}) == {"key_id": None, "ref_hmac_sha256_16": None, "a": 1}
    assert mask_internal_audit_fields({}) == {} and mask_internal_audit_fields(None) is None
    src = {"key_id": "kabc", "x": [1, {"y": 2}]}
    mask_internal_audit_fields(src)
    assert src["key_id"] == "kabc"                         # the input is not mutated
