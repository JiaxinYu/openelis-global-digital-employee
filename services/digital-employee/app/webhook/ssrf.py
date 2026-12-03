from __future__ import annotations

import ipaddress
import socket
from typing import Callable, List, Optional, Tuple
from urllib.parse import urlparse

from app.core.config import Settings
from app.core.errors import AgentError
from app.core.logging import metrics_registry

BLOCKED_CIDRS = [
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("100.64.0.0/10"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
    ipaddress.ip_network("::/128"),
]


def is_ip_blocked(ip_str: str) -> bool:
    ip_obj = ipaddress.ip_address(ip_str)
    # Handle IPv4-mapped IPv6 addresses like ::ffff:127.0.0.1
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        ip_obj = ip_obj.ipv4_mapped
    if (
        ip_obj.is_loopback
        or ip_obj.is_private
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    ):
        return True
    for net in BLOCKED_CIDRS:
        if ip_obj.version == net.version and ip_obj in net:
            return True
    return False


def _matches_allowlist(hostname: str, port: Optional[int], allowlist: List[str]) -> bool:
    host_l = hostname.lower()
    host_port = f"{host_l}:{port}" if port is not None else host_l
    for entry in allowlist:
        e = entry.strip().lower()
        if not e:
            continue
        if e == host_l or e == host_port:
            return True
    return False


def validate_webhook_url(
    target_url: str,
    settings: Settings,
    resolver: Optional[Callable[[str, int], List[str]]] = None,
) -> Tuple[str, List[str]]:
    """Strict SSRF validator for Webhook URLs (FR-003.2).

    Returns (normalized_url, resolved_ips).
    Raises AgentError('WEBHOOK_SSRF_BLOCKED', 400) on any violation.
    """
    raw = (target_url or "").strip()
    if not raw:
        raise AgentError(
            code="VALIDATION_ERROR",
            status_code=422,
            message="Webhook target_url is required.",
            localized_message="請提供 Webhook 目標網址。",
        )

    parsed = urlparse(raw)
    scheme = (parsed.scheme or "").lower()
    hostname = (parsed.hostname or "").strip()
    port = parsed.port

    if parsed.username or parsed.password:
        metrics_registry.inc("webhook_ssrf_blocked_total")
        raise AgentError(
            code="WEBHOOK_SSRF_BLOCKED",
            status_code=400,
            message="Webhook URL must not contain embedded credentials.",
            localized_message="Webhook 網址不可包含內嵌帳號密碼。",
        )

    if not hostname:
        metrics_registry.inc("webhook_ssrf_blocked_total")
        raise AgentError(
            code="WEBHOOK_SSRF_BLOCKED",
            status_code=400,
            message="Webhook URL is missing a valid hostname.",
            localized_message="Webhook 網址缺少有效的主機名稱。",
        )

    # 1. Protocol enforcement: HTTPS only unless exact match in WEBHOOK_ALLOW_HTTP_ALLOWLIST
    if scheme == "https":
        effective_port = port or 443
    elif scheme == "http":
        effective_port = port or 80
        if not _matches_allowlist(hostname, port, settings.webhook_http_allowlist):
            metrics_registry.inc("webhook_ssrf_blocked_total")
            raise AgentError(
                code="WEBHOOK_SSRF_BLOCKED",
                status_code=400,
                message=f"Insecure HTTP scheme is blocked for host '{hostname}'. HTTPS is required.",
                localized_message=f"基於安全原則，主機 '{hostname}' 僅允許使用 HTTPS 協定。",
            )
    else:
        metrics_registry.inc("webhook_ssrf_blocked_total")
        raise AgentError(
            code="WEBHOOK_SSRF_BLOCKED",
            status_code=400,
            message=f"Unsupported URL scheme '{scheme}'. Only HTTPS is allowed.",
            localized_message=f"不支援的網址協定 '{scheme}'，僅允許 HTTPS。",
        )

    # 2. Check if internal IP override is explicitly allowlisted for this exact host/host:port
    internal_allowed = _matches_allowlist(hostname, port, settings.webhook_internal_allowlist)

    # 3. Resolve DNS right before validation / dispatch
    resolved_ips: List[str] = []
    try:
        # Check if literal IP first
        ipaddress.ip_address(hostname)
        resolved_ips = [hostname]
    except ValueError:
        if resolver is not None:
            resolved_ips = resolver(hostname, effective_port)
        else:
            try:
                infos = socket.getaddrinfo(hostname, effective_port, type=socket.SOCK_STREAM)
                resolved_ips = list(dict.fromkeys(info[4][0] for info in infos))
            except OSError as exc:
                metrics_registry.inc("webhook_ssrf_blocked_total")
                raise AgentError(
                    code="WEBHOOK_SSRF_BLOCKED",
                    status_code=400,
                    message=f"Failed to resolve webhook hostname '{hostname}': {exc}",
                    localized_message=f"無法解析 Webhook 主機名稱 '{hostname}'。",
                )

    if not resolved_ips:
        metrics_registry.inc("webhook_ssrf_blocked_total")
        raise AgentError(
            code="WEBHOOK_SSRF_BLOCKED",
            status_code=400,
            message=f"Webhook hostname '{hostname}' resolved to no IP addresses.",
            localized_message=f"Webhook 主機名稱 '{hostname}' 未解析出任何 IP 位址。",
        )

    # 4. Validate EVERY resolved IP against RFC1918 / loopback / link-local / metadata / IPv6 private
    for ip_str in resolved_ips:
        ip_explicitly_allowed = internal_allowed or _matches_allowlist(
            ip_str, port, settings.webhook_internal_allowlist
        )
        if is_ip_blocked(ip_str) and not ip_explicitly_allowed:
            metrics_registry.inc("webhook_ssrf_blocked_total")
            raise AgentError(
                code="WEBHOOK_SSRF_BLOCKED",
                status_code=400,
                message=f"Webhook target '{hostname}' resolved to blocked internal/private IP '{ip_str}'.",
                localized_message=f"Webhook 目標 '{hostname}' 解析至受阻擋的內部或私有 IP ({ip_str})。",
            )

    return raw, resolved_ips
