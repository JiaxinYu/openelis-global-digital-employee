from __future__ import annotations

import ipaddress
import re
import socket
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import urlparse

from app.core.config import Settings

# Internal Docker / local hostnames permitted in local_only mode
_LOCAL_SAFE_HOSTNAMES = {"localhost", "127.0.0.1", "::1", "ollama", "vllm", "local-llm"}

_SENSITIVE_LOG_KEYS = {
    "secret",
    "secret_encrypted",
    "webhook_secret",
    "api_key",
    "llm_api_key",
    "password",
    "bridge_shared_secret",
    "authorization",
    "x-oe-agent-signature",
    "x-oe-webhook-signature",
    "token",
    "csrf",
    "cookie",
}


def is_local_or_private_url(url: str) -> bool:
    """Return True iff url points strictly to localhost or a private/internal network host."""
    if not url or not url.strip():
        return False
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https"):
        return False
    hostname = (parsed.hostname or "").strip().lower()
    if not hostname:
        return False

    if hostname in _LOCAL_SAFE_HOSTNAMES or hostname.endswith(".local") or hostname.endswith(".internal"):
        return True

    # Direct IP literal check
    try:
        ip_obj = ipaddress.ip_address(hostname)
        return ip_obj.is_loopback or ip_obj.is_private
    except ValueError:
        pass

    # If hostname has no dots (e.g., Docker Compose service name `ollama`), verify DNS or treat as private container DNS
    if "." not in hostname:
        return True

    # Resolve FQDN and ensure EVERY resolved IP is private or loopback
    try:
        infos = socket.getaddrinfo(hostname, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
    except OSError:
        return False

    if not infos:
        return False
    for info in infos:
        ip_str = info[4][0]
        try:
            ip_obj = ipaddress.ip_address(ip_str)
            if not (ip_obj.is_loopback or ip_obj.is_private):
                return False
        except ValueError:
            return False
    return True


def validate_privacy_mode_on_startup(settings: Settings) -> None:
    """FR-006.2 Fail-Closed startup check for DEPLOYMENT_PRIVACY_MODE=local_only."""
    if settings.deployment_privacy_mode != "local_only":
        return

    if settings.llm_provider == "mock":
        return

    if settings.llm_provider in ("gemini", "anthropic"):
        raise RuntimeError(
            f"FAIL-CLOSED PRIVACY VIOLATION: LLM_PROVIDER='{settings.llm_provider}' "
            "is a cloud provider and is strictly forbidden when DEPLOYMENT_PRIVACY_MODE='local_only'."
        )

    if settings.llm_provider == "openai_compatible":
        if not settings.llm_base_url or not is_local_or_private_url(settings.llm_base_url):
            raise RuntimeError(
                f"FAIL-CLOSED PRIVACY VIOLATION: LLM_BASE_URL='{settings.llm_base_url}' "
                "does not resolve to localhost or a private internal network in DEPLOYMENT_PRIVACY_MODE='local_only'."
            )
        return

    raise RuntimeError(
        f"FAIL-CLOSED PRIVACY VIOLATION: Unsupported LLM_PROVIDER='{settings.llm_provider}' in local_only mode."
    )


def requires_phi_redaction(settings: Settings) -> bool:
    """Return True when prompts will be sent to an external cloud LLM endpoint."""
    if settings.llm_provider == "mock":
        return False
    if settings.llm_provider in ("gemini", "anthropic"):
        return True
    if settings.llm_provider == "openai_compatible":
        return not is_local_or_private_url(settings.llm_base_url)
    return True


class PHIRedactor:
    """De-identifies clinical PHI/PII before sending prompts to external cloud LLMs."""

    EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
    PHONE_RE = re.compile(
        r"(?<!\w)(?:\+?\d{1,3}[\s.-]?)?(?:\(?\d{2,4}\)?[\s.-]?)\d{3,4}[\s.-]?\d{3,4}(?!\w)"
    )
    # National IDs / SSN / Taiwan National ID / OpenELIS ST Number / Subject Number
    NATIONAL_ID_RE = re.compile(
        r"\b(?:[A-Z][12]\d{8}|\d{3}-\d{2}-\d{4}|(?:ST|MRN|PAT|NID)[-_\s]?\d{4,12})\b",
        re.IGNORECASE,
    )
    # Labeled DOB / Birth Date
    DOB_RE = re.compile(
        r"(?i)(\b(?:dob|birth\s*date|date\s*of\s*birth|出生日期|生日)\s*[:：=]?\s*)(\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/]\d{4})"
    )
    # Labeled Patient Name (English & Chinese)
    PATIENT_NAME_RE = re.compile(
        r"(?i)(\b(?:patient(?:\s+name)?|full\s*name|name)\s*[:：=]\s*)([A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2})|((?:病患(?:姓名)?|病人(?:姓名)?|姓名)\s*[:：=]\s*)([\u4e00-\u9fff]{2,4})"
    )

    def redact_text(
        self,
        text: str,
        known_patient_names: Optional[Iterable[str]] = None,
    ) -> Tuple[str, Dict[str, str]]:
        if not text:
            return text, {}

        mapping: Dict[str, str] = {}
        counters = {"PATIENT": 0, "ID": 0, "PHONE": 0, "EMAIL": 0, "DOB": 0}

        def _register(kind: str, raw: str) -> str:
            for placeholder, orig in mapping.items():
                if orig == raw:
                    return placeholder
            counters[kind] += 1
            placeholder = f"[REDACTED_{kind}_{counters[kind]}]"
            mapping[placeholder] = raw
            return placeholder

        redacted = text

        if known_patient_names:
            for name in known_patient_names:
                clean = (name or "").strip()
                if len(clean) >= 2:
                    token = _register("PATIENT", clean)
                    redacted = re.sub(re.escape(clean), token, redacted, flags=re.IGNORECASE)

        redacted = self.EMAIL_RE.sub(lambda m: _register("EMAIL", m.group(0)), redacted)
        redacted = self.DOB_RE.sub(
            lambda m: f"{m.group(1)}{_register('DOB', m.group(2))}", redacted
        )
        redacted = self.NATIONAL_ID_RE.sub(lambda m: _register("ID", m.group(0)), redacted)

        def _replace_name(m: re.Match[str]) -> str:
            if m.group(1) and m.group(2):
                return f"{m.group(1)}{_register('PATIENT', m.group(2))}"
            if m.group(3) and m.group(4):
                return f"{m.group(3)}{_register('PATIENT', m.group(4))}"
            return m.group(0)

        redacted = self.PATIENT_NAME_RE.sub(_replace_name, redacted)
        redacted = self.PHONE_RE.sub(
            lambda m: _register("PHONE", m.group(0))
            if sum(c.isdigit() for c in m.group(0)) >= 8
            else m.group(0),
            redacted,
        )

        return redacted, mapping

    def redact_messages(
        self,
        messages: List[Dict[str, Any]],
        known_patient_names: Optional[Iterable[str]] = None,
    ) -> Tuple[List[Dict[str, Any]], Dict[str, str]]:
        combined_mapping: Dict[str, str] = {}
        result: List[Dict[str, Any]] = []
        for msg in messages:
            cloned = dict(msg)
            content = cloned.get("content")
            if isinstance(content, str):
                redacted_content, m = self.redact_text(content, known_patient_names)
                cloned["content"] = redacted_content
                combined_mapping.update(m)
            result.append(cloned)
        return result, combined_mapping


def scrub_sensitive_data(obj: Any) -> Any:
    """Recursively mask secrets and PHI patterns before writing structured logs."""
    redactor = PHIRedactor()
    if isinstance(obj, dict):
        cleaned: Dict[str, Any] = {}
        for k, v in obj.items():
            key_lower = str(k).lower()
            if key_lower in _SENSITIVE_LOG_KEYS or any(
                s in key_lower for s in ("secret", "password", "api_key", "token")
            ):
                cleaned[k] = "[REDACTED_SECRET]"
            else:
                cleaned[k] = scrub_sensitive_data(v)
        return cleaned
    if isinstance(obj, list):
        return [scrub_sensitive_data(item) for item in obj]
    if isinstance(obj, str):
        redacted, _ = redactor.redact_text(obj)
        return redacted
    return obj
