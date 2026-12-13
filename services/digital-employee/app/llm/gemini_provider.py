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


class GeminiProvider(LLMProvider):
    """Google Gemini REST API adapter with mandatory PHI redaction."""

    provider_name = "gemini"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.model = settings.llm_model or "gemini-2.0-flash"
        self.api_key = settings.llm_api_key
        self.base_url = (
            settings.llm_base_url or "https://generativelanguage.googleapis.com/v1beta"
        ).rstrip("/")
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
        contents = []
        for m in redacted_msgs:
            role = "model" if m.get("role") == "assistant" else "user"
            contents.append({"role": role, "parts": [{"text": str(m.get("content") or "")}]})

        lang = language_name(locale)
        payload = {
            "system_instruction": {
                "parts": [
                    {
                        "text": prompt_policy.harden(f"{prompt_policy.SHORT_IDENTITY} Respond in {lang}. {prompt_policy.SHORT_RULE}", self.settings)
                    }
                ]
            },
            "contents": contents,
        }
        url = f"{self.base_url}/models/{self.model}:generateContent?key={self.api_key}"
        try:
            async with httpx.AsyncClient(timeout=self.settings.llm_timeout_seconds) as client:
                resp = await client.post(url, json=payload)
        except Exception as exc:
            logger.warning("Gemini API request failed (%s)", type(exc).__name__)       # vendor / cause: server log only (hide-model 1212)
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
        candidates = data.get("candidates") or []
        parts = (candidates[0].get("content", {}).get("parts") or []) if candidates else []
        text = "".join(str(p.get("text") or "") for p in parts)
        return LLMResponse(
            content=text,
            provider=self.provider_name,
            model=self.model,
            redacted_phi_count=len(mapping),
        )
