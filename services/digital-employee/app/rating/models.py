"""Weekly rating tables (schema agent_meta).  Mirrors migrations/005_weekly_rating.sql."""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, CheckConstraint, DateTime, Integer, SmallInteger, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.models import Base, utcnow


class WeeklyRating(Base):
    __tablename__ = "weekly_rating"
    __table_args__ = (UniqueConstraint("user_id", "week", name="uq_weekly_rating_user_week"),
                      CheckConstraint("(skipped AND stars IS NULL) OR (NOT skipped AND stars BETWEEN 1 AND 3)", name="ck_weekly_rating_stars"),
                      {"schema": "agent_meta"})
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(String(64), nullable=False)
    login_name: Mapped[str] = mapped_column(String(128), nullable=False, default="", index=True)
    lab_unit: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    week: Mapped[str] = mapped_column(String(8), nullable=False, index=True)
    stars: Mapped[Optional[int]] = mapped_column(SmallInteger, nullable=True)
    skipped: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    comment: Mapped[str] = mapped_column(String(500), nullable=False, default="")      # de-identified + truncated BEFORE it gets here
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class WeeklyRatingActivity(Base):
    __tablename__ = "weekly_rating_activity"
    __table_args__ = (UniqueConstraint("user_id", "week", name="uq_weekly_rating_activity_user_week"), {"schema": "agent_meta"})
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(String(64), nullable=False)
    login_name: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    week: Mapped[str] = mapped_column(String(8), nullable=False, index=True)
    first_open_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class RatingClockOverride(Base):
    __tablename__ = "rating_clock_override"
    __table_args__ = {"schema": "agent_meta"}
    login_name: Mapped[str] = mapped_column(String(128), primary_key=True)
    fake_now: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    set_by: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)
