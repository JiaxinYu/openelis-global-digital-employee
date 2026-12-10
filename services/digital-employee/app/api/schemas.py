from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

from app.core.ids import is_uuid


def _uuid_or_none(v):
    if v is None or is_uuid(v):
        return v
    raise ValueError("must be a UUID")


def strip_nul(obj: Any) -> Any:
    """T33-B1-08: recursively drop U+0000 from every string (PostgreSQL text / JSONB cannot store it -> DataError -> HTTP 500)."""
    if isinstance(obj, str):
        return obj.replace("\x00", "")
    if isinstance(obj, dict):
        return {strip_nul(k): strip_nul(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [strip_nul(v) for v in obj]
    return obj


def contains_nul(obj: Any) -> bool:
    if isinstance(obj, str):
        return "\x00" in obj
    if isinstance(obj, dict):
        return any(contains_nul(k) or contains_nul(v) for k, v in obj.items())
    if isinstance(obj, (list, tuple)):
        return any(contains_nul(v) for v in obj)
    return False


class NulFreeModel(BaseModel):
    """Request bodies other than chat: a NUL character is a client error (422), never a 500."""

    @model_validator(mode="before")
    @classmethod
    def _reject_nul(cls, data: Any) -> Any:
        if contains_nul(data):
            raise ValueError("NUL (U+0000) characters are not allowed")
        return data


class PageFieldMeta(BaseModel):
    fieldId: str
    label: str = ""
    type: str = "text"
    currentValue: str = ""
    disabled: bool = False
    readOnly: bool = False
    options: Optional[List[Any]] = None


class PageContext(BaseModel):
    route: str = "/"
    pageTitle: str = ""
    isLegacyPage: bool = False
    fields: List[Dict[str, Any]] = Field(default_factory=list)


class ChatRequest(BaseModel):
    @model_validator(mode="before")
    @classmethod
    def _strip_nul(cls, data: Any) -> Any:                  # chat: dropped BEFORE the guard so "attack + NUL" is still judged (and struck) on its content
        return strip_nul(data) if isinstance(data, dict) else data

    message: str = Field(..., min_length=1, max_length=8000)
    conversation_id: Optional[str] = None
    locale: Optional[str] = None
    page_context: Optional[PageContext] = None
    stream: bool = False

    _check_conv = field_validator("conversation_id")(lambda cls, v: _uuid_or_none(v))


class RejectActionRequest(NulFreeModel):
    reason: str = ""


class FormActionReportRequest(NulFreeModel):
    status: Literal["APPLIED", "UNDONE", "PARTIAL"]
    route: str = "/"
    fields: List[Dict[str, Any]] = Field(default_factory=list)


class ProposeScheduleRequest(NulFreeModel):
    operation: Literal["CREATE", "UPDATE", "DELETE", "TOGGLE"] = "CREATE"
    schedule_id: Optional[str] = None
    name: Optional[str] = None
    template_code: Optional[str] = None
    cron_expr: Optional[str] = None
    timezone: str = "UTC"
    params: Dict[str, Any] = Field(default_factory=dict)
    webhook_ids: List[str] = Field(default_factory=list)
    status: Optional[Literal["ACTIVE", "PAUSED"]] = None

    _check_sid = field_validator("schedule_id")(lambda cls, v: _uuid_or_none(v))

    @field_validator("webhook_ids")
    @classmethod
    def _check_wids(cls, v):
        for x in v:
            _uuid_or_none(x)
        return v


class ProposeWebhookRequest(NulFreeModel):
    operation: Literal["CREATE", "UPDATE", "DELETE"] = "CREATE"
    webhook_id: Optional[str] = None
    name: Optional[str] = None
    target_url: Optional[str] = None
    enabled: bool = True

    _check_wid = field_validator("webhook_id")(lambda cls, v: _uuid_or_none(v))
