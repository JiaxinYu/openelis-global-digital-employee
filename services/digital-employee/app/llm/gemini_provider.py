from __future__ import annotations

from typing import Any, Dict, List, Optional

import httpx

from app.core.config import Settings
from app.core.errors import AgentError
from app.core.privacy import PHIRedactor
from app.llm.base import LLMProvider, LLMResponse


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
                message="LLM_API_KEY is not configured for Gemini provider.",
                localized_message="尚未設定 Gemini API 金鑰。",
            )

        redacted_msgs, mapping = self.redactor.redact_messages(messages)
        contents = []
        for m in redacted_msgs:
            role = "model" if m.get("role") == "assistant" else "user"
            contents.append({"role": role, "parts": [{"text": str(m.get("content") or "")}]})

        lang = "Traditional Chinese (zh-TW)" if (locale or "en").lower().startswith("zh") else "English"
        payload = {
            "system_instruction": {
                "parts": [
                    {
                        "text": (
                            f"You are the OpenELIS Global Digital Employee. Respond in {lang}. "
                            "Never bypass HITL confirmation or auto-submit forms."
                        )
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
            raise AgentError(
                code="LLM_UNAVAILABLE",
                status_code=503,
                message=f"Gemini API request failed: {exc}",
                localized_message="無法連線至 Gemini 語言模型服務。",
            )

        if resp.status_code >= 400:
            raise AgentError(
                code="LLM_UNAVAILABLE",
                status_code=503,
                message=f"Gemini API returned HTTP {resp.status_code}.",
                localized_message=f"Gemini 服務回應錯誤（HTTP {resp.status_code}）。",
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
