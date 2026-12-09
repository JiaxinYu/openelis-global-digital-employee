"""Function-layer task service: rule result -> de_task + ai_suggestion -> human decision.

Phase 0: no HTTP routes, no UI, no write-back to OE. Requires PostgreSQL (advisory lock,
append-only triggers). Every human decision is written to the hash-chained
agent_meta.feedback_event AND to agent_meta.audit_logs (ids and codes only — never organism
names or patient identifiers). Free text / diff are scanned by the Safe Harbor detector
(H-4); a hit REJECTS the write (no silent masking).
"""
from __future__ import annotations

import json
import secrets
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.audit.service import record_audit_log
from app.clinical.ast_rules import DISCLAIMER_EN, DISCLAIMER_ZH, PENDING_ZH
from app.collab.feedback_chain import GENESIS_HASH, compute_row_hash, content_hash
from app.core.auth import (
    ROLE_RESULTS,
    ROLE_VALIDATION,
    AgentUserContext,
)
from app.core.errors import AgentError
from app.privacy.safe_harbor import scan_safe_harbor

SYSTEM_USER_ID = "system:digital-mt"
TASK_TYPES = ("AST_REVIEW", "MDRO_SCREEN")
DECISIONS = ("accept", "modify", "reject")

# plan_v2 §3.2 (draft table; to be finalised with technologists)
REASON_CODES = {
    "accept": ("ACCEPT_CONFIRMED_BY_RECHECK", "ACCEPT_MATCHES_OWN_FINDING"),
    "modify": ("MODIFY_ADD_CLINICAL_CONTEXT", "MODIFY_CORRECT_VALUE", "MODIFY_WORDING"),
    "reject": (
        "REJECT_FALSE_POSITIVE",
        "REJECT_BREAKPOINT_VERSION_MISMATCH",
        "REJECT_INTRINSIC_RESISTANCE",
        "REJECT_DATA_ERROR_UPSTREAM",
        "REJECT_NOT_ACTIONABLE",
        "REJECT_UNSAFE_CONTENT",
    ),
}

# plan_v2 §2.3
TRANSITIONS: Dict[str, frozenset] = {
    "new": frozenset({"ai_prechecked", "escalated", "cancelled"}),
    "ai_prechecked": frozenset({"assigned", "escalated", "cancelled"}),
    "assigned": frozenset({"in_review", "escalated", "cancelled"}),
    "in_review": frozenset({"accepted", "modified", "rejected", "escalated", "cancelled"}),
    "accepted": frozenset({"signed", "cancelled"}),
    "modified": frozenset({"signed", "cancelled"}),
    "rejected": frozenset({"closed", "cancelled"}),
    "signed": frozenset({"closed"}),
    "escalated": frozenset({"assigned", "cancelled"}),
    "closed": frozenset(),
    "cancelled": frozenset(),
}

# plan_v2 §2.7: Results may accept/modify/reject AST suggestions; signing needs Validation;
# Global Administrator may do both. Reception, reports, nonconformity, audit trail: no.
DECIDE_ROLES = (ROLE_RESULTS, ROLE_VALIDATION)
SIGN_ROLES = (ROLE_VALIDATION,)


@dataclass(frozen=True)
class Actor:
    user_id: str
    roles: Sequence[str] = field(default_factory=tuple)
    actor_type: str = "human"  # human | system | ai
    login_name: str = ""

    @classmethod
    def from_ctx(cls, ctx: AgentUserContext) -> "Actor":
        return cls(ctx.user_id, tuple(ctx.roles), "human", ctx.login_name)

    def _ctx(self) -> AgentUserContext:
        return AgentUserContext(user_id=self.user_id, login_name=self.login_name, roles=list(self.roles))

    def has_any_role(self, required: Iterable[str]) -> bool:
        return self._ctx().has_any_role(required)


SYSTEM_ACTOR = Actor(SYSTEM_USER_ID, (), "system", SYSTEM_USER_ID)


def new_subject_ref() -> str:
    """Random pseudonym; carries no information derivable from accession / MRN."""
    return "case:" + secrets.token_hex(12)


# --------------------------------------------------------------------------- helpers
def _err(code: str, status: int, en: str, zh: str, details: Optional[dict] = None) -> AgentError:
    return AgentError(code=code, status_code=status, message=en, localized_message=zh, details=details)


def _require_pg(db: Session) -> None:
    if db.get_bind().dialect.name != "postgresql":
        raise RuntimeError("task_service requires PostgreSQL (advisory lock + append-only triggers)")


def _audit(db: Session, actor: Actor, action: str, outcome: str, summary: Dict[str, Any], *,
           tier: int = 2, error_code: Optional[str] = None, duration_ms: int = 0, commit: bool = False) -> None:
    record_audit_log(
        db,
        user_id=actor.user_id,
        login_name=actor.login_name or actor.user_id,
        user_roles=list(actor.roles),
        action_type=action,
        tier=tier,
        outcome=outcome,
        tool_name="task_service",
        input_summary=summary,
        error_code=error_code,
        duration_ms=duration_ms,
        commit=commit,
    )


def _deny(db: Session, actor: Actor, action: str, err: AgentError, summary: Dict[str, Any]) -> None:
    db.rollback()
    _audit(db, actor, action, "DENIED", summary, error_code=err.code, commit=True)
    raise err


def _require_human_role(db: Session, actor: Actor, roles: Sequence[str], action: str, summary: Dict[str, Any]) -> None:
    if actor.actor_type != "human":
        _deny(db, actor, action, _err("AI_ACTOR_FORBIDDEN", 403,
              "Only a human with an OE identity may perform this action; AI/system actors cannot.",
              "此動作只能由具 OE 身分的人類執行，AI／系統帳號不得執行。"), summary)
    if not actor.has_any_role(roles):
        _deny(db, actor, action, _err("RBAC_FORBIDDEN", 403,
              "Your role does not have permission to perform this action.",
              "目前角色權限不足，無法執行此操作。"), summary)


def _get_task(db: Session, task_id: str, *, lock: bool = False) -> Dict[str, Any]:
    row = db.execute(
        text("SELECT task_id, task_type, status, subject_ref, version, ai_result_id, created_by, assignee_user_id "
             "FROM agent_meta.de_task WHERE task_id = CAST(:t AS UUID)" + (" FOR UPDATE" if lock else "")),
        {"t": task_id},
    ).mappings().first()
    if row is None:
        raise _err("NOT_FOUND", 404, "Task not found.", "找不到任務。")
    d = dict(row)
    d["task_id"], d["ai_result_id"] = str(d["task_id"]), (str(d["ai_result_id"]) if d["ai_result_id"] else None)
    return d


def get_task(db: Session, task_id: str) -> Dict[str, Any]:
    return _get_task(db, task_id)


def _get_suggestion(db: Session, task: Dict[str, Any]) -> Dict[str, Any]:
    row = db.execute(
        text("SELECT suggestion_id, rule_id, rule_version, breakpoint_version, model_provider, model_name, prompt_id, "
             "content, content_hash FROM agent_meta.ai_suggestion WHERE task_id = CAST(:t AS UUID)"),
        {"t": task["task_id"]},
    ).mappings().first()
    if row is None:
        raise _err("NOT_FOUND", 404, "Suggestion not found.", "找不到建議內容。")
    d = dict(row)
    d["suggestion_id"] = str(d["suggestion_id"])
    return d


def _check_transition(db: Session, actor: Actor, action: str, task: Dict[str, Any], to_status: str,
                      summary: Dict[str, Any]) -> None:
    if to_status not in TRANSITIONS.get(task["status"], frozenset()):
        _deny(db, actor, action, _err("INVALID_STATE_TRANSITION", 409,
              f"Illegal transition {task['status']} -> {to_status}.",
              f"不允許的狀態轉換：{task['status']} → {to_status}。"),
              {**summary, "from": task["status"], "to": to_status})


def _set_status(db: Session, task: Dict[str, Any], to_status: str, assignee: Optional[str] = None) -> None:
    db.execute(
        text("UPDATE agent_meta.de_task SET status = :s, version = version + 1, "
             "assignee_user_id = COALESCE(:a, assignee_user_id) WHERE task_id = CAST(:t AS UUID)"),
        {"s": to_status, "a": assignee, "t": task["task_id"]},
    )


def _scan_or_reject(db: Session, actor: Actor, action: str, summary: Dict[str, Any], **fields: Any) -> None:
    """H-4: reject (never mask) free text / diff containing identifiers. Only categories are reported."""
    for name, value in fields.items():
        if value in (None, "", []):
            continue
        r = scan_safe_harbor(value)
        if r["blocked"]:
            cats = sorted(r["hits"])
            _deny(db, actor, action, _err(
                "PHI_DETECTED_IN_FEEDBACK", 422,
                f"{name} appears to contain identifying information (categories: {','.join(cats)}). "
                "Remove identifiers and resubmit.",
                f"{name} 疑似含識別資訊（類別：{','.join(cats)}），請移除識別資訊後再送出。",
                details={"field": name, "categories": cats}), {**summary, "phi_categories": cats})


def _insert_event(db: Session, *, task: Dict[str, Any], suggestion: Optional[Dict[str, Any]], actor: Actor,
                  kind: str, decision: Optional[str] = None, reason_code: Optional[str] = None,
                  free_text: Optional[str] = None, final_content_hash: Optional[str] = None,
                  diff: Optional[list] = None, latency_ms: Optional[int] = None,
                  oe_ref: Optional[str] = None) -> Dict[str, Any]:
    """Append one chained event. Takes the chain advisory lock (held until commit/rollback)."""
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext('agent_meta.feedback_chain'))"))
    head = db.execute(text("SELECT hash FROM agent_meta.feedback_event ORDER BY seq DESC LIMIT 1")).first()
    row: Dict[str, Any] = {
        "event_id": str(uuid.uuid4()),
        "task_id": task["task_id"],
        "suggestion_id": suggestion["suggestion_id"] if suggestion else None,
        "subject_ref": task["subject_ref"],
        "occurred_at": datetime.now(timezone.utc),
        "kind": kind,
        "actor_type": "human" if actor.actor_type == "human" else "system",
        "actor_user_id": actor.user_id,
        "actor_roles": list(actor.roles),
        "suggestion_hash": suggestion["content_hash"] if suggestion else None,
        "rule_id": suggestion["rule_id"] if suggestion else None,
        "rule_version": suggestion["rule_version"] if suggestion else None,
        "breakpoint_version": suggestion["breakpoint_version"] if suggestion else None,
        "model_provider": suggestion["model_provider"] if suggestion else None,
        "model_name": suggestion["model_name"] if suggestion else None,
        "model_version": None,
        "prompt_id": suggestion["prompt_id"] if suggestion else None,
        "routing_version": None,
        "decision": decision,
        "reason_code": reason_code,
        "free_text": free_text,
        "final_content_hash": final_content_hash,
        "diff": diff,
        "latency_ms_from_open": latency_ms,
        "oe_ref": oe_ref,
        "prev_hash": head[0] if head else GENESIS_HASH,
    }
    row["hash"] = compute_row_hash(row)
    params = dict(row)
    params["actor_roles"] = json.dumps(row["actor_roles"], ensure_ascii=False)
    params["diff"] = json.dumps(diff, ensure_ascii=False) if diff is not None else None
    db.execute(
        text("""INSERT INTO agent_meta.feedback_event
            (event_id, task_id, suggestion_id, subject_ref, occurred_at, kind, actor_type, actor_user_id, actor_roles,
             suggestion_hash, rule_id, rule_version, breakpoint_version, model_provider, model_name, model_version,
             prompt_id, routing_version, decision, reason_code, free_text, final_content_hash, diff,
             latency_ms_from_open, oe_ref, prev_hash, hash)
            VALUES (CAST(:event_id AS UUID), CAST(:task_id AS UUID), CAST(:suggestion_id AS UUID), :subject_ref,
             :occurred_at, :kind, :actor_type, :actor_user_id, CAST(:actor_roles AS JSONB),
             :suggestion_hash, :rule_id, :rule_version, :breakpoint_version, :model_provider, :model_name,
             :model_version, :prompt_id, :routing_version, :decision, :reason_code, :free_text,
             :final_content_hash, CAST(:diff AS JSONB), :latency_ms_from_open, :oe_ref, :prev_hash, :hash)"""),
        params,
    )
    return row


# --------------------------------------------------------------------------- content
def build_suggestion_content(review: Dict[str, Any]) -> Dict[str, Any]:
    """Whitelist projection of an ast_rules.review_isolate() result.
    Excludes isolate id, organism name and every patient/specimen identifier."""
    screen = {
        c: {"screen": v["screen"], "suspected": v["suspected"], "rule_id": v["rule_id"],
            "evidence": [dict(e) for e in v.get("evidence", [])]}
        for c, v in (review.get("mdro_screen") or {}).items() if v["screen"] != "not_applicable"
    }
    findings = [
        {k: f.get(k) for k in ("rule_id", "kind", "antibiotic", "mdro_class", "message_zh", "message_en")}
        for f in review.get("findings", [])
    ]
    return {
        "rule_version": review.get("rule_version"),
        "breakpoint_version": review.get("breakpoint_version"),
        "findings": findings,
        "mdro_screen": screen,
        "status": PENDING_ZH,
    }


def compute_diff(before: Any, after: Any, path: str = "") -> List[Dict[str, Any]]:
    """Field-level diff [{path, before, after}] over nested dict/list content."""
    if isinstance(before, dict) and isinstance(after, dict):
        out: List[Dict[str, Any]] = []
        for k in sorted(set(before) | set(after)):
            out.extend(compute_diff(before.get(k), after.get(k), f"{path}.{k}" if path else str(k)))
        return out
    if isinstance(before, list) and isinstance(after, list) and len(before) == len(after):
        out = []
        for i, (b, a) in enumerate(zip(before, after)):
            out.extend(compute_diff(b, a, f"{path}[{i}]"))
        return out
    return [] if before == after else [{"path": path, "before": before, "after": after}]


# --------------------------------------------------------------------------- API
def create_task_from_review(
    db: Session,
    review: Dict[str, Any],
    *,
    task_type: str = "AST_REVIEW",
    created_by: Actor = SYSTEM_ACTOR,
    subject_ref: Optional[str] = None,
    known_identifiers: Sequence[Any] = (),
    trace_id: Optional[str] = None,
    priority: int = 3,
    model_provider: Optional[str] = None,
    model_name: Optional[str] = None,
    prompt_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Rule result -> de_task + ai_suggestion; moves new -> ai_prechecked (system)."""
    _require_pg(db)
    if task_type not in TASK_TYPES:
        raise _err("VALIDATION_ERROR", 422, f"Unsupported task_type {task_type}.", f"不支援的任務類型：{task_type}")
    ref = subject_ref or new_subject_ref()
    if scan_safe_harbor(ref, known_identifiers)["blocked"]:
        raise _err("VALIDATION_ERROR", 422, "subject_ref must be an opaque pseudonym (no identifiers).",
                   "subject_ref 必須是不含識別資訊的隨機假名。")
    content = build_suggestion_content(review)
    scan = scan_safe_harbor(content, known_identifiers)
    if scan["blocked"]:
        raise _err("PHI_DETECTED_IN_FEEDBACK", 422, "Suggestion content appears to contain identifiers.",
                   "建議內容疑似含識別資訊，已拒絕寫入。", details={"categories": sorted(scan["hits"])})
    task_id, sugg_id = str(uuid.uuid4()), str(uuid.uuid4())
    findings = content["findings"]
    rule_id = findings[0]["rule_id"] if findings else "MDRO-SCREEN"
    db.execute(
        text("""INSERT INTO agent_meta.de_task (task_id, task_type, status, priority, subject_ref, subject_type,
                required_role, created_by, trace_id)
                VALUES (CAST(:t AS UUID), :tt, 'new', :p, :ref, 'micro_case', 'results', :cb, :tr)"""),
        {"t": task_id, "tt": task_type, "p": priority, "ref": ref, "cb": created_by.user_id,
         "tr": trace_id or uuid.uuid4().hex},
    )
    db.execute(
        text("""INSERT INTO agent_meta.ai_suggestion (suggestion_id, task_id, kind, rule_id, rule_version,
                breakpoint_version, model_provider, model_name, prompt_id, content, content_hash, confidence, disclaimers)
                VALUES (CAST(:s AS UUID), CAST(:t AS UUID), :k, :r, :rv, :bv, :mp, :mn, :pi, CAST(:c AS JSONB), :h,
                'rule', CAST(:d AS JSONB))"""),
        {"s": sugg_id, "t": task_id, "k": "ast_discrepancy" if task_type == "AST_REVIEW" else "mdro_screen",
         "r": rule_id, "rv": content["rule_version"], "bv": content["breakpoint_version"],
         "mp": model_provider, "mn": model_name, "pi": prompt_id,
         "c": json.dumps(content, ensure_ascii=False), "h": content_hash(content),
         "d": json.dumps({"zh": DISCLAIMER_ZH, "en": DISCLAIMER_EN, "status": PENDING_ZH}, ensure_ascii=False)},
    )
    db.execute(
        text("UPDATE agent_meta.de_task SET status='ai_prechecked', ai_result_id=CAST(:s AS UUID), "
             "version = version + 1 WHERE task_id = CAST(:t AS UUID)"),
        {"s": sugg_id, "t": task_id},
    )
    _audit(db, created_by, "TASK_CREATE", "SUCCESS",
           {"task_id": task_id, "suggestion_id": sugg_id, "task_type": task_type, "rule_id": rule_id,
            "rule_version": content["rule_version"], "to": "ai_prechecked"}, tier=0)
    db.commit()
    return {"task_id": task_id, "suggestion_id": sugg_id, "subject_ref": ref, "status": "ai_prechecked",
            "rule_id": rule_id, "suggestion_hash": content_hash(content)}


def assign_task(db: Session, task_id: str, actor: Actor, assignee_user_id: str) -> Dict[str, Any]:
    _require_pg(db)
    summary = {"task_id": task_id, "assignee": assignee_user_id}
    if actor.actor_type == "human" and not actor.has_any_role(DECIDE_ROLES):
        _deny(db, actor, "TASK_ASSIGN", _err("RBAC_FORBIDDEN", 403, "Role not permitted.", "目前角色權限不足。"), summary)
    task = _get_task(db, task_id, lock=True)
    _check_transition(db, actor, "TASK_ASSIGN", task, "assigned", summary)
    _set_status(db, task, "assigned", assignee_user_id)
    _audit(db, actor, "TASK_ASSIGN", "SUCCESS", {**summary, "from": task["status"], "to": "assigned"}, tier=0)
    db.commit()
    return {"task_id": task_id, "status": "assigned"}


def open_task(db: Session, task_id: str, actor: Actor) -> Dict[str, Any]:
    """assigned -> in_review; writes a 'viewed' event (lets us measure instant-accept behaviour)."""
    _require_pg(db)
    summary = {"task_id": task_id}
    _require_human_role(db, actor, DECIDE_ROLES, "TASK_OPEN", summary)
    task = _get_task(db, task_id, lock=True)
    _check_transition(db, actor, "TASK_OPEN", task, "in_review", summary)
    sugg = _get_suggestion(db, task)
    ev = _insert_event(db, task=task, suggestion=sugg, actor=actor, kind="viewed")
    _set_status(db, task, "in_review")
    _audit(db, actor, "TASK_OPEN", "SUCCESS", {**summary, "feedback_event_id": ev["event_id"], "to": "in_review"}, tier=0)
    db.commit()
    return {"task_id": task_id, "status": "in_review", "event_id": ev["event_id"]}


def decide_task(
    db: Session,
    task_id: str,
    actor: Actor,
    decision: str,
    *,
    reason_code: Optional[str] = None,
    free_text: Optional[str] = None,
    modified_content: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Human accept / modify / reject of the AI suggestion."""
    _require_pg(db)
    t0 = time.monotonic()
    summary: Dict[str, Any] = {"task_id": task_id, "decision": decision, "reason_code": reason_code}
    _require_human_role(db, actor, DECIDE_ROLES, "TASK_DECISION", summary)
    if decision not in DECISIONS:
        _deny(db, actor, "TASK_DECISION", _err("VALIDATION_ERROR", 422, "decision must be accept, modify or reject.",
              "decision 必須是 accept、modify 或 reject。"), summary)
    if decision in ("modify", "reject") and not reason_code:
        _deny(db, actor, "TASK_DECISION", _err("REASON_CODE_REQUIRED", 422,
              f"reason_code is required for {decision}.", f"{decision} 必須填寫 reason_code。"), summary)
    if reason_code and reason_code not in REASON_CODES[decision]:
        _deny(db, actor, "TASK_DECISION", _err("VALIDATION_ERROR", 422,
              f"reason_code {reason_code} is not valid for {decision}.", f"reason_code {reason_code} 不適用於 {decision}。"), summary)
    if decision == "modify" and not isinstance(modified_content, dict):
        _deny(db, actor, "TASK_DECISION", _err("VALIDATION_ERROR", 422, "modify requires modified_content.",
              "modify 必須提供 modified_content。"), summary)
    task = _get_task(db, task_id, lock=True)
    to_status = {"accept": "accepted", "modify": "modified", "reject": "rejected"}[decision]
    _check_transition(db, actor, "TASK_DECISION", task, to_status, summary)
    sugg = _get_suggestion(db, task)
    diff = final_hash = None
    if decision == "modify":
        diff = compute_diff(sugg["content"], modified_content)
        final_hash = content_hash(modified_content)
    _scan_or_reject(db, actor, "TASK_DECISION", summary, free_text=free_text, diff=diff)
    # time from the actor's most recent 'viewed' event (None if unavailable)
    viewed = db.execute(
        text("SELECT occurred_at FROM agent_meta.feedback_event WHERE task_id = CAST(:t AS UUID) AND kind='viewed' "
             "AND actor_user_id = :u ORDER BY seq DESC LIMIT 1"), {"t": task_id, "u": actor.user_id}).first()
    latency = max(0, int((datetime.now(timezone.utc) - viewed[0]).total_seconds() * 1000)) if viewed else None
    ev = _insert_event(db, task=task, suggestion=sugg, actor=actor, kind="decision", decision=decision,
                       reason_code=reason_code, free_text=free_text, final_content_hash=final_hash, diff=diff,
                       latency_ms=latency)
    _set_status(db, task, to_status)
    _audit(db, actor, "TASK_DECISION", "SUCCESS",
           {"task_id": task_id, "feedback_event_id": ev["event_id"], "decision": decision, "reason_code": reason_code,
            "rule_id": sugg["rule_id"], "rule_version": sugg["rule_version"], "suggestion_hash": sugg["content_hash"],
            "to": to_status}, duration_ms=int((time.monotonic() - t0) * 1000))
    db.commit()
    return {"task_id": task_id, "status": to_status, "event_id": ev["event_id"], "hash": ev["hash"]}


def sign_task(db: Session, task_id: str, actor: Actor, *, free_text: Optional[str] = None,
              oe_ref: Optional[str] = None) -> Dict[str, Any]:
    """Internal sign-off of the review conclusion. Does NOT change anything in OE."""
    _require_pg(db)
    summary = {"task_id": task_id}
    _require_human_role(db, actor, SIGN_ROLES, "TASK_SIGN", summary)
    task = _get_task(db, task_id, lock=True)
    _check_transition(db, actor, "TASK_SIGN", task, "signed", summary)
    _scan_or_reject(db, actor, "TASK_SIGN", summary, free_text=free_text, oe_ref=oe_ref)
    sugg = _get_suggestion(db, task)
    ev = _insert_event(db, task=task, suggestion=sugg, actor=actor, kind="sign", free_text=free_text, oe_ref=oe_ref)
    _set_status(db, task, "signed")
    _audit(db, actor, "TASK_SIGN", "SUCCESS", {**summary, "feedback_event_id": ev["event_id"], "to": "signed"})
    db.commit()
    return {"task_id": task_id, "status": "signed", "event_id": ev["event_id"]}


def close_task(db: Session, task_id: str, actor: Actor) -> Dict[str, Any]:
    """rejected -> closed (human) or signed -> closed (human/system)."""
    _require_pg(db)
    summary = {"task_id": task_id}
    if actor.actor_type == "ai":
        _require_human_role(db, actor, DECIDE_ROLES, "TASK_CLOSE", summary)
    if actor.actor_type == "human" and not actor.has_any_role(DECIDE_ROLES):
        _deny(db, actor, "TASK_CLOSE", _err("RBAC_FORBIDDEN", 403, "Role not permitted.", "目前角色權限不足。"), summary)
    task = _get_task(db, task_id, lock=True)
    if actor.actor_type == "system" and task["status"] != "signed":
        _deny(db, actor, "TASK_CLOSE", _err("INVALID_STATE_TRANSITION", 409, "System may only close signed tasks.",
              "系統只能結案已簽核的任務。"), summary)
    _check_transition(db, actor, "TASK_CLOSE", task, "closed", summary)
    _set_status(db, task, "closed")
    _audit(db, actor, "TASK_CLOSE", "SUCCESS", {**summary, "from": task["status"], "to": "closed"}, tier=0)
    db.commit()
    return {"task_id": task_id, "status": "closed"}


def escalate_task(db: Session, task_id: str, actor: Actor, *, reason_code: Optional[str] = None) -> Dict[str, Any]:
    _require_pg(db)
    summary = {"task_id": task_id, "reason_code": reason_code}
    if actor.actor_type == "human" and not actor.has_any_role(DECIDE_ROLES):
        _deny(db, actor, "TASK_ESCALATE", _err("RBAC_FORBIDDEN", 403, "Role not permitted.", "目前角色權限不足。"), summary)
    task = _get_task(db, task_id, lock=True)
    _check_transition(db, actor, "TASK_ESCALATE", task, "escalated", summary)
    sugg = _get_suggestion(db, task)
    ev = _insert_event(db, task=task, suggestion=sugg, actor=actor, kind="escalation", reason_code=reason_code)
    _set_status(db, task, "escalated")
    _audit(db, actor, "TASK_ESCALATE", "SUCCESS", {**summary, "feedback_event_id": ev["event_id"], "to": "escalated"})
    db.commit()
    return {"task_id": task_id, "status": "escalated", "event_id": ev["event_id"]}


def list_events(db: Session, task_id: str) -> List[Dict[str, Any]]:
    rows = db.execute(
        text("SELECT seq, event_id, kind, actor_type, actor_user_id, decision, reason_code, free_text, diff, "
             "subject_ref, prev_hash, hash, latency_ms_from_open FROM agent_meta.feedback_event "
             "WHERE task_id = CAST(:t AS UUID) ORDER BY seq"), {"t": task_id}).mappings().all()
    return [dict(r) for r in rows]
