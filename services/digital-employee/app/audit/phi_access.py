"""H-3: PHI access audit entries (pure function; Phase 0 wiring = ``input_summary.phi_access``).

An entry records WHO touched WHAT KIND of data for WHICH purpose and with what outcome. It never
contains PHI text or parameter values: free-form string fields are validated against a strict
identifier-code pattern and replaced otherwise. ``patient_pseudo_id`` is random (never derived
from accession / MRN); the in-memory map is a Phase 0 stand-in for the Phase 1 ``de_subject_map``.
"""
from __future__ import annotations

import re
import secrets
import threading
from typing import Any, Dict, Optional, Sequence

from app.privacy.safe_harbor import scan_safe_harbor

PURPOSES = ("LAB_REVIEW", "MDRO_SCREEN", "QA", "REPORTING", "BREAK_GLASS")
DEFAULT_PURPOSE = "UNSPECIFIED"
_CODE_RE = re.compile(r"^[A-Za-z0-9_.:\-]{1,64}$")
_PSEUDO_RE = re.compile(r"^pp:[0-9a-f]{16}$")
_OUTCOMES = ("SUCCESS", "DENIED", "FAILED")


def new_patient_pseudo_id() -> str:
    return "pp:" + secrets.token_hex(8)


class PseudonymMap:
    """subject key -> random pseudonym (in memory only; the key is never persisted)."""

    def __init__(self) -> None:
        self._m: Dict[str, str] = {}
        self._lock = threading.Lock()

    def for_subject(self, key: str) -> str:
        with self._lock:
            if key not in self._m:
                self._m[key] = new_patient_pseudo_id()
            return self._m[key]


DEFAULT_PSEUDONYMS = PseudonymMap()


def _code(value: Any, default: str = "[invalid]") -> str:
    s = str(value) if value is not None else ""
    # pattern whitelist AND a Safe Harbor scan: an identifier-shaped value is never written
    return s if _CODE_RE.match(s) and not scan_safe_harbor(s)["blocked"] else default


def build_phi_access_entry(
    user_id: str,
    roles: Sequence[str],
    tool_name: str,
    purpose_of_use: Optional[str],
    patient_pseudo_id: Optional[str],
    data_class: Any,
    result_count: int,
    destination: str,
    outcome: str,
) -> Dict[str, Any]:
    purpose = purpose_of_use if purpose_of_use in PURPOSES else DEFAULT_PURPOSE
    pseudo = patient_pseudo_id if (patient_pseudo_id and _PSEUDO_RE.match(patient_pseudo_id)) else None
    dc = getattr(data_class, "name", None) or str(data_class)
    return {
        "user_id": _code(user_id),
        "roles": [_code(r.replace(" ", "_"), "[invalid]") for r in roles],
        "tool_name": _code(tool_name),
        "purpose_of_use": purpose,
        "purpose_unspecified": purpose == DEFAULT_PURPOSE,
        "patient_pseudo_id": pseudo,
        "data_class": _code(dc),
        "result_count": max(0, int(result_count)),
        "destination": _code(destination),
        "outcome": outcome if outcome in _OUTCOMES else "FAILED",
    }
