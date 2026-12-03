from __future__ import annotations

from typing import Any, Dict, List, Optional

import httpx

from app.core.config import Settings
from app.core.errors import AgentError
from app.core.privacy import PHIRedactor
from app.llm.base import LLMProvider, LLMResponse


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
                message="LLM_API_KEY is not configured for Anthropic provider.",
                localized_message="尚未設定 Anthropic API 金鑰。",
            )

        redacted_msgs, mapping = self.redactor.redact_messages(messages)
        claude_messages = [
            {
                "role": "assistant" if m.get("role") == "assistant" else "user",
                "content": str(m.get("content") or ""),
            }
            for m in redacted_msgs
        ]
        lang = "Traditional Chinese (zh-TW)" if (locale or "en").lower().startswith("zh") else "English"
        payload = {
            "model": self.model,
            "max_tokens": 1024,
            "system": (
                f"You are the OpenELIS Global Digital Employee. Respond in {lang}. "
                "Never bypass HITL confirmation or auto-submit forms."
            ),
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
            raise AgentError(
                code="LLM_UNAVAILABLE",
                status_code=503,
                message=f"Anthropic API request failed: {exc}",
                localized_message="無法連線至 Anthropic 語言模型服務。",
            )

        if resp.status_code >= 400:
            raise AgentError(
                code="LLM_UNAVAILABLE",
                status_code=503,
                message=f"Anthropic API returned HTTP {resp.status_code}.",
                localized_message=f"Anthropic 服務回應錯誤（HTTP {resp.status_code}）。",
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
