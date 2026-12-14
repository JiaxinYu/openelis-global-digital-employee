from __future__ import annotations

import ipaddress
import re
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import urlparse

from app.core.config import Settings

# Internal Docker / local hostnames permitted in local_only mode.
# Any other single-label (Docker service) name or internal FQDN must be listed explicitly via
# the LOCAL_LLM_HOSTS setting; it is never treated as local just because DNS says so.
_LOCAL_SAFE_HOSTNAMES = {"localhost", "ollama", "vllm", "local-llm"}

# Address ranges that count as "local / private". Deliberately explicit instead of
# ``ipaddress.ip_address(...).is_private``, which also includes 198.18.0.0/15 (RFC 2544 benchmarking),
# the range that fake-IP DNS resolvers and transparent proxies hand out for *public* hostnames.
_LOCAL_NETWORKS = tuple(
    ipaddress.ip_network(n)
    for n in (
        "127.0.0.0/8",
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "169.254.0.0/16",
        "::1/128",
        "fc00::/7",
        "fe80::/10",
    )
)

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


def parse_local_llm_hosts(raw: Optional[str]) -> frozenset:
    """Parse the comma/space separated LOCAL_LLM_HOSTS allowlist into lower-case host names.

    An entry starting with a dot (``.corp.example``) allows every host name ending with that suffix.
    """
    if not raw:
        return frozenset()
    return frozenset(h.strip().lower().rstrip(".") for h in re.split(r"[,\s]+", raw) if h.strip())


def _is_local_ip_literal(host: str) -> Optional[bool]:
    """True/False for an IP literal, None when ``host`` is not an IP literal."""
    try:
        ip_obj = ipaddress.ip_address(host)
    except ValueError:
        return None
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        ip_obj = ip_obj.ipv4_mapped
    return any(ip_obj in net for net in _LOCAL_NETWORKS)


def is_local_or_private_url(url: str, extra_local_hosts: Iterable[str] = ()) -> bool:
    """Return True iff url points strictly to localhost or a private/internal network host.

    The decision is made from the URL text only and NEVER from DNS answers: a resolver can return
    fake-IP / private addresses for public names (sandbox or proxy networks) or be rebound, which
    would make a cloud endpoint look local and silently disable local_only enforcement and PHI
    redaction. Anything that is not clearly local (loopback/private IP literal, localhost, a built-in
    container name, a ``.local``/``.internal`` name, or an entry of ``extra_local_hosts``) is treated
    as cloud.
    """
    if not url or not url.strip():
        return False
    try:
        parsed = urlparse(url.strip())
        hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https") or not hostname:
        return False

    literal = _is_local_ip_literal(hostname)
    if literal is not None:
        return literal

    if hostname in _LOCAL_SAFE_HOSTNAMES or hostname.endswith(".local") or hostname.endswith(".internal"):
        return True

    for entry in extra_local_hosts or ():
        entry = entry.strip().lower().rstrip(".")
        if not entry:
            continue
        if entry.startswith("."):
            if hostname.endswith(entry):
                return True
        elif hostname == entry:
            return True

    return False


# medgemma-switch 1214: the tailnet (Tailscale) address range, RFC 6598 shared address space.  Counted as local ONLY for LLM_PROVIDER=local_openai
# (our own server reached over the tailnet); what openai_compatible treats as local is deliberately unchanged.
_TAILNET_NETWORK = ipaddress.ip_network("100.64.0.0/10")


def is_tailnet_ip_literal(host: str) -> bool:
    """True iff ``host`` is an IPv4 literal (or IPv4-mapped IPv6 literal) inside 100.64.0.0/10.  Host names are never resolved."""
    try:
        ip_obj = ipaddress.ip_address((host or "").strip().strip("[]"))
    except ValueError:
        return False
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        ip_obj = ip_obj.ipv4_mapped
    return isinstance(ip_obj, ipaddress.IPv4Address) and ip_obj in _TAILNET_NETWORK


def is_local_or_tailnet_url(url: str, extra_local_hosts: Iterable[str] = ()) -> bool:
    """``is_local_or_private_url`` plus a tailnet IP literal (100.64.0.0/10).  Decided from the URL text only (never DNS)."""
    if is_local_or_private_url(url, extra_local_hosts=extra_local_hosts):
        return True
    try:
        parsed = urlparse((url or "").strip())
        hostname = (parsed.hostname or "").strip().lower()
    except ValueError:
        return False
    return parsed.scheme in ("http", "https") and bool(hostname) and is_tailnet_ip_literal(hostname)


def is_local_llm_endpoint(settings: Settings) -> bool:
    """Apply ``is_local_or_private_url`` to the configured LLM base URL (honours LOCAL_LLM_HOSTS).

    LLM_PROVIDER=local_openai: the endpoint is LOCAL_LLM_BASE_URL and a tailnet IP literal also counts (``is_local_or_tailnet_url``)."""
    extra = parse_local_llm_hosts(getattr(settings, "local_llm_hosts", ""))
    if getattr(settings, "llm_provider", "") == "local_openai":
        return is_local_or_tailnet_url(str(getattr(settings, "local_llm_base_url", "") or ""), extra_local_hosts=extra)
    if extra:
        return is_local_or_private_url(settings.llm_base_url, extra_local_hosts=extra)
    return is_local_or_private_url(settings.llm_base_url)


def validate_privacy_mode_on_startup(settings: Settings) -> None:
    """FR-006.2 Fail-Closed startup check for DEPLOYMENT_PRIVACY_MODE=local_only."""
    if settings.deployment_privacy_mode != "local_only":
        return

    if settings.llm_provider == "mock":
        return

    if settings.llm_provider in ("gemini", "anthropic", "azure_openai"):
        raise RuntimeError(
            f"FAIL-CLOSED PRIVACY VIOLATION: LLM_PROVIDER='{settings.llm_provider}' "
            "is a cloud provider and is strictly forbidden when DEPLOYMENT_PRIVACY_MODE='local_only'."
        )

    if settings.llm_provider == "openai_compatible":
        if not settings.llm_base_url or not is_local_llm_endpoint(settings):
            raise RuntimeError(
                f"FAIL-CLOSED PRIVACY VIOLATION: LLM_BASE_URL='{settings.llm_base_url}' "
                "is not clearly localhost, a private-network IP or an allow-listed local host (LOCAL_LLM_HOSTS) in DEPLOYMENT_PRIVACY_MODE='local_only'."
            )
        return

    if settings.llm_provider == "local_openai":
        if getattr(settings, "local_llm_fallback_to_azure", False):
            raise RuntimeError(
                "FAIL-CLOSED PRIVACY VIOLATION: LOCAL_LLM_FALLBACK_TO_AZURE=true would send prompts to a cloud provider; "
                "it is forbidden when DEPLOYMENT_PRIVACY_MODE='local_only'."
            )
        if not getattr(settings, "local_llm_base_url", "") or not is_local_llm_endpoint(settings):
            raise RuntimeError(
                "FAIL-CLOSED PRIVACY VIOLATION: LOCAL_LLM_BASE_URL is not clearly localhost, a private-network / tailnet (100.64.0.0/10) IP "
                "or an allow-listed local host (LOCAL_LLM_HOSTS) in DEPLOYMENT_PRIVACY_MODE='local_only'."
            )
        return

    raise RuntimeError(
        f"FAIL-CLOSED PRIVACY VIOLATION: Unsupported LLM_PROVIDER='{settings.llm_provider}' in local_only mode."
    )


def requires_phi_redaction(settings: Settings) -> bool:
    """Return True when prompts will be sent to an external cloud LLM endpoint."""
    if settings.llm_provider == "mock":
        return False
    if settings.llm_provider in ("gemini", "anthropic", "azure_openai"):
        return True
    if settings.llm_provider == "openai_compatible":
        return not is_local_llm_endpoint(settings)
    if settings.llm_provider == "local_openai":
        # LOCAL_LLM_PHI_REDACTION=on (default): the same redaction as Azure.  auto: skipped only for a loopback / private / tailnet / allow-listed endpoint.
        if str(getattr(settings, "local_llm_phi_redaction", "on") or "on").lower() == "auto":
            return not is_local_llm_endpoint(settings)
        return True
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


_WEAK_BRIDGE_SECRETS = {"dev-only-bridge-secret-change-in-production", "change-me", "changeme", "change_me", "secret", "password"}
MIN_BRIDGE_SECRET_LEN = 16


def validate_bridge_secret_on_startup(settings: Settings) -> None:
    """T33-SAST-01: fail closed when BRIDGE_SHARED_SECRET is the published dev default, a placeholder, or shorter than 16 characters
    (anyone who can reach the api port could forge any identity, including Global Administrator, with a known secret).
    DE_ALLOW_DEV_BRIDGE_SECRET=true is the explicit local-development opt-out."""
    if settings.de_allow_dev_bridge_secret:
        return
    sec = settings.bridge_shared_secret or ""
    if sec.strip().lower() in _WEAK_BRIDGE_SECRETS or len(sec) < MIN_BRIDGE_SECRET_LEN:
        raise RuntimeError(
            "FAIL-CLOSED: BRIDGE_SHARED_SECRET is unset, a placeholder or shorter than %d characters; set a random secret "
            "(DE_ALLOW_DEV_BRIDGE_SECRET=true only for local development)." % MIN_BRIDGE_SECRET_LEN
        )
