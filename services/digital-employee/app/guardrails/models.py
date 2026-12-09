"""Guard tables (schema agent_meta).  guard_strike / guard_event are append-only (UPDATE/DELETE revoked + trigger, see migration 004);
user_suspension is the mutable *current state* per account (strike count since the last admin reset + suspended_until)."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import JSON, Boolean, DateTime, Float, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.models import Base, utcnow

JSONType = JSON().with_variant(JSONB(), "postgresql")
_S = {"schema": "agent_meta"}


class GuardStrike(Base):
    __tablename__ = "guard_strike"
    __table_args__ = _S
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, index=True)
    login_name: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    user_id: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    strike_no: Mapped[int] = mapped_column(Integer, nullable=False)                  # count of this account after this strike (since last reset)
    category: Mapped[str] = mapped_column(String(48), nullable=False)
    rule_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    clf_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    rule_ids: Mapped[List[str]] = mapped_column(JSONType, nullable=False, default=list)
    msg_hash: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    excerpt: Mapped[str] = mapped_column(String(200), nullable=False, default="")    # redacted + truncated, never the full message
    locale: Mapped[str] = mapped_column(String(16), nullable=False, default="en")
    suspension_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    suspended_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    week_rule_triggered: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)   # this was strike >= 3
    week_ban_applied: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)      # false for DEMO (capped)
    is_demo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    alert_cleared_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)   # only column ever updated (admin clears the alert)
    alert_cleared_by: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)


class UserSuspension(Base):
    __tablename__ = "user_suspension"
    __table_args__ = _S
    login_name: Mapped[str] = mapped_column(String(128), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    strike_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    suspended_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_category: Mapped[str] = mapped_column(String(48), nullable=False, default="")
    last_strike_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    lifted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    lifted_by: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class GuardEvent(Base):
    """Append-only, SHA-256 hash-chained event log (also mirrored to oe_audit when that database is configured)."""
    __tablename__ = "guard_event"
    __table_args__ = _S
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    kind: Mapped[str] = mapped_column(String(48), nullable=False, index=True)
    login_name: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    actor: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    detail: Mapped[Dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    prev_hash: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    hash: Mapped[str] = mapped_column(String(64), nullable=False, default="")
