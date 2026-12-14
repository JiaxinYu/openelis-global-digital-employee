from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

# Sensitive form field patterns strictly blacklisted from Option B Form Fill (FR-005.2)
SENSITIVE_FIELD_PATTERNS = (
    "password",
    "passwd",
    "pwd",
    "csrf",
    "_csrf",
    "secret",
    "token",
    "role",
    "permission",
    "authority",
    "privilege",
    "isadmin",
    "admin",
)


def is_field_blacklisted(field_meta: Dict[str, Any]) -> Optional[str]:
    """Return a skip reason if the field is security-blacklisted or non-editable."""
    ftype = str(field_meta.get("type") or "").strip().lower()
    fid = str(field_meta.get("fieldId") or field_meta.get("id") or field_meta.get("name") or "").strip().lower()
    label = str(field_meta.get("label") or "").strip().lower()

    if ftype in ("password", "hidden", "submit", "button", "file"):
        return f"Blocked field type '{ftype}'"
    if bool(field_meta.get("disabled")) or bool(field_meta.get("readOnly")):
        return "Field is disabled or read-only"
    for pattern in SENSITIVE_FIELD_PATTERNS:
        if pattern in fid or pattern in label:
            return f"Security-blacklisted sensitive field ('{pattern}')"
    return None


AGENT_TOOLS_SCHEMA: List[Dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "run_analytics_template",
            "description": "Execute one of the 6 OpenELIS semantic reporting or monitoring templates.",
            "parameters": {
                "type": "object",
                "properties": {
                    "template_code": {
                        "type": "string",
                        "enum": [
                            "REPORT_LAB_VOLUME",
                            "REPORT_TAT_SUMMARY",
                            "REPORT_PENDING_VALIDATION",
                            "MONITOR_OVERDUE_TESTS",
                            "MONITOR_ABNORMAL_RESULTS",
                            "MONITOR_OPEN_NONCONFORMITIES",
                        ],
                    },
                    "params": {"type": "object"},
                },
                "required": ["template_code"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_guarded_sql",
            "description": "Execute a guarded read-only SELECT query against whitelisted clinlims tables.",
            "parameters": {
                "type": "object",
                "properties": {
                    "sql": {"type": "string"},
                    "title": {"type": "string"},
                    "chart_type": {"type": "string", "enum": ["bar", "line", "pie", "area"]},
                },
                "required": ["sql"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "propose_schedule",
            "description": "Propose a new scheduled report or alert (requires HITL confirmation).",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "template_code": {"type": "string"},
                    "cron_expr": {"type": "string"},
                    "timezone": {"type": "string"},
                    "params": {"type": "object"},
                },
                "required": ["name", "template_code", "cron_expr"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "propose_webhook",
            "description": "Propose registering a new outbound HTTPS webhook (requires HITL confirmation).",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "target_url": {"type": "string"},
                },
                "required": ["name", "target_url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "propose_form_fill",
            "description": "Propose filling fields on the current OpenELIS form page (Option B; NEVER auto-submits).",
            "parameters": {
                "type": "object",
                "properties": {
                    "route": {"type": "string"},
                    "items": {"type": "array", "items": {"type": "object"}},
                },
                "required": ["route", "items"],
            },
        },
    },
]


@dataclass
class LLMToolCall:
    name: str
    arguments: Dict[str, Any] = field(default_factory=dict)


@dataclass
class LLMResponse:
    content: str
    tool_calls: List[LLMToolCall] = field(default_factory=list)
    links: List[Dict[str, str]] = field(default_factory=list)
    refused_auto_submit: bool = False
    provider: str = "mock"
    model: str = "mock-v1"
    redacted_phi_count: int = 0


class LLMProvider(ABC):
    provider_name: str = "base"

    @abstractmethod
    async def generate(
        self,
        *,
        messages: List[Dict[str, Any]],
        locale: str,
        page_context: Optional[Dict[str, Any]] = None,
        allowed_templates: Optional[List[str]] = None,
    ) -> LLMResponse:
        raise NotImplementedError

    async def ready(self) -> bool:
        """Is the model endpoint usable right now (GET /internal/v1/health -> assistant_ready)?  Providers without a cheap probe report True."""
        return True
