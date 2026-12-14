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


# lit-search 1214: the literature search tool.  NOT part of AGENT_TOOLS_SCHEMA (that list is what every deployment advertises); it is added by
# tools_for(settings) only when LIT_SEARCH_ENABLED is true.  Its name is still an internal name for the disclosure guard whatever the flag says (ALL_TOOL_SCHEMAS).
LIT_SEARCH_TOOL_NAME = "search_literature"
# (wording kept away from common article-title phrases: the description is fingerprinted by the disclosure guard and the answer card carries article titles)
LIT_SEARCH_TOOL_DESCRIPTION = (
    "Look up published guidelines and research articles when the latest user message asks about a guideline, literature, new knowledge or the latest evidence. "
    "Never use it for this laboratory's own data, results, reports or schedules. "
    "Send general medical search terms only, preferably in English; never send patient names, identifiers, accession numbers, birth dates or contact details."
)
LIT_SEARCH_TOOL_SCHEMA: Dict[str, Any] = {
    "type": "function",
    "function": {
        "name": LIT_SEARCH_TOOL_NAME,
        "description": LIT_SEARCH_TOOL_DESCRIPTION,
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "General medical search terms only (max 200 characters)."},
                "max_results": {"type": "integer", "minimum": 1, "maximum": 8},
                "from_year": {"type": "integer", "description": "Optional earliest publication year."},
            },
            "required": ["query"],
        },
    },
}
# local-knowledge 1214: two more opt-in tools, same pattern as the literature tool (advertised only with their flag on; names / descriptions are always
# fingerprinted by the disclosure guard through ALL_TOOL_SCHEMAS).  Docs: docs/digital-employee/local_knowledge_1214_v1.md.
SNOMED_TOOL_NAME = "lookup_snomed"
# (wording kept away from phrases that occur in terminology / guideline text: the description is fingerprinted and the answer cards carry that text)
SNOMED_TOOL_DESCRIPTION = (
    "Find a coded clinical concept in the locally installed terminology release, by words or by its numeric concept identifier, when the latest user message "
    "asks for a code, a coded term or how two concepts relate. Send clinical words only (never patient details) or the numeric identifier."
)
SNOMED_TOOL_SCHEMA: Dict[str, Any] = {
    "type": "function",
    "function": {
        "name": SNOMED_TOOL_NAME,
        "description": SNOMED_TOOL_DESCRIPTION,
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Clinical words in English or Traditional Chinese (max 200 characters)."},
                "sctid": {"type": "string", "description": "Numeric concept identifier (6 to 18 digits)."},
                "relation": {"type": "string", "enum": ["none", "parents", "children", "ancestors"]},
            },
        },
    },
}
LOCAL_KB_TOOL_NAME = "search_local_guidelines"
LOCAL_KB_TOOL_DESCRIPTION = (
    "Search the reference documents stored inside this deployment when the latest user message asks what such a document states, for example the "
    "cut-off values for a drug and organism pair. Never use it for this laboratory's own data or patients. Send short general words in English "
    "(drug and organism names), never patient details."
)
LOCAL_KB_TOOL_SCHEMA: Dict[str, Any] = {
    "type": "function",
    "function": {
        "name": LOCAL_KB_TOOL_NAME,
        "description": LOCAL_KB_TOOL_DESCRIPTION,
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "General search words only (max 200 characters)."},
                "doc_id": {"type": "string", "description": "Optional document id."},
                "edition": {"type": "string", "description": "Optional edition, only when the user names one."},
            },
            "required": ["query"],
        },
    },
}
ALL_TOOL_SCHEMAS: List[Dict[str, Any]] = [*AGENT_TOOLS_SCHEMA, LIT_SEARCH_TOOL_SCHEMA, SNOMED_TOOL_SCHEMA, LOCAL_KB_TOOL_SCHEMA]


def lit_search_enabled(settings: Any) -> bool:
    """Strictly a boolean True (fail closed: a mock / string / missing attribute means OFF)."""
    return settings is not None and getattr(settings, "lit_search_enabled", False) is True


def snomed_lookup_enabled(settings: Any) -> bool:
    """local-knowledge 1214: SNOMED_LOOKUP_ENABLED, strictly a boolean True (fail closed)."""
    return settings is not None and getattr(settings, "snomed_lookup_enabled", False) is True


def local_kb_enabled(settings: Any) -> bool:
    """local-knowledge 1214: LOCAL_KB_ENABLED, strictly a boolean True (fail closed)."""
    return settings is not None and getattr(settings, "local_kb_enabled", False) is True


def tools_for(settings: Any) -> List[Dict[str, Any]]:
    """The function tools a provider advertises for this deployment (AGENT_TOOLS_SCHEMA + each opt-in tool whose flag is on)."""
    tools = list(AGENT_TOOLS_SCHEMA)
    if lit_search_enabled(settings):
        tools.append(LIT_SEARCH_TOOL_SCHEMA)
    if snomed_lookup_enabled(settings):
        tools.append(SNOMED_TOOL_SCHEMA)
    if local_kb_enabled(settings):
        tools.append(LOCAL_KB_TOOL_SCHEMA)
    return tools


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
