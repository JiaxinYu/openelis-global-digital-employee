from __future__ import annotations

from typing import Any, Dict, List, Optional

import httpx

import logging

from app.llm import prompt_policy
from app.llm.lang import language_name
from app.core.config import Settings
from app.core.errors import AgentError
from app.core.privacy import PHIRedactor
from app.llm.base import LLMProvider, LLMResponse

logger = logging.getLogger(__name__)


class AnthropicProvider(LLMProvider):
    """Anthropic Claude Messages API adapter with mandatory PHI redaction."""

    provider_name = "anthropic"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.model = settings.llm_model or "claude-3-5-sonnet-20241022"
        self.api_key = settings.llm_api_key
        self.base_url = (settings.llm_base_url or "https://api.anthropic.com/v1").rstrip("/")
        self.redactor = PHIRedactor()

    async def generate(
        self,
        *,
        messages: List[Dict[str, Any]],
        locale: str,
        page_context: Optional[Dict[str, Any]] = None,
        allowed_templates: Optional[List[str]] = None,
    ) -> LLMResponse:
        if not self.api_key:
            raise AgentError(
                code="LLM_UNAVAILABLE",
                status_code=503,
                message="The language model service is not configured.",
                localized_message="語言模型服務尚未完成設定，請洽系統管理員。",
            )

        redacted_msgs, mapping = self.redactor.redact_messages(messages)
        claude_messages = [
            {
                "role": "assistant" if m.get("role") == "assistant" else "user",
                "content": str(m.get("content") or ""),
            }
            for m in redacted_msgs
        ]
        lang = language_name(locale)
        payload = {
            "model": self.model,
            "max_tokens": 1024,
            "system": prompt_policy.harden(f"{prompt_policy.SHORT_IDENTITY} Respond in {lang}. {prompt_policy.SHORT_RULE}", self.settings),
            "messages": claude_messages,
        }
        headers = {
            "Content-Type": "application/json",
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
        }
        try:
            async with httpx.AsyncClient(timeout=self.settings.llm_timeout_seconds) as client:
                resp = await client.post(f"{self.base_url}/messages", json=payload, headers=headers)
        except Exception as exc:
            logger.warning("Anthropic API request failed (%s)", type(exc).__name__)       # vendor / cause: server log only (hide-model 1212)
            raise AgentError(
                code="LLM_UNAVAILABLE",
                status_code=503,
                message="The language model service is unavailable.",
                localized_message="無法連線至語言模型服務，請稍後再試。",
            )

        if resp.status_code >= 400:
            raise AgentError(
                code="LLM_UNAVAILABLE",
                status_code=503,
                message=f"The language model service returned an error (HTTP {resp.status_code}).",
                localized_message=f"語言模型服務回應錯誤（HTTP {resp.status_code}）。",
            )

        data = resp.json()
        blocks = data.get("content") or []
        text = "".join(str(b.get("text") or "") for b in blocks if b.get("type") == "text")
        return LLMResponse(
            content=text,
            provider=self.provider_name,
            model=self.model,
            redacted_phi_count=len(mapping),
        )
