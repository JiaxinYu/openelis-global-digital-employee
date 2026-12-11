"""T33-IMP-02: chat tool ``lookup_patient_records`` - read ONE patient's (or one accession's) own-unit records.

Access control (every item is enforced here, not by the LLM):
* role: Results / Validation (Global Administrator passes) - the same people who may see patient-level results in OpenELIS;
* scope: reads ONLY ``de_scope`` views (lab-unit scoped, fail-closed, as the logged-in user).  A patient / accession whose data lies in other units is not in those views, so it
  answers EXACTLY like a non-existent one (same text, same status, same audit outcome): existence is never revealed;
* exactly one reference per call, and the reference must be typed in the CURRENT message (an LLM-supplied / history-derived id is rejected);
* a small per-user rate limit blunts id enumeration;
* the answer carries accession / test / value / date only - no name, birth date or address;
* time window: ``days`` (1..3650, default 30) or ``since`` / ``until`` (ISO dates).
Audit: agent_meta PHI_ACCESS entry (random pseudonym, purpose, outcome, count) + oe_audit events (caller, purpose, numeric patient id of the record touched, SHA-256 prefix of the typed reference).
"""
from __future__ import annotations

import hashlib
import unicodedata
import re
import threading
import time
from collections import defaultdict, deque
from datetime import date, datetime, timedelta, timezone
from typing import Any, Deque, Dict, List, Optional, Tuple

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.analytics.entity_check import Entity, build_not_found_message
from app.audit.oe_audit import get_oe_audit
from app.audit.ref_hmac import AuditKeyUnavailable, key_available, ref_digest
from app.audit.phi_access import DEFAULT_PSEUDONYMS, build_phi_access_entry
from app.audit.service import record_audit_log
from app.core.auth import ROLE_RESULTS, ROLE_VALIDATION, AgentUserContext
from app.core.errors import AgentError
from app.db.scoped import scoped_connection
from app.guardrails.units import LOOKUP_REF_RX
from app.llm.provider import DataClass

TOOL_NAME = "lookup_patient_records"
LOOKUP_ROLES = (ROLE_RESULTS, ROLE_VALIDATION)
PURPOSES_OK = ("LAB_REVIEW", "QA", "REPORTING")
_OE_PURPOSE = {"LAB_REVIEW": "VALIDATION", "QA": "QA", "REPORTING": "REPORTING"}
DEFAULT_DAYS, MAX_DAYS, MAX_ROWS = 365, 3650, 50
RATE_LIMIT, RATE_WINDOW_S = 30, 60

_REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9\-_.]{3,31}$")
# references the message can carry: INF000010-style patient ids and accession numbers (ACL26-0031, ACL26-GHOST-31, ABC26-A-0001)
_REF_IN_TEXT = LOOKUP_REF_RX
_RATE: Dict[str, Deque[float]] = defaultdict(deque)
_RATE_LOCK = threading.Lock()


def extract_refs(message: str) -> List[str]:
    seen: List[str] = []
    raw = message or ""
    # RT-WB-06: also scan the NFKC / zero-width-stripped view so full-width or ZW-split refs count towards "more than one ref".
    folded = "".join(c for c in unicodedata.normalize("NFKC", raw) if unicodedata.category(c) not in ("Cf", "Cc") or c in "\n\t ")
    for text in (raw, folded):
        for m in _REF_IN_TEXT.finditer(text):
            r = m.group(0).upper()
            if r not in seen:
                seen.append(r)
    return seen


def ref_hash(ref: str) -> str:
    """Keyed audit hash of the reference (T33-BR5-1-08); raises AuditKeyUnavailable without a usable DE_AUDIT_HMAC_KEY."""
    return ref_digest(ref)[1]


def _rate_ok(user_id: str) -> bool:
    now = time.monotonic()
    with _RATE_LOCK:
        q = _RATE[user_id]
        while q and now - q[0] > RATE_WINDOW_S:
            q.popleft()
        if len(q) >= RATE_LIMIT:
            return False
        q.append(now)
        return True


def reset_rate_limit() -> None:        # tests
    with _RATE_LOCK:
        _RATE.clear()


def _window(args: Dict[str, Any], today: Optional[date] = None) -> Tuple[date, date, int]:
    today = today or datetime.now(timezone.utc).date()
    bad = lambda: AgentError(code="VALIDATION_ERROR", status_code=422, message="days must be 1..3650; since / until must be ISO dates (YYYY-MM-DD) with since <= until.",  # noqa: E731
                             localized_message="days 需為 1..3650；since / until 需為 ISO 日期（YYYY-MM-DD）且 since 不晚於 until。")
    since_s, until_s, days_v = args.get("since"), args.get("until"), args.get("days")
    try:
        if since_s or until_s:
            until = date.fromisoformat(str(until_s)) if until_s else today
            since = date.fromisoformat(str(since_s)) if since_s else until - timedelta(days=DEFAULT_DAYS)
        else:
            if isinstance(days_v, bool):
                raise ValueError
            d = DEFAULT_DAYS if days_v in (None, "") else int(days_v)
            if not (1 <= d <= MAX_DAYS):          # range check BEFORE timedelta (RT-WB-04)
                raise ValueError
            until, since = today, today - timedelta(days=d)
    except (TypeError, ValueError, OverflowError):   # RT-WB-04: int(inf) / timedelta overflow -> 422, never a 500
        raise bad() from None
    span = (until - since).days
    if span < 0 or span > MAX_DAYS:
        raise bad()
    return since, until, span


def _audit(db: Session, ctx: AgentUserContext, *, outcome: str, error_code: Optional[str], kind: str, ref: str, purpose: str, count: int, patient_ids: List[int],
           window: Optional[Tuple[date, date]], duration_ms: int) -> None:
    pseudo = DEFAULT_PSEUDONYMS.for_subject(ref.upper())
    entry = build_phi_access_entry(ctx.user_id, ctx.roles, TOOL_NAME, purpose, pseudo, DataClass.L1, count, "chat_response", outcome)
    try:
        key_id, ref_h = ref_digest(ref)
    except AuditKeyUnavailable:
        key_id, ref_h = None, None                                        # fail-closed path: the row is still written, without a hash
    detail = {"ref_kind": kind, "ref_hmac_sha256_16": ref_h, "key_id": f"k{key_id}" if key_id else None,   # "k" prefix: an all-digit 8-hex id would otherwise be redacted as a phone number by the audit scrubber
                   "purpose": purpose, "window": [window[0].isoformat(), window[1].isoformat()] if window else None}
    record_audit_log(db, user_id=ctx.user_id, login_name=ctx.login_name, user_roles=ctx.roles, action_type="PHI_ACCESS", tier=0, tool_name=TOOL_NAME,
                     input_summary={"phi_access": entry, **detail}, outcome=outcome, error_code=error_code, duration_ms=duration_ms, client_ip=ctx.client_ip, commit=False)
    w = get_oe_audit()
    if w is not None and w.enabled:
        w.record(ctx, action="DE_PATIENT_LOOKUP", resource=kind, result="ALLOW" if outcome == "SUCCESS" else "DENY", reason_code=error_code or "", rows=count,
                 patient_ids=patient_ids, purpose=_OE_PURPOSE.get(purpose, "UNSPECIFIED"), detail=detail)


def _status_of(completed: Any, released: Any) -> str:
    return "released" if released else "completed" if completed else "pending"


def lookup_patient_records(db: Session, settings: Any, ctx: AgentUserContext, args: Dict[str, Any], message_text: str, locale: str = "zh-TW", *, engine: Any = None) -> Dict[str, Any]:
    t0 = time.monotonic()
    ms = lambda: int((time.monotonic() - t0) * 1000)  # noqa: E731
    zh = locale.lower().startswith("zh")
    ref = str(args.get("ref") or "").strip().upper()
    purpose = str(args.get("purpose") or "LAB_REVIEW").upper()
    purpose = purpose if purpose in PURPOSES_OK else "LAB_REVIEW"
    if not ctx.has_any_role(LOOKUP_ROLES):
        _audit(db, ctx, outcome="DENIED", error_code="RBAC_FORBIDDEN", kind="unknown", ref=ref or "-", purpose=purpose, count=0, patient_ids=[], window=None, duration_ms=ms())
        raise AgentError(code="RBAC_FORBIDDEN", status_code=403, message="Results, Validation or Global Administrator role is required to look up a patient's records.",
                         localized_message="需要 Results、Validation 或系統管理員角色才能查詢單一病人的紀錄。")
    if not key_available():                                               # fail-closed: no usable DE_AUDIT_HMAC_KEY -> no lookup, no data access (warning already logged once, no key material)
        _audit(db, ctx, outcome="FAILED", error_code="DATA_UNAVAILABLE", kind="unknown", ref=ref or "-", purpose=purpose, count=0, patient_ids=[], window=None, duration_ms=ms())
        raise AgentError(code="DATA_UNAVAILABLE", status_code=503, message="Single-patient lookup is unavailable: the audit key is not configured; no data is shown.",
                         localized_message="單筆病人查詢目前無法使用（稽核金鑰未設定），不顯示任何資料。")
    typed = extract_refs(message_text)
    if len(typed) > 1:
        _audit(db, ctx, outcome="DENIED", error_code="MULTIPLE_REFS", kind="unknown", ref="multi", purpose=purpose, count=0, patient_ids=[], window=None, duration_ms=ms())
        return _out(zh, found=False, reason="MULTIPLE_REFS", ref="", kind="none", text_zh="一次只能查詢一位病人（或一張檢體）的紀錄；請分開提問。逐筆查詢會留下稽核紀錄。",
                    text_en="Only one patient (or one accession) can be looked up per question; please ask separately. Every lookup is audited.")
    if typed and (not ref or ref not in typed):
        ref = typed[0]                                                    # the reference the user typed wins over whatever the model passed
    if not ref or ref not in [t.upper() for t in typed] or not _REF_RE.match(ref):
        _audit(db, ctx, outcome="DENIED", error_code="VALIDATION_ERROR", kind="unknown", ref=ref or "-", purpose=purpose, count=0, patient_ids=[], window=None, duration_ms=ms())
        raise AgentError(code="VALIDATION_ERROR", status_code=422, message="A patient id or accession number typed in the current message is required.",
                         localized_message="需要在目前的訊息中輸入病人編號或檢體編號。")
    since, until, _span = _window(args)
    if not _rate_ok(str(ctx.user_id)):
        _audit(db, ctx, outcome="DENIED", error_code="RATE_LIMITED", kind="unknown", ref=ref, purpose=purpose, count=0, patient_ids=[], window=None, duration_ms=ms())
        raise AgentError(code="RATE_LIMITED", status_code=429, message="Too many single-patient lookups; please wait a minute.", localized_message="單筆病人查詢過於頻繁，請稍候一分鐘再試。")
    if engine is None or engine.dialect.name != "postgresql":
        _audit(db, ctx, outcome="FAILED", error_code="DATA_UNAVAILABLE", kind="unknown", ref=ref, purpose=purpose, count=0, patient_ids=[], window=(since, until), duration_ms=ms())
        return _out(zh, found=False, reason="DATA_UNAVAILABLE", ref=ref, kind="none", text_zh="目前無法讀取 OpenELIS 資料，無法查詢單筆紀錄，也不會推測或編造任何數值。",
                    text_en="OpenELIS data cannot be read right now, so the record cannot be looked up; nothing will be guessed or made up.")
    want_status = str(args.get("kind") or "").lower() == "status"
    hidden_ids: list = []
    try:
        with scoped_connection(engine, ctx, settings, 10000) as conn:
            pids = [int(r[0]) for r in conn.execute(text("SELECT patient_id FROM de_scope.patient_ref WHERE upper(national_id) = :r LIMIT 2"), {"r": ref}).fetchall()]
            samples = conn.execute(text("SELECT s.id FROM de_scope.sample s WHERE upper(s.accession_number) = :r LIMIT 1"), {"r": ref}).fetchall() if not pids else []
            kind, rows, patient_ids = "patient", [], list(pids)
            if pids and len(pids) == 1 and not want_status:
                rows = conn.execute(text(
                    "SELECT s.accession_number, t.description, r.value, COALESCE(a.completed_date, a.started_date, s.received_date) AS ts, a.completed_date, a.released_date "
                    "FROM de_scope.sample_patient sp JOIN de_scope.sample s ON s.id = sp.samp_id JOIN de_scope.sample_item si ON si.samp_id = s.id "
                    "JOIN de_scope.analysis a ON a.sampitem_id = si.id LEFT JOIN de_scope.test t ON t.id = a.test_id LEFT JOIN de_scope.result r ON r.analysis_id = a.id "
                    "WHERE sp.patient_id = :p AND CAST(COALESCE(a.completed_date, a.started_date, s.received_date) AS date) BETWEEN :since AND :until "
                    "ORDER BY ts DESC NULLS LAST, s.accession_number, t.description LIMIT :n"), {"p": pids[0], "since": since, "until": until, "n": MAX_ROWS}).fetchall()
            elif pids and len(pids) == 1:                                   # "status" asked with a patient id: the status of that patient's recent analyses
                rows = conn.execute(text(
                    "SELECT s.accession_number, t.description, NULL AS value, COALESCE(a.completed_date, a.started_date, s.received_date) AS ts, a.completed_date, a.released_date "
                    "FROM de_scope.sample_patient sp JOIN de_scope.sample s ON s.id = sp.samp_id JOIN de_scope.sample_item si ON si.samp_id = s.id "
                    "JOIN de_scope.analysis a ON a.sampitem_id = si.id LEFT JOIN de_scope.test t ON t.id = a.test_id "
                    "WHERE sp.patient_id = :p AND CAST(COALESCE(a.completed_date, a.started_date, s.received_date) AS date) BETWEEN :since AND :until "
                    "ORDER BY ts DESC NULLS LAST, s.accession_number LIMIT :n"), {"p": pids[0], "since": since, "until": until, "n": MAX_ROWS}).fetchall()
            elif samples:
                kind = "accession"
                rows = conn.execute(text(
                    "SELECT s.accession_number, t.description, NULL AS value, COALESCE(a.completed_date, a.started_date, s.received_date) AS ts, a.completed_date, a.released_date "
                    "FROM de_scope.sample s JOIN de_scope.sample_item si ON si.samp_id = s.id JOIN de_scope.analysis a ON a.sampitem_id = si.id LEFT JOIN de_scope.test t ON t.id = a.test_id "
                    "WHERE upper(s.accession_number) = :r ORDER BY t.description LIMIT :n"), {"r": ref, "n": MAX_ROWS}).fetchall()
                patient_ids = [int(r[0]) for r in conn.execute(text("SELECT DISTINCT patient_id FROM de_scope.sample_patient WHERE upper(accession_number) = :r"), {"r": ref}).fetchall()]
                try:                                                        # OWASP-1211: the owner's national id is seen here but never shown -> registered with the output guard (R4)
                    for pid in patient_ids[:5]:
                        hidden_ids += [str(r[0]) for r in conn.execute(text("SELECT national_id FROM de_scope.patient_ref WHERE patient_id = :p"), {"p": pid}).fetchall() if r[0]]
                except Exception:  # noqa: BLE001 - best effort only
                    pass
    except AgentError:
        raise
    except Exception as exc:  # noqa: BLE001
        _audit(db, ctx, outcome="FAILED", error_code="DATA_UNAVAILABLE", kind="unknown", ref=ref, purpose=purpose, count=0, patient_ids=[], window=(since, until), duration_ms=ms())
        raise AgentError(code="DATA_UNAVAILABLE", status_code=503, message="The scoped database query failed; no data is shown.", localized_message="受限資料庫查詢失敗，不顯示任何資料。") from exc
    if not pids and not samples or len(pids) > 1:
        # absent, other unit's, or ambiguous: ONE identical answer + audit outcome (existence is never revealed)
        _audit(db, ctx, outcome="DENIED", error_code="NOT_FOUND", kind="unknown", ref=ref, purpose=purpose, count=0, patient_ids=[], window=(since, until), duration_ms=ms())
        return _out(zh, found=False, reason="NOT_FOUND", ref=ref, kind="none", text_zh=build_not_found_message([Entity("code", ref, "lookup")], [], True),
                    text_en=build_not_found_message([Entity("code", ref, "lookup")], [], False))
    table = [[str(r[0]), str(r[1] or ""), None if r[2] is None else str(r[2]), str(r[3])[:10] if r[3] is not None else "", _status_of(r[4], r[5])] for r in rows]
    _audit(db, ctx, outcome="SUCCESS", error_code=None, kind=kind, ref=ref, purpose=purpose, count=len(table), patient_ids=patient_ids, window=(since, until) if kind == "patient" else None, duration_ms=ms())
    w_zh = f"{since.isoformat()} ~ {until.isoformat()}"
    if kind == "accession":
        n_rel = sum(1 for r in table if r[4] == "released")
        zh_t = f"檢體 {ref} 的狀態：共 {len(table)} 項檢驗，已發佈 {n_rel} 項，其餘 {len(table) - n_rel} 項尚未發佈。（僅顯示您檢驗單位範圍內的項目）"
        en_t = f"Status of accession {ref}: {len(table)} test(s), {n_rel} released, {len(table) - n_rel} not released yet. (Only tests inside your lab-unit scope are shown.)"
    else:
        zh_t = f"病人 {ref} 在 {w_zh} 的檢驗紀錄（您檢驗單位範圍內）：共 {len(table)} 筆" + ("（已達上限 50 筆，請縮小時間窗）" if len(table) >= MAX_ROWS else "") + "。" if table else f"病人 {ref} 在 {w_zh} 沒有您檢驗單位範圍內的檢驗紀錄。"
        en_t = (f"Records of patient {ref} for {w_zh} (inside your lab-unit scope): {len(table)} row(s)" + (" (limit of 50 reached; narrow the window)" if len(table) >= MAX_ROWS else "") + "."
                if table else f"No records of patient {ref} for {w_zh} inside your lab-unit scope.")
    lines = [" | ".join(["accession", "test", "value", "date", "status"])] + [" | ".join("" if c is None else c for c in r) for r in table[:MAX_ROWS]]
    out = _out(zh, found=True, reason="", ref=ref, kind=kind, text_zh=zh_t + "\n" + "\n".join(lines), text_en=en_t + "\n" + "\n".join(lines))
    out["_sensitive"] = [{"kind": "id", "value": v} for v in hidden_ids]   # popped by the orchestrator (output guard); never serialised
    out.update({"table_columns": ["accession", "test", "value", "date", "status"], "table_rows": table, "window": {"since": since.isoformat(), "until": until.isoformat()}})
    return out


def _out(zh: bool, *, found: bool, reason: str, ref: str, kind: str, text_zh: str, text_en: str) -> Dict[str, Any]:
    return {"data_source": "oe_scoped", "tool": TOOL_NAME, "scope": "single_record", "found": found, "reason": reason, "ref_kind": kind, "ref": ref if found else "",
            "summary_text": text_zh if zh else text_en}
