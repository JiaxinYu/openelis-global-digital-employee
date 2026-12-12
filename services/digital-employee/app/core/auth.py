from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Set

from fastapi import Depends, Request

from app.llm.lang import canonical_reply_locale
from app.core.config import Settings, get_settings
from app.core.errors import AgentError

# Normalized role name constants matching OpenELIS Global 2 roles
ROLE_GLOBAL_ADMIN = "global administrator"
ROLE_ADMIN = "admin"
ROLE_REPORTS = "reports"
ROLE_RESULTS = "results"
ROLE_VALIDATION = "validation"
ROLE_RECEPTION = "reception"
ROLE_NONCONFORMITY = "nonconformity"
ROLE_AUDIT_TRAIL = "audit trail"
ROLE_USER_ACCOUNT_ADMIN = "user account administrator"

# FR-002.1 RBAC requirements per built-in template (normalized lowercase)
TEMPLATE_REQUIRED_ROLES: Dict[str, Set[str]] = {
    "REPORT_LAB_VOLUME": {ROLE_REPORTS, ROLE_RESULTS},
    "REPORT_TAT_SUMMARY": {ROLE_REPORTS, ROLE_RESULTS, ROLE_VALIDATION},   # OWC2-06 (decided 2026-12-11): technicians may read THEIR OWN unit's TAT aggregate (unit scope = DB-side de_scope, identifier columns stripped)
    "REPORT_PENDING_VALIDATION": {ROLE_VALIDATION, ROLE_REPORTS},
    "MONITOR_OVERDUE_TESTS": {ROLE_RESULTS, ROLE_VALIDATION},
    "MONITOR_ABNORMAL_RESULTS": {ROLE_RESULTS, ROLE_VALIDATION},
    "MONITOR_OPEN_NONCONFORMITIES": {ROLE_NONCONFORMITY, ROLE_ADMIN},
}

# Table-level RBAC restrictions for Guarded Read-Only SQL (FR-004.1)
CLINLIMS_BASE_TABLES: Set[str] = {
    "sample",
    "sample_item",
    "analysis",
    "test",
    "test_section",
    "type_of_sample",
    "status_of_sample",
    "panel",
    "organization",
    "sample_organization",
    "localization",
    "localization_value",
    "dictionary",
    "test_result",
    "analyte",
}

CLINLIMS_RESULT_TABLES: Set[str] = {"result"}
CLINLIMS_PATIENT_TABLES: Set[str] = {"patient", "person", "sample_human"}
CLINLIMS_NCE_TABLES: Set[str] = {"nc_event", "nce_category", "nce_type"}

ALL_WHITELISTED_CLINLIMS_TABLES: Set[str] = (
    CLINLIMS_BASE_TABLES
    | CLINLIMS_RESULT_TABLES
    | CLINLIMS_PATIENT_TABLES
    | CLINLIMS_NCE_TABLES
)


def normalize_role(role: str) -> str:
    return " ".join(role.strip().lower().split())


def _has_nul(obj) -> bool:
    if isinstance(obj, str):
        return "\x00" in obj
    if isinstance(obj, dict):
        return any(_has_nul(k) or _has_nul(v) for k, v in obj.items())
    if isinstance(obj, (list, tuple)):
        return any(_has_nul(v) for v in obj)
    return False


@dataclass
class AgentUserContext:
    user_id: str
    login_name: str
    roles: List[str] = field(default_factory=list)
    lab_units: List[str] = field(default_factory=list)
    locale: str = "en"
    reply_locale: str = "en"  # full OpenELIS locale (fr, zh-CN, ...) for the LLM reply language; `locale` stays the coarse zh-TW/en switch
    first_name: str = ""
    last_name: str = ""
    nonce: str = ""
    client_ip: str = ""
    is_demo: bool = False  # login is one of ACL_DEMO_LOGINS (shared DEMO account; bound to the single unit ACL_DEMO_UNIT, OWC1-01)

    @property
    def scope_all(self) -> bool:
        """Whole-hospital request (administrators only).  OWC1-01: the shared DEMO account is NEVER whole-hospital; it carries one unit (or none).
        Only a REQUEST: the database honours it for admins / de_scope.all_scope_logins only."""
        return self.is_global_admin and not self.is_demo

    @property
    def normalized_roles(self) -> Set[str]:
        return {normalize_role(r) for r in self.roles if r and r.strip()}

    @property
    def is_global_admin(self) -> bool:
        nr = self.normalized_roles
        return ROLE_GLOBAL_ADMIN in nr or ROLE_ADMIN in nr

    def has_any_role(self, required: Iterable[str]) -> bool:
        if self.is_global_admin:
            return True
        nr = self.normalized_roles
        return any(normalize_role(r) in nr for r in required)

    def can_use_template(self, template_code: str) -> bool:
        if template_code not in TEMPLATE_REQUIRED_ROLES:
            return False
        return self.has_any_role(TEMPLATE_REQUIRED_ROLES[template_code])

    def allowed_templates(self) -> List[str]:
        return [
            code
            for code in TEMPLATE_REQUIRED_ROLES
            if self.can_use_template(code)
        ]

    def can_manage_webhooks(self) -> bool:
        return self.is_global_admin

    def can_view_webhooks(self) -> bool:
        return self.is_global_admin                       # OWC1-12: target URLs of every owner (may embed a path token) are for the administrator only

    def can_view_all_audit_logs(self) -> bool:
        return ROLE_GLOBAL_ADMIN in self.normalized_roles

    def can_run_analytics(self) -> bool:
        return self.is_global_admin or self.has_any_role(
            {ROLE_REPORTS, ROLE_RESULTS, ROLE_VALIDATION, ROLE_NONCONFORMITY}
        )

    def allowed_clinlims_tables(self) -> Set[str]:
        if self.is_global_admin:
            return set(ALL_WHITELISTED_CLINLIMS_TABLES)
        tables: Set[str] = set()
        if self.can_run_analytics() or self.has_any_role({ROLE_RECEPTION}):
            tables |= CLINLIMS_BASE_TABLES
        if self.has_any_role({ROLE_RESULTS, ROLE_VALIDATION, ROLE_REPORTS}):
            tables |= CLINLIMS_RESULT_TABLES
        if self.has_any_role({ROLE_RECEPTION, ROLE_RESULTS, ROLE_VALIDATION}):
            tables |= CLINLIMS_PATIENT_TABLES
        if self.has_any_role({ROLE_NONCONFORMITY, ROLE_ADMIN}):
            tables |= CLINLIMS_NCE_TABLES
        return tables

    def can_fill_page(self, route: str) -> bool:
        if self.is_global_admin:
            return True
        r = (route or "").lower()
        if "/admin" in r or "/masterlistspage" in r:
            return False
        if any(p in r for p in ("/samplepatiententry", "/order/", "/genericsample", "/patient")):
            return self.has_any_role({ROLE_RECEPTION})
        if any(p in r for p in ("/validation", "/resultvalidation", "/accessionvalidation")):
            return self.has_any_role({ROLE_VALIDATION})
        if any(p in r for p in ("/result", "/workplan")):
            return self.has_any_role({ROLE_RESULTS, ROLE_VALIDATION})
        if "/nonconform" in r:
            return self.has_any_role({ROLE_NONCONFORMITY, ROLE_RECEPTION, ROLE_RESULTS})
        return True


def sign_bridge_context(
    context_payload: Dict[str, object],
    shared_secret: str,
    timestamp: Optional[int] = None,
) -> Dict[str, str]:
    """Generate signed Bridge headers (canonical format shared with Spring Boot Bridge)."""
    ts = str(int(time.time()) if timestamp is None else int(timestamp))
    raw_json = json.dumps(context_payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    context_b64 = base64.b64encode(raw_json).decode("ascii")
    signing_input = f"{ts}.{context_b64}".encode("utf-8")
    digest = hmac.new(shared_secret.encode("utf-8"), signing_input, hashlib.sha256).hexdigest()
    return {
        "X-OE-Agent-Context": context_b64,
        "X-OE-Agent-Timestamp": ts,
        "X-OE-Agent-Signature": f"sha256={digest}",
    }


def verify_bridge_headers(
    context_b64: Optional[str],
    timestamp_str: Optional[str],
    signature_header: Optional[str],
    settings: Settings,
    client_ip: str = "",
    now_ts: Optional[float] = None,
    nonce_store=None,
) -> AgentUserContext:
    if not context_b64 or not timestamp_str or not signature_header:
        raise AgentError(
            code="INVALID_BRIDGE_SIGNATURE",
            status_code=401,
            message="Missing required OpenELIS bridge authentication headers.",
            localized_message="缺少必要的 OpenELIS 代理認證標頭。",
        )

    try:
        ts_val = int(timestamp_str.strip())
    except ValueError:
        raise AgentError(
            code="INVALID_BRIDGE_SIGNATURE",
            status_code=401,
            message="Invalid bridge timestamp format.",
            localized_message="代理時間戳記格式無效。",
        )

    current_ts = time.time() if now_ts is None else now_ts
    if abs(current_ts - ts_val) > settings.bridge_max_skew_seconds:
        raise AgentError(
            code="INVALID_BRIDGE_SIGNATURE",
            status_code=401,
            message="Bridge request timestamp outside allowed 30-second replay window.",
            localized_message="代理請求時間戳記超出 30 秒安全視窗，已拒絕存取。",
        )

    provided_sig = signature_header.strip()
    if provided_sig.lower().startswith("sha256="):
        provided_sig = provided_sig[7:]

    signing_input = f"{timestamp_str.strip()}.{context_b64.strip()}".encode("utf-8")
    expected_sig = hmac.new(
        settings.bridge_shared_secret.encode("utf-8"),
        signing_input,
        hashlib.sha256,
    ).hexdigest()

    if not hmac.compare_digest(provided_sig.lower(), expected_sig.lower()):
        raise AgentError(
            code="INVALID_BRIDGE_SIGNATURE",
            status_code=401,
            message="Bridge HMAC-SHA256 signature verification failed.",
            localized_message="代理 HMAC-SHA256 簽章驗證失敗。",
        )

    try:
        raw_bytes = base64.b64decode(context_b64.strip(), validate=True)
        payload = json.loads(raw_bytes.decode("utf-8"))
    except Exception:
        raise AgentError(
            code="INVALID_BRIDGE_SIGNATURE",
            status_code=401,
            message="Malformed bridge context payload.",
            localized_message="代理上下文格式錯誤。",
        )

    if _has_nul(payload):             # T33-B1-08: a NUL in any identity field can never be a real OE login and would crash the DB layer (500)
        raise AgentError(
            code="INVALID_BRIDGE_SIGNATURE",
            status_code=401,
            message="Malformed bridge context payload.",
            localized_message="代理上下文格式錯誤。",
        )
    user_id = str(payload.get("user_id", "")).strip()
    login_name = str(payload.get("login_name", "")).strip()
    nonce = str(payload.get("nonce") or "").strip()
    if settings.bridge_require_nonce:
        if not nonce:
            raise AgentError(
                code="INVALID_BRIDGE_SIGNATURE",
                status_code=401,
                message="Bridge context has no nonce.",
                localized_message="代理上下文缺少 nonce。",
            )
        from app.core.nonce import get_nonce_store

        store = nonce_store or get_nonce_store(settings)
        if not store.check_and_store(nonce, now=current_ts):
            exc = AgentError(
                code="BRIDGE_REPLAY",
                status_code=409,
                message="Bridge nonce was already used (replay refused).",
                localized_message="代理 nonce 已使用過，重放請求已拒絕。",
            )
            exc.audit_actor = {"user_id": user_id, "login_name": login_name}  # type: ignore[attr-defined]
            raise exc
    if not user_id:
        raise AgentError(
            code="UNAUTHORIZED",
            status_code=401,
            message="Authenticated OpenELIS user_id is missing.",
            localized_message="缺少已驗證的 OpenELIS 使用者識別碼。",
        )

    raw_roles = payload.get("roles") or []
    roles = [str(r).strip() for r in raw_roles if str(r).strip()]
    raw_lab_units = payload.get("lab_units") or []
    lab_units = [str(u).strip() for u in raw_lab_units if str(u).strip()]
    locale = str(payload.get("locale") or "en").strip() or "en"
    reply_locale = canonical_reply_locale(locale)
    if locale.lower().startswith("zh"):
        locale = "zh-TW"
    else:
        locale = "en"

    is_demo = login_name in set(settings.demo_logins)
    if is_demo:
        # OWC1-01: whatever the session says (OE gives the shared account "AllLabUnits"), the DEMO account is bound to ONE unit from the environment; unset -> no unit scope
        lab_units = [settings.demo_unit] if settings.demo_unit else []
        roles = [r for r in roles if normalize_role(r) not in (ROLE_GLOBAL_ADMIN, ROLE_ADMIN)]
    return AgentUserContext(
        user_id=user_id,
        login_name=login_name or user_id,
        roles=roles,
        lab_units=lab_units,
        locale=locale,
        reply_locale=reply_locale,
        first_name=str(payload.get("first_name") or ""),
        last_name=str(payload.get("last_name") or ""),
        nonce=nonce,
        client_ip=client_ip,
        is_demo=is_demo,
    )


async def get_current_user(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> AgentUserContext:
    forwarded_for = request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
    client_ip = forwarded_for or (request.client.host if request.client else "")
    rid = getattr(request.state, "request_id", "") or request.headers.get("X-Request-Id", "")
    try:
        ctx = verify_bridge_headers(
            context_b64=request.headers.get("X-OE-Agent-Context"),
            timestamp_str=request.headers.get("X-OE-Agent-Timestamp"),
            signature_header=request.headers.get("X-OE-Agent-Signature"),
            settings=settings,
            client_ip=client_ip,
        )
    except AgentError as exc:
        _audit_auth_denied(request, exc, client_ip, rid)
        raise
    if ctx.is_demo and not settings.acl_allow_demo:
        exc = AgentError(
            code="DEMO_DISABLED",
            status_code=403,
            message="The shared DEMO account is disabled on this deployment (ACL_ALLOW_DEMO=false).",
            localized_message="此環境已停用共用 DEMO 帳號。",
        )
        exc.audit_actor = {"user_id": ctx.user_id, "login_name": ctx.login_name}  # type: ignore[attr-defined]
        _audit_auth_denied(request, exc, client_ip, rid)
        raise exc
    request.state.user_id = ctx.user_id
    request.state.user_ctx = ctx
    return ctx


def _audit_auth_denied(request: Request, exc: AgentError, client_ip: str, rid: str) -> None:
    """Replay / signature / demo refusals are written to oe_audit (DENY).  Best effort: never masks the original error."""
    try:
        from app.audit.oe_audit import get_oe_audit

        w = get_oe_audit()
        if w is None or not w.enabled:
            return
        actor = getattr(exc, "audit_actor", None) or {}
        ctx = AgentUserContext(user_id=actor.get("user_id", ""), login_name=actor.get("login_name", ""), client_ip=client_ip)
        w.record(ctx, action="DE_AUTH", resource=request.url.path, result="DENY", reason_code=getattr(exc, "code", "AUTH_DENIED"),
                 detail={"method": request.method}, request_id=rid)
    except Exception:  # noqa: BLE001
        pass


def require_template_permission(user_ctx: AgentUserContext, template_code: str) -> None:
    if template_code not in TEMPLATE_REQUIRED_ROLES:
        raise AgentError(
            code="VALIDATION_ERROR",
            status_code=422,
            message=f"Unknown template_code: {template_code}",
            localized_message=f"不支援的模板代碼：{template_code}",
        )
    if not user_ctx.can_use_template(template_code):
        raise AgentError(
            code="RBAC_FORBIDDEN",
            status_code=403,
            message=f"User role does not have permission to execute template {template_code}.",
            localized_message=f"目前角色權限不足，無法執行模板 {template_code}。",
        )
