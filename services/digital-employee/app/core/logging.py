from __future__ import annotations

import json
import logging
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict

from app.core.privacy import scrub_sensitive_data


class JsonLogFormatter(logging.Formatter):
    """Structured JSON formatter with automatic secret and PHI scrubbing (NFR-005)."""

    def format(self, record: logging.LogRecord) -> str:
        payload: Dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": scrub_sensitive_data(record.getMessage()),
        }
        for attr in ("request_id", "user_id", "duration_ms", "method", "path", "status_code"):
            val = getattr(record, attr, None)
            if val is not None:
                payload[attr] = val
        extra_data = getattr(record, "extra_data", None)
        if isinstance(extra_data, dict):
            payload["details"] = scrub_sensitive_data(extra_data)
        if record.exc_info:
            payload["exception"] = scrub_sensitive_data(self.formatException(record.exc_info))
        return json.dumps(payload, ensure_ascii=False, default=str)


def configure_logging(level: str = "INFO") -> None:
    root = logging.getLogger()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    handler = logging.StreamHandler()
    handler.setFormatter(JsonLogFormatter())
    root.handlers = [handler]


class MetricsRegistry:
    """Thread-safe in-memory counters for Prometheus /metrics endpoint."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.started_at = time.time()
        self.counters: Dict[str, int] = {
            "http_requests_total": 0,
            "http_errors_total": 0,
            "chat_requests_total": 0,
            "hitl_confirmations_total": 0,
            "hitl_rejections_total": 0,
            "sql_guard_blocked_total": 0,
            "webhook_ssrf_blocked_total": 0,
            "webhook_deliveries_success_total": 0,
            "webhook_deliveries_dead_letter_total": 0,
            "schedule_runs_total": 0,
        }

    def inc(self, name: str, amount: int = 1) -> None:
        with self._lock:
            self.counters[name] = self.counters.get(name, 0) + amount

    def render_prometheus(self) -> str:
        with self._lock:
            lines = [
                "# HELP openelis_de_uptime_seconds Digital Employee service uptime in seconds",
                "# TYPE openelis_de_uptime_seconds gauge",
                f"openelis_de_uptime_seconds {time.time() - self.started_at:.2f}",
            ]
            for key, value in sorted(self.counters.items()):
                metric_name = f"openelis_de_{key}"
                lines.append(f"# TYPE {metric_name} counter")
                lines.append(f"{metric_name} {value}")
            return "\n".join(lines) + "\n"


metrics_registry = MetricsRegistry()
