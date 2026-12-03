from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field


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
    message: str = Field(..., min_length=1, max_length=8000)
    conversation_id: Optional[str] = None
    locale: Optional[str] = None
    page_context: Optional[PageContext] = None
    stream: bool = False


class RejectActionRequest(BaseModel):
    reason: str = ""


class FormActionReportRequest(BaseModel):
    status: Literal["APPLIED", "UNDONE", "PARTIAL"]
    route: str = "/"
    fields: List[Dict[str, Any]] = Field(default_factory=list)


class ProposeScheduleRequest(BaseModel):
    operation: Literal["CREATE", "UPDATE", "DELETE", "TOGGLE"] = "CREATE"
    schedule_id: Optional[str] = None
    name: Optional[str] = None
    template_code: Optional[str] = None
    cron_expr: Optional[str] = None
    timezone: str = "UTC"
    params: Dict[str, Any] = Field(default_factory=dict)
    webhook_ids: List[str] = Field(default_factory=list)
    status: Optional[Literal["ACTIVE", "PAUSED"]] = None


class ProposeWebhookRequest(BaseModel):
    operation: Literal["CREATE", "UPDATE", "DELETE"] = "CREATE"
    webhook_id: Optional[str] = None
    name: Optional[str] = None
    target_url: Optional[str] = None
    enabled: bool = True
