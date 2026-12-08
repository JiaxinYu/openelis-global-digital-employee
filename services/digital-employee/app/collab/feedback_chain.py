"""Hash-chain helpers for agent_meta.feedback_event.

hash = SHA-256( canonical_json(row without hash) || prev_hash )
canonical_json follows hitl/manager.py::compute_payload_hash
(sort_keys=True, separators=(",", ":"), ensure_ascii=False). ``seq`` (assigned by the
database) is not part of the hash; ordering is enforced through prev_hash and a DB trigger.
tools/verify_chain.py re-implements this independently (it must run with ``python -I``).
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any, Dict, Mapping

GENESIS_HASH = "0" * 64

# Columns covered by the hash (everything except ``hash`` and DB-assigned ``seq``).
HASH_FIELDS = (
    "event_id", "task_id", "suggestion_id", "subject_ref", "occurred_at", "kind", "actor_type",
    "actor_user_id", "actor_roles", "suggestion_hash", "rule_id", "rule_version", "breakpoint_version",
    "model_provider", "model_name", "model_version", "prompt_id", "routing_version", "decision",
    "reason_code", "free_text", "final_content_hash", "diff", "latency_ms_from_open", "oe_ref", "prev_hash",
)


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def iso_utc(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def normalize_row(row: Mapping[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for f in HASH_FIELDS:
        v = row.get(f)
        if isinstance(v, datetime):
            v = iso_utc(v)
        elif v is not None and f in ("event_id", "task_id", "suggestion_id"):
            v = str(v)
        out[f] = v
    return out


def compute_row_hash(row: Mapping[str, Any]) -> str:
    norm = normalize_row(row)
    data = canonical_json(norm) + str(norm["prev_hash"])
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def content_hash(content: Any) -> str:
    return hashlib.sha256(canonical_json(content).encode("utf-8")).hexdigest()
