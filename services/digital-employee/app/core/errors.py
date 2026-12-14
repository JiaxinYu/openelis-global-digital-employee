from __future__ import annotations

import uuid
from typing import Any, Dict, Optional

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

# Standard Section 5.2 error codes with default English and Traditional Chinese messages
ERROR_CATALOG: Dict[str, Dict[str, str]] = {
    "UNAUTHORIZED": {
        "en": "Authentication is required to access this resource.",
        "zh-TW": "需要登入驗證才能存取此資源。",
    },
    "INVALID_BRIDGE_SIGNATURE": {
        "en": "Invalid or expired bridge authentication signature.",
        "zh-TW": "代理認證簽章無效或已過期。",
    },
    "RBAC_FORBIDDEN": {
        "en": "Your role does not have permission to perform this action.",
        "zh-TW": "目前角色權限不足，無法執行此操作。",
    },
    "HITL_REQUIRED": {
        "en": "Human confirmation is required before executing this action.",
        "zh-TW": "執行此操作前必須先經人工確認。",
    },
    "ACTION_EXPIRED": {
        "en": "The pending confirmation action has expired.",
        "zh-TW": "待確認動作已逾時失效，請重新發起。",
    },
    "ACTION_OWNER_MISMATCH": {
        "en": "Only the user who initiated this action may confirm or reject it.",
        "zh-TW": "僅限發起此動作的使用者本人進行確認或拒絕。",
    },
    "ACTION_ALREADY_DECIDED": {
        "en": "This pending action has already been confirmed, rejected, or executed.",
        "zh-TW": "此待確認動作已處理完成，無法重複執行。",
    },
    "SQL_GUARD_BLOCKED": {
        "en": "The SQL query was blocked by security policy.",
        "zh-TW": "該 SQL 查詢因違反安全規則已被攔截。",
    },
    "WEBHOOK_SSRF_BLOCKED": {
        "en": "The webhook target URL was blocked by SSRF security policy.",
        "zh-TW": "Webhook 目標網址因違反 SSRF 安全防護規則已被阻擋。",
    },
    "LLM_UNAVAILABLE": {
        "en": "The language model provider is currently unavailable.",
        "zh-TW": "語言模型服務目前暫時無法使用。",
    },
    "LLM_BUSY": {
        "en": "The assistant is busy with another request. Please wait a few seconds and try again.",
        "zh-TW": "目前有其他人正在使用助理，請稍候幾秒再試一次。",
    },
    "VALIDATION_ERROR": {
        "en": "The request parameters are invalid.",
        "zh-TW": "請求參數格式不正確。",
    },
    "CHAT_RATE_LIMITED": {
        "en": "You are sending messages too quickly. Please wait a moment and try again.",
        "zh-TW": "訊息傳送太頻繁，請稍候再試。",
    },
    "NOT_FOUND": {
        "en": "The requested resource was not found.",
        "zh-TW": "找不到指定的資源。",
    },
    "INTERNAL_ERROR": {
        "en": "An internal error occurred while processing the request.",
        "zh-TW": "處理請求時發生系統內部錯誤。",
    },
}


def generate_request_id() -> str:
    return f"req_{uuid.uuid4().hex[:16]}"


class AgentError(Exception):
    def __init__(
        self,
        code: str,
        status_code: int = 400,
        message: Optional[str] = None,
        localized_message: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
    ) -> None:
        default_entry = ERROR_CATALOG.get(code, ERROR_CATALOG["INTERNAL_ERROR"])
        self.code = code
        self.status_code = status_code
        self.message = message or default_entry["en"]
        self.localized_message = localized_message or default_entry["zh-TW"]
        self.details = details
        self.headers = headers
        super().__init__(self.message)


def build_error_payload(
    code: str,
    message: str,
    localized_message: str,
    request_id: str,
    details: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    body: Dict[str, Any] = {
        "error": {
            "code": code,
            "message": message,
            "localized_message": localized_message,
            "request_id": request_id,
        }
    }
    if details:
        body["error"]["details"] = details
    return body


def register_exception_handlers(app: FastAPI) -> None:
    @app.middleware("http")
    async def no_store_headers(request: Request, call_next):
        """OWC1-14 (ASVS 8.2.1): conversations, audit logs, chat answers, the session and every error are never cached by a browser / proxy.  Lives here (not in main.py) because
        main.py is a byte-exact output of the login-audit patcher (tests/login-audit/test_patch_app.py)."""
        response = await call_next(request)
        if request.url.path != "/health":
            response.headers["Cache-Control"] = "no-store"
            response.headers["Pragma"] = "no-cache"
        return response

    @app.exception_handler(AgentError)
    async def handle_agent_error(request: Request, exc: AgentError) -> JSONResponse:
        request_id = getattr(request.state, "request_id", None) or generate_request_id()
        return JSONResponse(
            status_code=exc.status_code,
            content=build_error_payload(
                code=exc.code,
                message=exc.message,
                localized_message=exc.localized_message,
                request_id=request_id,
                details=exc.details,
            ),
            headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        request_id = getattr(request.state, "request_id", None) or generate_request_id()
        errors = [
            {
                "loc": list(err.get("loc", [])),
                "msg": str(err.get("msg", "")),
                "type": str(err.get("type", "")),
            }
            for err in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            content=build_error_payload(
                code="VALIDATION_ERROR",
                message="Request validation failed.",
                localized_message=ERROR_CATALOG["VALIDATION_ERROR"]["zh-TW"],
                request_id=request_id,
                details={"errors": errors},
            ),
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_error(
        request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        request_id = getattr(request.state, "request_id", None) or generate_request_id()
        # T33-BR5-4-09: a client-side HTTP error (400 / 405 / 413 / 415 / 422 ...) is never reported as INTERNAL_ERROR
        code = ("NOT_FOUND" if exc.status_code == 404 else "UNAUTHORIZED" if exc.status_code == 401 else "RBAC_FORBIDDEN" if exc.status_code == 403
                else "VALIDATION_ERROR" if 400 <= exc.status_code < 500 else "INTERNAL_ERROR")
        default_entry = ERROR_CATALOG.get(code, ERROR_CATALOG["INTERNAL_ERROR"])
        return JSONResponse(
            status_code=exc.status_code,
            content=build_error_payload(
                code=code,
                message=str(exc.detail) if exc.detail else default_entry["en"],
                localized_message=default_entry["zh-TW"],
                request_id=request_id,
            ),
        )

    @app.exception_handler(RecursionError)
    async def handle_too_deep(request: Request, exc: RecursionError) -> JSONResponse:      # T33-BR5-3-07: a pathologically nested JSON body is a client error, not a server fault
        request_id = getattr(request.state, "request_id", None) or generate_request_id()
        return JSONResponse(
            status_code=422,
            content=build_error_payload(
                code="VALIDATION_ERROR",
                message="Request body is nested too deeply.",
                localized_message="請求內容的巢狀層級過深。",
                request_id=request_id,
            ),
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        request_id = getattr(request.state, "request_id", None) or generate_request_id()
        return JSONResponse(
            status_code=500,
            content=build_error_payload(
                code="INTERNAL_ERROR",
                message="An unexpected error occurred.",
                localized_message=ERROR_CATALOG["INTERNAL_ERROR"]["zh-TW"],
                request_id=request_id,
            ),
        )
