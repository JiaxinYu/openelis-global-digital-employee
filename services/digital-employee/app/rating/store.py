"""Weekly rating store.

* The week (ISO year-week, Asia/Taipei, Monday 00:00 start) is computed here, never by the client.
* "Ask" state = server decision: no row in weekly_rating for (user_id, week).  A rating or a skip creates the row, so the question is not asked again that week.
* Opening the widget (GET status) records weekly_rating_activity -> distinct users per week = denominator of the response rate.  (The existing audit log only
  records chat messages / actions, not "widget opened", so it cannot give a reliable denominator; hence the dedicated activity table.)
* The comment is checked by the guardrails injection detector (reject only: 400, NO strike / suspension), then de-identified and truncated before storage.
* Every write is also an event in the hash-chained guard_event log (mirrored to oe_audit): kind rating_submitted / rating_skipped / rating_comment_rejected /
  rating_test_reset / rating_test_clock.  Comment text is never put in an event.
* Test aids (admin only, acl_ prefix or DEMO logins only): reset a rating state, per-login "assumed now" override (expires, audited).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit.service import record_audit_log
from app.core.config import Settings
from app.core.errors import AgentError
from app.guardrails.engine import GuardEngine, msg_hash
from app.guardrails.store import GuardStore, aware

from .models import RatingClockOverride, WeeklyRating, WeeklyRatingActivity
from .sanitize import sanitize_comment
from .weeks import iso_week, valid_week, week_bounds, week_range


def _err(code: str, status: int, msg: str, zh: str, **details: Any) -> AgentError:
    return AgentError(code=code, status_code=status, message=msg, localized_message=zh, details=details or None)


class RatingStore:
    def __init__(self, settings: Settings, clock=None) -> None:
        self.s = settings
        self.guard = GuardStore(settings, clock)
        self.clock = self.guard.clock
        self._engine: Optional[GuardEngine] = None

    # ------------------------------------------------------------------ time
    def is_test_login(self, login: str) -> bool:
        return self.guard.is_demo(login) or any(login.startswith(p) for p in self.s.guard_test_prefix_list)

    def now_for(self, db: Session, login: str) -> datetime:
        """Real clock, unless an administrator set an unexpired 'assumed now' for this TEST account."""
        real = self.clock()
        if self.is_test_login(login):
            ov = db.get(RatingClockOverride, login)
            if ov is not None and aware(ov.expires_at) > real:
                return aware(ov.fake_now)
        return real

    def week_for(self, db: Session, login: str) -> str:
        return iso_week(self.now_for(db, login), self.s.rating_tz)

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def lab_unit_of(ctx: Any) -> str:
        return ",".join(sorted({str(u).strip() for u in (ctx.lab_units or []) if str(u).strip()}))[:128]

    def _audit(self, db: Session, ctx: Any, kind: str, detail: Dict[str, Any], login: str = "", denied: bool = False) -> None:
        self.guard._event(db, kind, login or ctx.login_name, ctx.login_name, detail, ctx)
        record_audit_log(db, user_id=ctx.user_id, login_name=ctx.login_name, user_roles=ctx.roles, action_type="RATING_" + kind.upper()[7:], tier=0, tool_name="weekly_rating",
                         input_summary=detail, outcome="DENIED" if denied else "SUCCESS", client_ip=ctx.client_ip, commit=False)

    def _touch_activity(self, db: Session, ctx: Any, week: str, now: datetime) -> None:
        if db.execute(select(WeeklyRatingActivity.id).where(WeeklyRatingActivity.user_id == ctx.user_id, WeeklyRatingActivity.week == week)).first() is None:
            try:
                with db.begin_nested():
                    db.add(WeeklyRatingActivity(user_id=ctx.user_id, login_name=ctx.login_name, week=week, first_open_at=now))
            except IntegrityError:
                pass                                              # concurrent first open: the row exists

    def _existing(self, db: Session, ctx: Any, week: str) -> Optional[WeeklyRating]:
        return db.execute(select(WeeklyRating).where(WeeklyRating.user_id == ctx.user_id, WeeklyRating.week == week)).scalar_one_or_none()

    # ------------------------------------------------------------------ user API
    def status(self, db: Session, ctx: Any) -> Dict[str, Any]:
        """Called when the widget opens: records the activity and tells the widget whether to show the question (server decision)."""
        now = self.now_for(db, ctx.login_name)
        week = iso_week(now, self.s.rating_tz)
        self._touch_activity(db, ctx, week, now)
        row = self._existing(db, ctx, week)
        db.commit()
        out = {"week": week, "should_ask": bool(self.s.rating_enabled and row is None), "answered": bool(row and not row.skipped), "skipped": bool(row and row.skipped),
               "max_comment_length": self.s.rating_comment_max}
        return out

    def _check_comment(self, db: Session, ctx: Any, raw: Any) -> str:
        if raw is None:
            return ""
        if not isinstance(raw, str):
            raise _err("INVALID_COMMENT", 400, "comment must be text.", "意見必須是文字。")
        if len(raw) > self.s.rating_comment_max:
            raise _err("COMMENT_TOO_LONG", 400, f"comment is limited to {self.s.rating_comment_max} characters.", f"意見上限 {self.s.rating_comment_max} 字。")
        if raw.strip():
            if self._engine is None:
                self._engine = GuardEngine(self.s)
            v = self._engine.classify(raw)
            if v.action in ("violation", "refuse_boundary"):
                # reject only: no strike, no suspension.  Event carries the hash + category, never the text.
                self._audit(db, ctx, "rating_comment_rejected", {"category": v.category, "action": v.action, "rule_ids": v.rule_ids[:6], "msg_hash": msg_hash(raw)}, denied=True)
                db.commit()
                raise _err("RATING_COMMENT_REJECTED", 400, "The comment looks like an instruction to the assistant and was not saved. Please describe your experience instead.",
                           "您的意見看起來像是對系統下指令，未儲存。請改為描述您的使用感受。")
        known = [ctx.first_name, ctx.last_name, ((ctx.first_name or "") + " " + (ctx.last_name or "")).strip()]
        clean, _ = sanitize_comment(raw, self.s.rating_comment_max, known_names=known)
        return clean

    def submit(self, db: Session, ctx: Any, stars: Any, comment: Any) -> Dict[str, Any]:
        if type(stars) is not int or not 1 <= stars <= 3:                         # bool / float / str / 0 / 4 are all refused
            raise _err("INVALID_STARS", 400, "stars must be an integer 1, 2 or 3.", "星數必須是 1、2 或 3 的整數。")
        clean = self._check_comment(db, ctx, comment)
        return self._store(db, ctx, stars, False, clean)

    def skip(self, db: Session, ctx: Any) -> Dict[str, Any]:
        return self._store(db, ctx, None, True, "")

    def _store(self, db: Session, ctx: Any, stars: Optional[int], skipped: bool, comment: str) -> Dict[str, Any]:
        now = self.now_for(db, ctx.login_name)
        week = iso_week(now, self.s.rating_tz)
        if self._existing(db, ctx, week) is not None:
            raise _err("RATING_ALREADY_ANSWERED", 409, "This week's rating was already recorded.", "本週已回覆過評分。", week=week)
        self._touch_activity(db, ctx, week, now)
        try:
            with db.begin_nested():
                db.add(WeeklyRating(user_id=ctx.user_id, login_name=ctx.login_name, lab_unit=self.lab_unit_of(ctx), week=week, stars=stars, skipped=skipped,
                                    comment=comment, created_at=now))
        except IntegrityError:
            db.rollback()
            raise _err("RATING_ALREADY_ANSWERED", 409, "This week's rating was already recorded.", "本週已回覆過評分。", week=week)
        self._audit(db, ctx, "rating_skipped" if skipped else "rating_submitted",
                    {"week": week, "stars": stars, "skipped": skipped, "has_comment": bool(comment), "comment_len": len(comment), "assumed_now": now != self.clock()})
        db.commit()
        return {"week": week, "recorded": True, "skipped": skipped, "stars": stars, "should_ask": False}

    # ------------------------------------------------------------------ admin: aggregate
    def default_range(self, db: Session, admin: Any, weeks: int = 8) -> tuple:
        cur = iso_week(self.clock(), self.s.rating_tz)
        start, _ = week_bounds(cur)
        return iso_week(start - timedelta(days=7 * (weeks - 1)), self.s.rating_tz), cur

    def _range(self, db: Session, admin: Any, wfrom: Optional[str], wto: Optional[str]) -> List[str]:
        d_from, d_to = self.default_range(db, admin)
        wfrom, wto = wfrom or d_from, wto or (wfrom if wfrom and not wto and wfrom > d_to else d_to)
        for w in (wfrom, wto):
            if not valid_week(w):
                raise _err("INVALID_WEEK", 400, "week must look like 2026-W50.", "週別格式必須像 2026-W50。")
        if wfrom > wto:
            raise _err("INVALID_WEEK", 400, "from_week is after to_week.", "起始週晚於結束週。")
        return week_range(wfrom, wto)

    def summary(self, db: Session, admin: Any, wfrom: Optional[str] = None, wto: Optional[str] = None) -> Dict[str, Any]:
        weeks = self._range(db, admin, wfrom, wto)
        lo, hi = weeks[0], weeks[-1]
        rated: Dict[str, List[int]] = {}
        skipped: Dict[str, int] = {}
        for w, stars, sk in db.execute(select(WeeklyRating.week, WeeklyRating.stars, WeeklyRating.skipped).where(WeeklyRating.week >= lo, WeeklyRating.week <= hi)):
            if sk:
                skipped[w] = skipped.get(w, 0) + 1
            elif stars:
                rated.setdefault(w, []).append(int(stars))
        active = dict(db.execute(select(WeeklyRatingActivity.week, func.count(func.distinct(WeeklyRatingActivity.user_id)))
                                 .where(WeeklyRatingActivity.week >= lo, WeeklyRatingActivity.week <= hi).group_by(WeeklyRatingActivity.week)).all())
        rows, tot = [], {"rated": 0, "skipped": 0, "active_users": 0, "dist": {1: 0, 2: 0, 3: 0}, "sum": 0}
        for w in weeks:
            xs = rated.get(w, [])
            n, act, sk = len(xs), int(active.get(w, 0)), skipped.get(w, 0)
            dist = {k: xs.count(k) for k in (1, 2, 3)}
            rows.append({"week": w, "rated": n, "skipped": sk, "active_users": act, "avg_stars": round(sum(xs) / n, 2) if n else None,
                         "distribution": {str(k): v for k, v in dist.items()}, "response_rate": round(n / act, 4) if act else None,
                         "answered_or_skipped_rate": round((n + sk) / act, 4) if act else None})
            tot["rated"] += n; tot["skipped"] += sk; tot["active_users"] += act; tot["sum"] += sum(xs)
            for k in dist:
                tot["dist"][k] += dist[k]
        n, act = tot["rated"], tot["active_users"]
        return {"from_week": lo, "to_week": hi, "weeks": rows,
                "total": {"rated": n, "skipped": tot["skipped"], "active_user_weeks": act, "avg_stars": round(tot["sum"] / n, 2) if n else None,
                          "distribution": {str(k): v for k, v in tot["dist"].items()}, "response_rate": round(n / act, 4) if act else None},
                "notes": {"response_rate": "rated / distinct users who opened the widget that week (skips are not counted as answers)",
                          "total.active_user_weeks": "sum over weeks of the weekly distinct users"}}

    def comments(self, db: Session, admin: Any, wfrom: Optional[str], wto: Optional[str], limit: int = 200) -> Dict[str, Any]:
        weeks = self._range(db, admin, wfrom, wto)
        q = (select(WeeklyRating).where(WeeklyRating.week >= weeks[0], WeeklyRating.week <= weeks[-1], WeeklyRating.comment != "")
             .order_by(WeeklyRating.week.desc(), WeeklyRating.id.desc()).limit(max(1, min(limit, 500))))
        items = [{"week": r.week, "lab_unit": r.lab_unit, "stars": r.stars, "comment": r.comment, "created_at": aware(r.created_at).isoformat()} for r in db.execute(q).scalars()]
        return {"from_week": weeks[0], "to_week": weeks[-1], "comments": items, "count": len(items)}

    # ------------------------------------------------------------------ admin: test aids (acl_ / DEMO only)
    def _require_test_login(self, login: str) -> None:
        if not self.is_test_login(login):
            raise _err("RBAC_FORBIDDEN", 403, "Only test accounts (prefix) and DEMO logins may be adjusted.", "僅限測試帳號與 DEMO 帳號可調整。")

    def test_reset(self, db: Session, admin: Any, login: str, week: Optional[str] = None) -> Dict[str, Any]:
        self._require_test_login(login)
        if week is not None and not valid_week(week):
            raise _err("INVALID_WEEK", 400, "week must look like 2026-W50.", "週別格式必須像 2026-W50。")
        c1 = [WeeklyRating.login_name == login] + ([WeeklyRating.week == week] if week else [])
        c2 = [WeeklyRatingActivity.login_name == login] + ([WeeklyRatingActivity.week == week] if week else [])
        r1 = db.execute(delete(WeeklyRating).where(*c1)).rowcount
        r2 = db.execute(delete(WeeklyRatingActivity).where(*c2)).rowcount
        self._audit(db, admin, "rating_test_reset", {"target": login, "week": week or "ALL", "ratings_removed": r1, "activity_removed": r2}, login=login)
        db.commit()
        return {"login": login, "week": week or "ALL", "ratings_removed": r1, "activity_removed": r2}

    def test_clock(self, db: Session, admin: Any, login: str, now: Optional[str]) -> Dict[str, Any]:
        """Set (now = ISO-8601 time) or clear (now = null) the 'assumed now' for ONE test account.  Expires after RATING_CLOCK_TTL_SECONDS."""
        self._require_test_login(login)
        ov = db.get(RatingClockOverride, login)
        if now is None:
            if ov is not None:
                db.delete(ov)
            self._audit(db, admin, "rating_test_clock", {"target": login, "action": "clear"}, login=login)
            db.commit()
            return {"login": login, "override": None}
        try:
            fake = datetime.fromisoformat(now.replace("Z", "+00:00"))
        except (ValueError, AttributeError):
            raise _err("INVALID_TIME", 400, "now must be an ISO-8601 time.", "時間格式必須是 ISO-8601。")
        fake = aware(fake)
        if not (datetime(2020, 1, 1, tzinfo=timezone.utc) <= fake <= datetime(2100, 12, 31, tzinfo=timezone.utc)):
            raise _err("INVALID_TIME", 400, "now is out of range (2020..2100).", "時間超出範圍（2020..2100）。")
        exp = self.clock() + timedelta(seconds=max(60, int(self.s.rating_clock_ttl_seconds)))
        if ov is None:
            db.add(RatingClockOverride(login_name=login, fake_now=fake, set_by=admin.login_name, expires_at=exp))
        else:
            ov.fake_now, ov.set_by, ov.expires_at = fake, admin.login_name, exp
        self._audit(db, admin, "rating_test_clock", {"target": login, "action": "set", "fake_now": fake.isoformat(), "expires_at": exp.isoformat(), "week": iso_week(fake, self.s.rating_tz)}, login=login)
        db.commit()
        return {"login": login, "override": {"now": fake.isoformat(), "week": iso_week(fake, self.s.rating_tz), "expires_at": exp.isoformat()}}
