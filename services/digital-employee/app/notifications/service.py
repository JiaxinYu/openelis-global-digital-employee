from __future__ import annotations

import asyncio
import json
import threading
from collections import defaultdict
from typing import Any, AsyncGenerator, Dict, List, Optional, Set, Tuple

from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from app.core.errors import AgentError
from app.db.models import Notification, new_uuid, utcnow


class NotificationBroker:
    """In-process pub/sub broker delivering real-time SSE notifications per user."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subscribers: Dict[str, Set[Tuple[asyncio.AbstractEventLoop, asyncio.Queue[Dict[str, Any]]]]] = defaultdict(set)

    def subscribe(self, user_id: str) -> Tuple[asyncio.AbstractEventLoop, asyncio.Queue[Dict[str, Any]]]:
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[Dict[str, Any]] = asyncio.Queue(maxsize=100)
        with self._lock:
            self._subscribers[user_id].add((loop, queue))
        return loop, queue

    def unsubscribe(
        self,
        user_id: str,
        entry: Tuple[asyncio.AbstractEventLoop, asyncio.Queue[Dict[str, Any]]],
    ) -> None:
        with self._lock:
            subs = self._subscribers.get(user_id)
            if subs and entry in subs:
                subs.remove(entry)
                if not subs:
                    self._subscribers.pop(user_id, None)

    def publish(self, user_id: str, payload: Dict[str, Any]) -> None:
        with self._lock:
            targets = list(self._subscribers.get(user_id, ()))
        for loop, queue in targets:
            try:
                if loop.is_running():
                    loop.call_soon_threadsafe(self._safe_put, queue, payload)
            except Exception:
                continue

    @staticmethod
    def _safe_put(queue: asyncio.Queue[Dict[str, Any]], payload: Dict[str, Any]) -> None:
        try:
            queue.put_nowait(payload)
        except asyncio.QueueFull:
            pass

    async def stream_for_user(
        self, user_id: str, heartbeat_seconds: float = 20.0
    ) -> AsyncGenerator[Dict[str, str], None]:
        entry = self.subscribe(user_id)
        _, queue = entry
        try:
            # Initial connected event
            yield {
                "event": "connected",
                "data": json.dumps({"status": "connected", "user_id": user_id}),
            }
            while True:
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=heartbeat_seconds)
                    yield {
                        "event": "notification",
                        "data": json.dumps(item, ensure_ascii=False, default=str),
                    }
                except asyncio.TimeoutError:
                    yield {
                        "event": "heartbeat",
                        "data": json.dumps({"ts": utcnow().isoformat()}),
                    }
        finally:
            self.unsubscribe(user_id, entry)


notification_broker = NotificationBroker()


def serialize_notification(row: Notification) -> Dict[str, Any]:
    return {
        "id": row.id,
        "recipient_user_id": row.recipient_user_id,
        "schedule_run_id": row.schedule_run_id,
        "severity": row.severity,
        "title": row.title,
        "message": row.message,
        "artifact_id": row.artifact_id,
        "is_read": bool(row.is_read),
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "read_at": row.read_at.isoformat() if row.read_at else None,
    }


def create_notification(
    db: Session,
    *,
    recipient_user_id: str,
    title: str,
    message: str,
    severity: str = "INFO",
    schedule_run_id: Optional[str] = None,
    artifact_id: Optional[str] = None,
    commit: bool = True,
) -> Dict[str, Any]:
    norm_severity = severity.upper() if severity else "INFO"
    if norm_severity not in ("INFO", "WARNING", "CRITICAL"):
        norm_severity = "INFO"

    item = Notification(
        id=new_uuid(),
        recipient_user_id=recipient_user_id,
        schedule_run_id=schedule_run_id,
        severity=norm_severity,
        title=title[:255],
        message=message,
        artifact_id=artifact_id,
        is_read=False,
        created_at=utcnow(),
    )
    db.add(item)
    if commit:
        db.commit()
    else:
        db.flush()

    serialized = serialize_notification(item)
    notification_broker.publish(recipient_user_id, serialized)
    return serialized


def list_notifications(
    db: Session,
    user_id: str,
    *,
    unread_only: bool = False,
    limit: int = 50,
) -> Dict[str, Any]:
    stmt = select(Notification).where(Notification.recipient_user_id == user_id)
    if unread_only:
        stmt = stmt.where(Notification.is_read.is_(False))
    stmt = stmt.order_by(desc(Notification.created_at)).limit(max(1, min(limit, 200)))
    rows = db.execute(stmt).scalars().all()

    unread_count = db.execute(
        select(func.count())
        .select_from(Notification)
        .where(Notification.recipient_user_id == user_id, Notification.is_read.is_(False))
    ).scalar_one()

    highest_unread_severity = "INFO"
    for r in rows:
        if not r.is_read:
            if r.severity == "CRITICAL":
                highest_unread_severity = "CRITICAL"
                break
            if r.severity == "WARNING":
                highest_unread_severity = "WARNING"

    return {
        "notifications": [serialize_notification(r) for r in rows],
        "unread_count": int(unread_count or 0),
        "highest_unread_severity": highest_unread_severity,
    }


def mark_notification_read(
    db: Session, notification_id: str, user_id: str
) -> Dict[str, Any]:
    row = db.execute(
        select(Notification).where(Notification.id == notification_id)
    ).scalar_one_or_none()
    if row is None:
        raise AgentError(
            code="NOT_FOUND",
            status_code=404,
            message=f"Notification {notification_id} not found.",
            localized_message="找不到指定的通知。",
        )
    if row.recipient_user_id != user_id:
        raise AgentError(
            code="RBAC_FORBIDDEN",
            status_code=403,
            message="You cannot modify another user's notification.",
            localized_message="您無權操作其他使用者的通知。",
        )
    if not row.is_read:
        row.is_read = True
        row.read_at = utcnow()
        db.commit()
    return serialize_notification(row)
