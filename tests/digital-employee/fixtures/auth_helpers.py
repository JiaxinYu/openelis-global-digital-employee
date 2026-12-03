"""Independent Bridge HMAC-SHA256 signer and QA test user matrix.

Implemented strictly from development_spec.md Section 2.2 public contract:
  X-OE-Agent-Context:   Base64(UTF-8 JSON)
  X-OE-Agent-Timestamp: Epoch seconds
  X-OE-Agent-Signature: sha256=<HMAC_SHA256(shared_secret, timestamp + "." + context_b64)>
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import uuid
from typing import Any, Dict, List, Optional

QA_BRIDGE_SECRET = "qa-test-bridge-shared-secret-2026"

QA_USERS: Dict[str, Dict[str, Any]] = {
    "qa_admin": {
        "user_id": "1001",
        "login_name": "qa_admin",
        "first_name": "QA",
        "last_name": "Admin",
        "roles": ["Global Administrator"],
        "lab_units": ["AllLabUnits"],
        "locale": "en",
    },
    "qa_labtech": {
        "user_id": "1002",
        "login_name": "qa_labtech",
        "first_name": "QA",
        "last_name": "LabTech",
        "roles": ["Results", "Validation"],
        "lab_units": ["Hematology", "Biochemistry"],
        "locale": "en",
    },
    "qa_reporter": {
        "user_id": "1003",
        "login_name": "qa_reporter",
        "first_name": "QA",
        "last_name": "Reporter",
        "roles": ["Reports"],
        "lab_units": ["Hematology"],
        "locale": "en",
    },
    "qa_revoked": {
        "user_id": "1004",
        "login_name": "qa_revoked",
        "first_name": "QA",
        "last_name": "Revoked",
        "roles": ["Reports"],
        "lab_units": ["Hematology"],
        "locale": "en",
    },
    "qa_results_only": {
        "user_id": "1005",
        "login_name": "qa_results_only",
        "first_name": "QA",
        "last_name": "ResultsOnly",
        "roles": ["Results"],
        "lab_units": ["Hematology"],
        "locale": "en",
    },
}


def build_signed_headers(
    user_key: str = "qa_admin",
    *,
    secret: str = QA_BRIDGE_SECRET,
    timestamp: Optional[int] = None,
    locale: Optional[str] = None,
    roles_override: Optional[List[str]] = None,
    user_id_override: Optional[str] = None,
) -> Dict[str, str]:
    base = dict(QA_USERS[user_key])
    if locale is not None:
        base["locale"] = locale
    if roles_override is not None:
        base["roles"] = list(roles_override)
    if user_id_override is not None:
        base["user_id"] = user_id_override
    base["nonce"] = str(uuid.uuid4())

    raw = json.dumps(base, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    ctx_b64 = base64.b64encode(raw).decode("ascii")
    ts = str(int(time.time()) if timestamp is None else int(timestamp))
    sig = hmac.new(
        secret.encode("utf-8"),
        f"{ts}.{ctx_b64}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return {
        "X-OE-Agent-Context": ctx_b64,
        "X-OE-Agent-Timestamp": ts,
        "X-OE-Agent-Signature": f"sha256={sig}",
    }
