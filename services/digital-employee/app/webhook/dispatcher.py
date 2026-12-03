from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import time
import uuid
from typing import Any, Callable, Dict, List, Optional

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import AgentError
from app.core.logging import metrics_registry
from app.db.models import Webhook, WebhookDelivery, new_uuid, utcnow
from app.webhook.crypto import decrypt_webhook_secret
from app.webhook.ssrf import validate_webhook_url

logger = logging.getLogger(__name__)


def build_webhook_payload(
    *,
    event_type: str,
    severity: str,
    schedule_id: Optional[str],
    schedule_name: str,
    template_code: str,
    summary: str,
    metrics: Dict[str, Any],
    event_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Build PHI-Safe standard JSON payload matching FR-003.2."""
    # Ensure no raw patient PII fields slip into metrics
    forbidden_metric_keys = {
        "patient_name",
        "first_name",
        "last_name",
        "national_id",
        "st_number",
        "phone",
        "email",
        "dob",
        "birth_date",
        "address",
    }
    safe_metrics = {
        k: v for k, v in (metrics or {}).items() if str(k).lower() not in forbidden_metric_keys
    }
    return {
        "event_id": event_id or f"evt_{uuid.uuid4().hex[:16]}",
        "event_type": event_type,
        "timestamp": utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
        "severity": (severity or "INFO").upper(),
        "schedule_id": schedule_id or "",
        "schedule_name": schedule_name,
        "template_code": template_code,
        "summary": summary,
        "metrics": safe_metrics,
        "source": "openelis-digital-employee",
    }


def sign_webhook_payload(secret: str, timestamp: str, raw_body: bytes) -> str:
    signing_input = f"{timestamp}.".encode("utf-8") + raw_body
    digest = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def serialize_webhook(row: Webhook) -> Dict[str, Any]:
    """Serialize Webhook WITHOUT ever exposing secret_encrypted or plaintext secret."""
    return {
        "id": row.id,
        "owner_user_id": row.owner_user_id,
        "name": row.name,
        "target_url": row.target_url,
        "enabled": bool(row.enabled),
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def serialize_delivery(row: WebhookDelivery) -> Dict[str, Any]:
    return {
        "id": row.id,
        "webhook_id": row.webhook_id,
        "schedule_run_id": row.schedule_run_id,
        "event_id": row.event_id,
        "attempt_count": row.attempt_count,
        "http_status": row.http_status,
        "status": row.status,
        "last_error": row.last_error,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "delivered_at": row.delivered_at.isoformat() if row.delivered_at else None,
    }


async def dispatch_webhook_event(
    db: Session,
    webhook: Webhook,
    payload: Dict[str, Any],
    settings: Settings,
    *,
    schedule_run_id: Optional[str] = None,
    retry_enabled: bool = True,
    http_client: Optional[httpx.AsyncClient] = None,
    dns_resolver: Optional[Callable[[str, int], List[str]]] = None,
) -> Dict[str, Any]:
    """Dispatch a signed Webhook event with pre-flight SSRF check and exponential backoff retry."""
    event_id = str(payload.get("event_id") or f"evt_{uuid.uuid4().hex[:16]}")
    delivery = WebhookDelivery(
        id=new_uuid(),
        webhook_id=webhook.id,
        schedule_run_id=schedule_run_id,
        event_id=event_id,
        attempt_count=0,
        http_status=None,
        status="RETRYING",
        last_error=None,
        created_at=utcnow(),
    )
    db.add(delivery)
    db.commit()

    # Pre-flight SSRF check (guards against DNS rebinding or config changes)
    try:
        validate_webhook_url(webhook.target_url, settings, resolver=dns_resolver)
    except AgentError as exc:
        delivery.status = "BLOCKED_SSRF"
        delivery.last_error = exc.message
        db.commit()
        return {
            "delivered": False,
            "status": "BLOCKED_SSRF",
            "http_status": None,
            "attempt_count": 0,
            "latency_ms": 0,
            "event_id": event_id,
            "delivery_id": delivery.id,
            "error": exc.message,
            "error_code": exc.code,
        }

    plaintext_secret = decrypt_webhook_secret(webhook.secret_encrypted, settings)
    raw_body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")

    backoffs = settings.webhook_retry_backoffs if retry_enabled else []
    max_attempts = 3 if retry_enabled else 1

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(
        timeout=settings.webhook_timeout_seconds,
        follow_redirects=False,
    )

    last_status: Optional[int] = None
    last_error: Optional[str] = None
    total_latency_ms = 0

    try:
        for attempt in range(1, max_attempts + 1):
            delivery.attempt_count = attempt
            ts = str(int(time.time()))
            sig = sign_webhook_payload(plaintext_secret, ts, raw_body)
            headers = {
                "Content-Type": "application/json",
                "User-Agent": "OpenELIS-Digital-Employee/1.0",
                "X-OE-Webhook-Timestamp": ts,
                "X-OE-Webhook-Signature": sig,
                "X-OE-Webhook-Event-Id": event_id,
            }

            t0 = time.monotonic()
            try:
                resp = await client.post(
                    webhook.target_url,
                    content=raw_body,
                    headers=headers,
                    follow_redirects=False,
                )
                total_latency_ms = int((time.monotonic() - t0) * 1000)
                last_status = resp.status_code

                if 200 <= resp.status_code < 300:
                    delivery.http_status = resp.status_code
                    delivery.status = "DELIVERED"
                    delivery.delivered_at = utcnow()
                    delivery.last_error = None
                    db.commit()
                    metrics_registry.inc("webhook_deliveries_success_total")
                    return {
                        "delivered": True,
                        "status": "DELIVERED",
                        "http_status": resp.status_code,
                        "attempt_count": attempt,
                        "latency_ms": total_latency_ms,
                        "event_id": event_id,
                        "delivery_id": delivery.id,
                        "error": None,
                    }

                if 300 <= resp.status_code < 400:
                    # Redirects are strictly prohibited to prevent redirect-based SSRF
                    last_error = f"HTTP {resp.status_code} redirect rejected (follow_redirects=False)"
                    delivery.http_status = resp.status_code
                    delivery.status = "BLOCKED_SSRF"
                    delivery.last_error = last_error
                    db.commit()
                    metrics_registry.inc("webhook_ssrf_blocked_total")
                    return {
                        "delivered": False,
                        "status": "BLOCKED_SSRF",
                        "http_status": resp.status_code,
                        "attempt_count": attempt,
                        "latency_ms": total_latency_ms,
                        "event_id": event_id,
                        "delivery_id": delivery.id,
                        "error": last_error,
                        "error_code": "WEBHOOK_SSRF_BLOCKED",
                    }

                retryable = resp.status_code == 429 or resp.status_code >= 500
                last_error = f"HTTP {resp.status_code}"
                delivery.http_status = resp.status_code
                delivery.last_error = last_error

                if not retryable or attempt >= max_attempts:
                    break
            except (httpx.TimeoutException, httpx.TransportError, OSError) as exc:
                total_latency_ms = int((time.monotonic() - t0) * 1000)
                last_status = None
                last_error = f"{type(exc).__name__}: {exc}"
                delivery.http_status = None
                delivery.last_error = last_error
                if attempt >= max_attempts:
                    break

            delivery.status = "RETRYING"
            db.commit()
            delay = backoffs[attempt - 1] if attempt - 1 < len(backoffs) else 0.0
            if delay > 0:
                await asyncio.sleep(delay)

        delivery.status = "DEAD_LETTER"
        delivery.http_status = last_status
        delivery.last_error = last_error
        db.commit()
        metrics_registry.inc("webhook_deliveries_dead_letter_total")
        return {
            "delivered": False,
            "status": "DEAD_LETTER",
            "http_status": last_status,
            "attempt_count": delivery.attempt_count,
            "latency_ms": total_latency_ms,
            "event_id": event_id,
            "delivery_id": delivery.id,
            "error": last_error,
        }
    finally:
        if owns_client:
            await client.aclose()


async def send_test_webhook(
    db: Session,
    webhook_id: str,
    settings: Settings,
    *,
    http_client: Optional[httpx.AsyncClient] = None,
    dns_resolver: Optional[Callable[[str, int], List[str]]] = None,
) -> Dict[str, Any]:
    webhook = db.execute(select(Webhook).where(Webhook.id == webhook_id)).scalar_one_or_none()
    if webhook is None:
        raise AgentError(
            code="NOT_FOUND",
            status_code=404,
            message=f"Webhook {webhook_id} not found.",
            localized_message="找不到指定的 Webhook。",
        )

    payload = build_webhook_payload(
        event_type="webhook.test",
        severity="INFO",
        schedule_id="",
        schedule_name=webhook.name,
        template_code="WEBHOOK_TEST",
        summary="OpenELIS Digital Employee webhook connectivity verification event.",
        metrics={"test": True},
    )
    return await dispatch_webhook_event(
        db=db,
        webhook=webhook,
        payload=payload,
        settings=settings,
        retry_enabled=False,
        http_client=http_client,
        dns_resolver=dns_resolver,
    )
