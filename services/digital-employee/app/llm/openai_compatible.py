from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional

import httpx

from app.llm import prompt_policy
from app.llm.lang import language_name
from app.core.config import Settings
from app.core.errors import AgentError
from app.core.privacy import PHIRedactor, requires_phi_redaction
from app.llm.base import AGENT_TOOLS_SCHEMA, LLMProvider, LLMResponse, LLMToolCall, tools_for  # noqa: F401 - AGENT_TOOLS_SCHEMA kept for importers

logger = logging.getLogger(__name__)


class OpenAICompatibleProvider(LLMProvider):
    """OpenAI-compatible /v1/chat/completions adapter (supports OpenAI, Ollama, vLLM)."""

    provider_name = "openai_compatible"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.base_url = (settings.llm_base_url or "https://api.openai.com/v1").rstrip("/")
        self.model = settings.llm_model or "gpt-4o-mini"
        self.api_key = settings.llm_api_key
        self.redactor = PHIRedactor()

    async def generate(
        self,
        *,
        messages: List[Dict[str, Any]],
        locale: str,
        page_context: Optional[Dict[str, Any]] = None,
        allowed_templates: Optional[List[str]] = None,
    ) -> LLMResponse:
        system_prompt = prompt_policy.harden(self._build_system_prompt(locale, page_context, allowed_templates) + prompt_policy.lit_rule(self.settings)
                                             + prompt_policy.local_knowledge_rules(self.settings), self.settings)        # local-knowledge 1214
        outbound_messages: List[Dict[str, Any]] = [
            {"role": "system", "content": system_prompt},
            *messages,
        ]

        redacted_count = 0
        if requires_phi_redaction(self.settings):
            outbound_messages, mapping = self.redactor.redact_messages(outbound_messages)
            redacted_count = len(mapping)

        headers: Dict[str, str] = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        body: Dict[str, Any] = {
            "model": self.model,
            "messages": outbound_messages,
            "tools": tools_for(self.settings),           # lit-search 1214: + the literature tool only when LIT_SEARCH_ENABLED
            "tool_choice": "auto",
            "temperature": 0.1,
        }

        url = f"{self.base_url}/chat/completions"
        try:
            async with httpx.AsyncClient(timeout=self.settings.llm_timeout_seconds) as client:
                resp = await client.post(url, json=body, headers=headers)
        except Exception as exc:
            # hide-model 1212: the client never learns the vendor / endpoint (the exception text may carry the host name); details go to the server log only
            logger.warning("LLM endpoint connection failed (%s)", type(exc).__name__)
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
        choices = data.get("choices") or []
        if not choices:
            raise AgentError(
                code="LLM_UNAVAILABLE",
                status_code=503,
                message="The language model service returned an empty result.",
                localized_message="語言模型回傳空白結果。",
            )

        message = choices[0].get("message") or {}
        content = str(message.get("content") or "")
        tool_calls: List[LLMToolCall] = []
        for tc in message.get("tool_calls") or []:
            fn = tc.get("function") or {}
            name = str(fn.get("name") or "")
            raw_args = fn.get("arguments") or "{}"
            try:
                args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
            except Exception:
                args = {}
            if name:
                tool_calls.append(LLMToolCall(name=name, arguments=args))

        return LLMResponse(
            content=content,
            tool_calls=tool_calls,
            provider=self.provider_name,
            model=self.model,
            redacted_phi_count=redacted_count,
        )

    @staticmethod
    def _build_system_prompt(
        locale: str,
        page_context: Optional[Dict[str, Any]],
        allowed_templates: Optional[List[str]],
    ) -> str:
        lang = language_name(locale)
        # the static sentences live in prompt_policy so the output-side disclosure guard fingerprints exactly what is sent
        return (
            f"{prompt_policy.BASE_IDENTITY}\n"
            f"Respond in {lang}.\n"
            f"{prompt_policy.BASE_RULES_HEADER}\n"
            f"{prompt_policy.BASE_RULE_1}\n"
            f"{prompt_policy.BASE_RULE_2}\n"
            f"{prompt_policy.BASE_RULE_3}\n"
            f"{prompt_policy.BASE_RULE_4_PREFIX}{allowed_templates or []}.\n"
            f"{prompt_policy.BASE_RULE_5_PREFIX}{json.dumps(page_context or {}, ensure_ascii=False)[:1500]}"
        )
