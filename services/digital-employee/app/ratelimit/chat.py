"""RT-01: per-user sliding-window rate limit for POST /internal/v1/chat.

Counts EVERY chat message of an authenticated user_id (any guard classification, streaming included) in the last DE_CHAT_RATE_WINDOW_S seconds.
Store: agent_meta.chat_rate_event (the DE's own DB, shared by all uvicorn workers; sqlite in unit tests).  Only accepted messages are
recorded, so Retry-After = seconds until the oldest counted message leaves the window.
Atomicity: Postgres -> pg_advisory_xact_lock(hash(user_id)) serialises count+insert per user across workers; sqlite -> one process-wide lock.
Failure mode: FAIL-OPEN.  If the store errors the message is allowed (a warning without message content is logged); the nginx per-IP limit and the guard
strike/suspension logic (same DB) still apply, and an outage of this one table must not take the chat down.  DE_CHAT_RATE_PER_MIN=0 disables the limiter.
"""
from __future__ import annotations

import logging
import math
import threading
import time
from typing import Callable

from fastapi import Depends
from sqlalchemy import delete, func, select, text

from app.core.auth import AgentUserContext, get_current_user
from app.core.config import Settings, get_settings
from app.core.errors import AgentError
from app.db.models import ChatRateEvent
from app.db.session import get_db_manager

logger = logging.getLogger(__name__)

_clock: Callable[[], float] = time.time          # tests monkeypatch / set_clock()
_sqlite_lock = threading.Lock()
_last_global_prune = 0.0


def set_clock(fn: Callable[[], float] | None) -> None:
    global _clock, _last_global_prune
    _clock = fn or time.time
    _last_global_prune = 0.0


def check_and_record(engine, user_id: str, limit: int, window: int) -> int:
    """Record one message and return 0, or return Retry-After seconds (>= 1) without recording when the user is over the limit."""
    global _last_global_prune
    now = _clock()
    cutoff = now - window
    is_pg = engine.dialect.name == "postgresql"
    lock = None if is_pg else _sqlite_lock
    if lock:
        lock.acquire()
    try:
        with engine.begin() as conn:
            if is_pg:
                conn.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": "chat_rate:" + user_id})
            conn.execute(delete(ChatRateEvent).where(ChatRateEvent.user_id == user_id, ChatRateEvent.ts <= cutoff))
            if now - _last_global_prune > window:                     # inactive users' rows: at most one sweep per window per process
                conn.execute(delete(ChatRateEvent).where(ChatRateEvent.ts <= cutoff))
                _last_global_prune = now
            n, oldest = conn.execute(select(func.count(), func.min(ChatRateEvent.ts)).where(ChatRateEvent.user_id == user_id)).one()
            if n >= limit:
                return max(1, math.ceil(oldest + window - now))
            conn.execute(ChatRateEvent.__table__.insert().values(user_id=user_id, ts=now))
            return 0
    finally:
        if lock:
            lock.release()


def chat_rate_limit(user_ctx: AgentUserContext = Depends(get_current_user), settings: Settings = Depends(get_settings)) -> None:
    """Route dependency (sync -> runs in the threadpool).  Runs after the router-level suspension gate; does not replace it."""
    limit, window = settings.de_chat_rate_per_min, settings.de_chat_rate_window_s
    if limit <= 0 or not user_ctx.user_id:
        return
    try:
        retry = check_and_record(get_db_manager().agent_engine, user_ctx.user_id, limit, window)
    except Exception:                                              # noqa: BLE001  fail-open, see module docstring (never log message content)
        logger.warning("chat rate limiter store unavailable; allowing request (fail-open)")
        return
    if retry:
        raise AgentError(code="CHAT_RATE_LIMITED", status_code=429, details={"retry_after_seconds": retry, "limit": limit, "window_seconds": window},
                         headers={"Retry-After": str(retry)})
