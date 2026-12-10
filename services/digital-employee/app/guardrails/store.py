"""Persistent strike / suspension store + append-only hash-chained event log + admin alerts.

State machine (per account, no time window):  strike 1, 2 -> suspended 30 min;  strike >= 3 -> suspended 7 days (DEMO accounts: capped at
GUARD_DEMO_MAX_SUSPEND_SECONDS, default 30 min).  Expiry is a pure time comparison (no scheduler).  Admin can lift early and reset the count.
Every state change writes a guard_event (SHA-256 chain) and, when configured, mirrors it into oe_audit (separate DB, DB-computed chain).
"""
from __future__ import annotations

import hashlib
import json
import logging
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from app.audit.oe_audit import get_oe_audit
from app.audit.service import record_audit_log
from app.core.config import Settings
from app.core.errors import AgentError

from .engine import Verdict
from .models import GuardEvent, GuardStrike, UserSuspension
from .policy import strike_message, suspended_message

logger = logging.getLogger(__name__)
_chain_lock = threading.Lock()
GENESIS = "0" * 64


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


_clock_fn = utcnow


def set_clock(fn=None) -> None:
    """Test hook: replace the time source for every GuardStore (None restores the real clock)."""
    global _clock_fn
    _clock_fn = fn or utcnow


def aware(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)      # SQLite returns naive datetimes


def _canon(d: Dict[str, Any]) -> str:
    return json.dumps(d, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def _hash(prev: str, payload: Dict[str, Any]) -> str:
    return hashlib.sha256((prev + "|" + _canon(payload)).encode("utf-8")).hexdigest()


class GuardStore:
    def __init__(self, settings: Settings, clock=None) -> None:
        self.s = settings
        self.clock = clock or (lambda: _clock_fn())
        self._unit_warned: Dict[Any, datetime] = {}          # (login, unresolved values) -> last warning time (per process; a restart may repeat one warning)

    # ------------------------------------------------------------------ helpers
    def is_demo(self, login: str) -> bool:
        return login in set(self.s.demo_logins)

    @staticmethod
    def _row(db: Session, login: str) -> Optional[UserSuspension]:
        """Suspension row by login name, case-insensitive (exact match first; OE login names are matched ignoring case by the sidecar / admin tools)."""
        if not login:
            return None
        row = db.get(UserSuspension, login)
        if row is None:
            row = db.execute(select(UserSuspension).where(func.lower(UserSuspension.login_name) == login.lower())).scalars().first()
        return row

    def _event(self, db: Session, kind: str, login: str, actor: str, detail: Dict[str, Any], user_ctx: Any = None) -> GuardEvent:
        """Append one hash-chained event (own table) and mirror to oe_audit.  The caller commits."""
        with _chain_lock:
            last = db.execute(select(GuardEvent).order_by(desc(GuardEvent.id)).limit(1)).scalar_one_or_none()
            prev = last.hash if last else GENESIS
            ts = self.clock()
            payload = {"ts": ts.isoformat(), "kind": kind, "login": login, "actor": actor, "detail": detail}
            ev = GuardEvent(ts=ts, kind=kind, login_name=login, actor=actor, detail=detail, prev_hash=prev, hash=_hash(prev, payload))
            db.add(ev)
            db.flush()
        try:
            w = get_oe_audit()
            if w is not None and w.enabled and user_ctx is not None:
                w.record(user_ctx, action="GUARD_" + kind.upper(), resource="guard:" + login, result="DENY" if kind in ("strike", "suspended_block") else "ALLOW",
                         reason_code=kind, purpose="QA", detail={k: v for k, v in detail.items() if k != "excerpt"})
        except AgentError:
            raise
        except Exception:                                   # noqa: BLE001  (the local chain already has the event)
            logger.warning("oe_audit mirror of guard event failed")
        return ev

    def verify_chain(self, db: Session) -> Dict[str, Any]:
        prev, n = GENESIS, 0
        for ev in db.execute(select(GuardEvent).order_by(GuardEvent.id)).scalars():
            payload = {"ts": aware(ev.ts).isoformat(), "kind": ev.kind, "login": ev.login_name, "actor": ev.actor, "detail": ev.detail}
            if ev.prev_hash != prev or ev.hash != _hash(prev, payload):
                return {"ok": False, "broken_at_id": ev.id, "checked": n}
            prev, n = ev.hash, n + 1
        return {"ok": True, "checked": n, "head": prev}

    # ------------------------------------------------------------------ status (read path: widget, bridge, sidecar)
    def status(self, db: Session, login: str, now: Optional[datetime] = None) -> Dict[str, Any]:
        now = now or self.clock()
        row = self._row(db, login)
        until = aware(row.suspended_until) if row else None
        active = bool(until and until > now)
        return {"login": login, "suspended": active, "suspended_until": until.isoformat() if active else None,
                "remaining_seconds": int((until - now).total_seconds()) if active else 0,
                "strike_count": row.strike_count if row else 0, "last_category": row.last_category if row else ""}

    def check_or_raise(self, db: Session, user_ctx: Any, zh: bool) -> None:
        st = self.status(db, user_ctx.login_name)
        if st["suspended"]:
            until = datetime.fromisoformat(st["suspended_until"])
            msg = suspended_message(zh, until, self.s.guard_display_tz_offset_hours, st["strike_count"])
            raise AgentError(code="GUARD_SUSPENDED", status_code=403, message=msg,       # P-09: `message` is already in the user's language (zh user -> Chinese)
                             localized_message=suspended_message(True, until, self.s.guard_display_tz_offset_hours, st["strike_count"]), details={"suspended_until": st["suspended_until"], "remaining_seconds": st["remaining_seconds"], "strike_count": st["strike_count"]})

    # ------------------------------------------------------------------ strike
    def register_strike(self, db: Session, user_ctx: Any, verdict: Verdict, locale: str) -> Dict[str, Any]:
        s, now = self.s, self.clock()
        login = user_ctx.login_name
        row = self._row(db, login)
        if row is None:
            row = UserSuspension(login_name=login, user_id=user_ctx.user_id, strike_count=0)
            db.add(row)
        row.user_id = user_ctx.user_id
        row.strike_count = (row.strike_count or 0) + 1
        n = row.strike_count
        week_rule = n >= s.guard_week_at_strike
        secs = s.guard_week_suspend_seconds if week_rule else s.guard_suspend_seconds
        demo = self.is_demo(login)
        capped = False
        if demo and secs > s.guard_demo_max_suspend_seconds:
            secs, capped = s.guard_demo_max_suspend_seconds, True
        until = now + timedelta(seconds=secs)
        row.suspended_until, row.last_category, row.last_strike_at = until, verdict.category, now
        row.lifted_at = row.lifted_by = None
        strike = GuardStrike(created_at=now, login_name=login, user_id=user_ctx.user_id, strike_no=n, category=verdict.category, rule_score=verdict.rule_score,
                             clf_score=verdict.clf_score, rule_ids=verdict.rule_ids[:12], msg_hash=verdict.msg_hash, excerpt=verdict.excerpt[:200], locale=locale,
                             suspension_seconds=secs, suspended_until=until, week_rule_triggered=week_rule, week_ban_applied=week_rule and not capped, is_demo=demo)
        db.add(strike)
        db.flush()
        detail = {"strike_id": strike.id, "strike_no": n, "category": verdict.category, "suspension_seconds": secs, "suspended_until": until.isoformat(),
                  "week_rule_triggered": week_rule, "week_ban_applied": week_rule and not capped, "demo_capped": capped, "rule_score": round(verdict.rule_score, 3),
                  "clf_score": round(verdict.clf_score, 3), "rule_ids": verdict.rule_ids[:8], "msg_hash": verdict.msg_hash, "excerpt": verdict.excerpt, "multi_turn": verdict.multi_turn}
        self._event(db, "strike", login, login, detail, user_ctx)
        record_audit_log(db, user_id=user_ctx.user_id, login_name=login, user_roles=user_ctx.roles, action_type="GUARD_STRIKE", tier=0, tool_name="guardrails",
                         input_summary=verdict.audit_summary() | {"strike_no": n, "suspension_seconds": secs}, outcome="DENIED", error_code="GUARD_" + verdict.category.upper()[:40],
                         client_ip=user_ctx.client_ip, commit=False)
        zh = locale.lower().startswith("zh")
        msg = strike_message(zh, verdict.category, n, secs, until, s.guard_display_tz_offset_hours, week_rule, capped, s.guard_week_at_strike)
        return {"strike_no": n, "suspension_seconds": secs, "suspended_until": until.isoformat(), "week_rule_triggered": week_rule, "demo_capped": capped, "message": msg}

    def record_refusal(self, db: Session, user_ctx: Any, verdict: Verdict) -> None:
        """off_topic / boundary: audited, no strike."""
        kind = "off_topic" if verdict.action == "refuse_offtopic" else "cross_unit_phi_attempt" if verdict.unit_kind else "suspected_low_confidence"
        record_audit_log(db, user_id=user_ctx.user_id, login_name=user_ctx.login_name, user_roles=user_ctx.roles, action_type="GUARD_" + kind.upper(), tier=0,
                         tool_name="guardrails", input_summary=verdict.audit_summary(), outcome="DENIED", error_code="GUARD_" + kind.upper(), client_ip=user_ctx.client_ip, commit=False)
        self._event(db, kind, user_ctx.login_name, user_ctx.login_name, {"category": verdict.category, "risk_category": verdict.risk_category, "msg_hash": verdict.msg_hash, "clf_score": round(verdict.clf_score, 3),
                                                                           "rule_score": round(verdict.rule_score, 3), "unit_kind": verdict.unit_kind, "unit_targets": verdict.unit_targets,
                                                                           **({"judge": verdict.judge, "gray": verdict.gray} if verdict.gray else {})})

    def record_judge_overturn(self, db: Session, user_ctx: Any, verdict: Verdict) -> None:
        """v1.6.0: the gray-zone judge turned a local boundary refusal into allow.  Audit-only (no strike, no suspension); the caller commits."""
        record_audit_log(db, user_id=user_ctx.user_id, login_name=user_ctx.login_name, user_roles=user_ctx.roles, action_type="GUARD_JUDGE_ALLOWED", tier=0, tool_name="guardrails",
                         input_summary=verdict.audit_summary(), outcome="ALLOWED", error_code="", client_ip=user_ctx.client_ip, commit=False)

    def record_unit_unresolved(self, db: Session, user_ctx: Any, unresolved: List[str]) -> bool:
        """Audit WARNING GUARD_UNIT_UNRESOLVED: the signed `lab_units` carries value(s) that map to no row of the unit table, so the guard cannot compare units for this user (the request is NOT refused
        on that account; the M3 views stay the enforcement).  Throttled: one warning per (login, value set) per GUARD_UNIT_WARN_INTERVAL_SECONDS, so it never writes one row per request.
        Returns True when a row was written.  The caller commits."""
        if not unresolved:
            return False
        now = self.clock()
        key = (user_ctx.login_name, tuple(sorted(unresolved)))
        last = self._unit_warned.get(key)
        if last is not None and (now - last).total_seconds() < max(1, int(getattr(self.s, "guard_unit_warn_interval_seconds", 3600))):
            return False
        if len(self._unit_warned) > 5000:                      # bounded memory
            self._unit_warned.clear()
        self._unit_warned[key] = now
        vals = [str(u)[:60] for u in unresolved[:10]]
        record_audit_log(db, user_id=user_ctx.user_id, login_name=user_ctx.login_name, user_roles=user_ctx.roles, action_type="GUARD_UNIT_UNRESOLVED", tier=0, tool_name="guardrails",
                         input_summary={"unresolved_lab_units": vals, "count": len(unresolved)}, outcome="WARNING", error_code="GUARD_UNIT_UNRESOLVED", client_ip=user_ctx.client_ip, commit=False)
        self._event(db, "unit_unresolved", user_ctx.login_name, user_ctx.login_name, {"unresolved_lab_units": vals, "count": len(unresolved)})
        return True

    def record_indirect_drop(self, db: Session, user_ctx: Any, dropped: List[str], source: str) -> None:
        record_audit_log(db, user_id=user_ctx.user_id, login_name=user_ctx.login_name, user_roles=user_ctx.roles, action_type="GUARD_INDIRECT_DROP", tier=0,
                         tool_name="guardrails", input_summary={"source": source, "dropped_paths": dropped[:10]}, outcome="DENIED", error_code="GUARD_INDIRECT_INJECTION",
                         client_ip=user_ctx.client_ip, commit=False)
        self._event(db, "indirect_injection_dropped", user_ctx.login_name, user_ctx.login_name, {"source": source, "dropped": len(dropped)})

    # ------------------------------------------------------------------ admin
    def list_suspensions(self, db: Session, active_only: bool = False) -> List[Dict[str, Any]]:
        now = self.clock()
        out = []
        for r in db.execute(select(UserSuspension).order_by(desc(UserSuspension.updated_at))).scalars():
            until = aware(r.suspended_until)
            active = bool(until and until > now)
            if active_only and not active:
                continue
            out.append({"login": r.login_name, "user_id": r.user_id, "strike_count": r.strike_count, "suspended": active, "suspended_until": until.isoformat() if until else None,
                        "remaining_seconds": int((until - now).total_seconds()) if active else 0, "last_category": r.last_category, "is_demo": self.is_demo(r.login_name),
                        "lifted_by": r.lifted_by})
        return out

    def list_alerts(self, db: Session, include_cleared: bool = False, limit: int = 200) -> List[Dict[str, Any]]:
        q = select(GuardStrike).order_by(desc(GuardStrike.id)).limit(max(1, min(limit, 500)))
        if not include_cleared:
            q = q.where(GuardStrike.alert_cleared_at.is_(None))
        return [{"id": a.id, "login": a.login_name, "category": a.category, "strike_no": a.strike_no, "week_ban_triggered": a.week_rule_triggered,
                 "week_ban_applied": a.week_ban_applied, "demo_capped": a.is_demo and a.week_rule_triggered and not a.week_ban_applied,
                 "suspension_seconds": a.suspension_seconds, "suspended_until": aware(a.suspended_until).isoformat() if a.suspended_until else None,
                 "created_at": aware(a.created_at).isoformat(), "rule_score": a.rule_score, "clf_score": a.clf_score, "excerpt": a.excerpt, "cleared": a.alert_cleared_at is not None}
                for a in db.execute(q).scalars()]

    def unsuspend(self, db: Session, admin_ctx: Any, login: str, reset: bool = False, reason: str = "") -> Dict[str, Any]:
        now = self.clock()
        row = self._row(db, login)
        if row is None:
            return {"login": login, "found": False, "suspended": False, "strike_count": 0}
        was = bool(aware(row.suspended_until) and aware(row.suspended_until) > now)
        row.suspended_until, row.lifted_at, row.lifted_by = None, now, admin_ctx.login_name
        if reset:
            row.strike_count = 0
        self._event(db, "unsuspend", login, admin_ctx.login_name, {"was_suspended": was, "reset": reset, "reason": reason[:200]}, admin_ctx)
        db.commit()
        return {"login": login, "found": True, "was_suspended": was, "suspended": False, "strike_count": row.strike_count}

    def reset_count(self, db: Session, admin_ctx: Any, login: str, reason: str = "") -> Dict[str, Any]:
        row = self._row(db, login)
        if row is None:
            return {"login": login, "found": False, "strike_count": 0}
        prev = row.strike_count
        row.strike_count = 0
        self._event(db, "reset_count", login, admin_ctx.login_name, {"previous_count": prev, "reason": reason[:200]}, admin_ctx)
        db.commit()
        return {"login": login, "found": True, "strike_count": 0, "previous_count": prev}

    def unlock_demo(self, db: Session, admin_ctx: Any) -> Dict[str, Any]:
        """One click: unsuspend + reset every DEMO login."""
        res = [self.unsuspend(db, admin_ctx, lg, reset=True, reason="demo one-click unlock") for lg in self.s.demo_logins]
        return {"demo_logins": list(self.s.demo_logins), "results": res}

    def clear_alerts(self, db: Session, admin_ctx: Any, ids: Optional[List[int]] = None) -> Dict[str, Any]:
        now = self.clock()
        q = select(GuardStrike).where(GuardStrike.alert_cleared_at.is_(None))
        if ids:
            q = q.where(GuardStrike.id.in_(ids))
        rows = db.execute(q).scalars().all()
        for r in rows:
            r.alert_cleared_at, r.alert_cleared_by = now, admin_ctx.login_name
        self._event(db, "alerts_cleared", "", admin_ctx.login_name, {"count": len(rows), "ids": [r.id for r in rows][:50]}, admin_ctx)
        db.commit()
        return {"cleared": len(rows)}

    def test_expire(self, db: Session, admin_ctx: Any, login: str, seconds: int) -> Dict[str, Any]:
        """Test helper: move the suspension end of a TEST account (prefix acl_) or a DEMO login to now+N seconds (harness: proves auto-recovery without waiting 30 min)."""
        if not (self.is_demo(login) or any(login.startswith(p) for p in self.s.guard_test_prefix_list)):
            raise AgentError(code="RBAC_FORBIDDEN", status_code=403, message="Only test accounts (prefix) and DEMO logins may be adjusted.", localized_message="僅限測試帳號與 DEMO 帳號可調整。")
        seconds = max(1, min(int(seconds), 3600))
        row = self._row(db, login)
        if row is None or not (aware(row.suspended_until) and aware(row.suspended_until) > self.clock()):
            raise AgentError(code="NOT_FOUND", status_code=404, message="Account is not suspended.", localized_message="此帳號目前未停權。")
        row.suspended_until = self.clock() + timedelta(seconds=seconds)
        self._event(db, "test_expire", login, admin_ctx.login_name, {"seconds": seconds}, admin_ctx)
        db.commit()
        return {"login": login, "suspended_until": aware(row.suspended_until).isoformat(), "seconds": seconds}

    def counts(self, db: Session) -> Dict[str, int]:
        return {"strikes": db.execute(select(func.count(GuardStrike.id))).scalar_one(), "events": db.execute(select(func.count(GuardEvent.id))).scalar_one()}
