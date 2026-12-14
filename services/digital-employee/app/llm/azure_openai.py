from __future__ import annotations

import json
import logging
from pathlib import Path
from zoneinfo import ZoneInfo
from typing import Any, Dict, List, Optional

import httpx

from app.core.config import Settings
from app.core.errors import AgentError
from app.core.privacy import requires_phi_redaction
from app.llm import prompt_policy
from app.llm.base import AGENT_TOOLS_SCHEMA, LLMResponse, LLMToolCall, tools_for  # noqa: F401 - AGENT_TOOLS_SCHEMA kept for importers
from app.llm.openai_compatible import OpenAICompatibleProvider

logger = logging.getLogger(__name__)


def load_api_key(settings: Settings) -> str:
    """LLM_API_KEY_FILE（掛進容器的檔案）優先，其次 LLM_API_KEY。key 只放在記憶體，不寫 log。"""
    key_file = (settings.llm_api_key_file or "").strip()
    if key_file:
        try:
            key = Path(key_file).read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise ValueError(f"LLM_API_KEY_FILE is not readable: {key_file} ({type(exc).__name__})") from None
        if key:
            return key
    return (settings.llm_api_key or "").strip()


def responses_tools(chat_tools: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Chat Completions 的 tools 格式 {"type","function":{name,description,parameters}}
    → Responses API 的扁平格式 {"type":"function","name","description","parameters"}。"""
    out: List[Dict[str, Any]] = []
    for t in chat_tools:
        fn = t.get("function") or {}
        out.append(
            {
                "type": "function",
                "name": fn.get("name"),
                "description": fn.get("description", ""),
                "parameters": fn.get("parameters") or {"type": "object", "properties": {}},
            }
        )
    return out


def _valid_timezone(tz: Any) -> bool:
    try:
        ZoneInfo(str(tz))
        return True
    except Exception:
        return False


def normalize_tool_call(call: LLMToolCall) -> LLMToolCall:
    """模型偶爾給出非 IANA 時區（例如 "local"）→ 拿掉，讓後端用 DEFAULT_TIMEZONE。"""
    if call.name == "propose_schedule" and "timezone" in call.arguments and not _valid_timezone(call.arguments["timezone"]):
        call.arguments.pop("timezone", None)
    return call


def _parse_args(raw: Any) -> Dict[str, Any]:
    try:
        return json.loads(raw) if isinstance(raw, str) else dict(raw or {})
    except Exception:
        return {}


class AzureOpenAIProvider(OpenAICompatibleProvider):
    """Azure OpenAI（AI Foundry「/openai/v1」OpenAI 相容端點）adapter。

    - LLM_BASE_URL：https://<resource>.services.ai.azure.com/openai/v1（或 <resource>.openai.azure.com/openai/v1）
    - LLM_MODEL：deployment 名稱（v1 端點的 model 欄位就是 deployment name）
    - 認證：API key（LLM_API_KEY_FILE 或 LLM_API_KEY）；AZURE_OPENAI_AUTH_HEADER=api-key（預設）或 bearer
    - AZURE_OPENAI_API=responses（預設）或 chat
      * gpt-6-luna 這類 reasoning 模型在 /chat/completions 帶 function tools 時，必須 reasoning_effort="none"，
        否則 HTTP 400；/responses 則可同時用 tools 與 reasoning。
    - LLM_HTTPS_PROXY：只給 LLM 呼叫用的 HTTPS proxy（例如試用站的 llm-egress）；LLM_CA_BUNDLE：自訂 CA bundle 路徑
      （TLS 一律驗證，不提供關閉選項）。
    """

    provider_name = "azure_openai"

    def __init__(self, settings: Settings) -> None:
        super().__init__(settings)
        if not settings.llm_base_url:
            raise ValueError("LLM_BASE_URL is required for LLM_PROVIDER=azure_openai")
        self.base_url = settings.llm_base_url.rstrip("/")
        self.model = settings.llm_model
        self.api_key = load_api_key(settings)
        if not self.api_key:
            raise ValueError("LLM_API_KEY_FILE or LLM_API_KEY is required for LLM_PROVIDER=azure_openai")
        self.auth_header = (settings.azure_openai_auth_header or "api-key").lower()
        self.api_style = (settings.azure_openai_api or "responses").lower()
        self.reasoning_effort = (settings.llm_reasoning_effort or "default").lower()

    # --- HTTP -------------------------------------------------------------------------------
    def _headers(self) -> Dict[str, str]:
        h = {"Content-Type": "application/json"}
        if self.auth_header == "bearer":
            h["Authorization"] = f"Bearer {self.api_key}"
        else:
            h["api-key"] = self.api_key
        return h

    async def _post(self, path: str, body: Dict[str, Any]) -> Dict[str, Any]:
        kwargs: Dict[str, Any] = {"timeout": self.settings.llm_timeout_seconds}
        if self.settings.llm_https_proxy:
            kwargs["proxy"] = self.settings.llm_https_proxy
        if self.settings.llm_ca_bundle:
            kwargs["verify"] = self.settings.llm_ca_bundle
        try:
            async with httpx.AsyncClient(**kwargs) as client:
                resp = await client.post(f"{self.base_url}{path}", json=body, headers=self._headers())
        except Exception as exc:
            logger.warning("Azure OpenAI connection failed (%s)", type(exc).__name__)     # vendor / cause: server log only (hide-model 1212)
            raise AgentError(
                code="LLM_UNAVAILABLE",
                status_code=503,
                message="The language model service is unavailable.",
                localized_message="無法連線至語言模型服務，請稍後再試。",
            )
        if resp.status_code >= 400:
            code = etype = ""
            try:
                err = resp.json().get("error") or {}
                code, etype = str(err.get("code") or ""), str(err.get("type") or "")
            except Exception:
                pass
            # 只記 code/type：錯誤訊息本文可能回顯 prompt 片段
            logger.warning("Azure OpenAI HTTP %s (code=%s type=%s)", resp.status_code, code, etype)
            raise AgentError(
                code="LLM_UNAVAILABLE",
                status_code=503,
                message=f"The language model service returned an error (HTTP {resp.status_code}).",
                localized_message=f"語言模型服務回應錯誤（HTTP {resp.status_code}）。",
            )
        return resp.json()

    # --- generate -----------------------------------------------------------------------------
    async def generate(
        self,
        *,
        messages: List[Dict[str, Any]],
        locale: str,
        page_context: Optional[Dict[str, Any]] = None,
        allowed_templates: Optional[List[str]] = None,
    ) -> LLMResponse:
        system_prompt = self._build_system_prompt(locale, page_context, allowed_templates)
        system_prompt += "\n" + prompt_policy.AZURE_RULE_6 + prompt_policy.AZURE_RULE_6_TZ.format(tz=self.settings.default_timezone)
        system_prompt += prompt_policy.lit_rule(self.settings)                  # lit-search 1214: rule 7 only when LIT_SEARCH_ENABLED
        system_prompt += prompt_policy.local_knowledge_rules(self.settings)     # local-knowledge 1214: rules 8 / 9 only with their flags
        system_prompt = prompt_policy.harden(system_prompt, self.settings)      # layer (b): confidentiality clause + canary
        outbound: List[Dict[str, Any]] = [{"role": "system", "content": system_prompt}, *messages]
        redacted_count = 0
        if requires_phi_redaction(self.settings):
            outbound, mapping = self.redactor.redact_messages(outbound)
            redacted_count = len(mapping)

        if self.api_style == "chat":
            content, tool_calls = await self._chat(outbound)
        else:
            content, tool_calls = await self._responses(outbound)
        return LLMResponse(
            content=content,
            tool_calls=[normalize_tool_call(c) for c in tool_calls],
            provider=self.provider_name,
            model=self.model,
            redacted_phi_count=redacted_count,
        )

    async def _responses(self, outbound: List[Dict[str, Any]]):
        instructions = "\n\n".join(str(m["content"]) for m in outbound if m.get("role") == "system")
        items = [
            {"role": m["role"], "content": str(m.get("content") or "")}
            for m in outbound
            if m.get("role") in ("user", "assistant") and str(m.get("content") or "").strip()
        ]
        body: Dict[str, Any] = {
            "model": self.model,
            "instructions": instructions,
            "input": items,
            "tools": responses_tools(tools_for(self.settings)),
            "tool_choice": "auto",
            "store": False,
        }
        if self.reasoning_effort and self.reasoning_effort != "default":
            body["reasoning"] = {"effort": self.reasoning_effort}
        data = await self._post("/responses", body)
        texts: List[str] = []
        calls: List[LLMToolCall] = []
        for item in data.get("output") or []:
            typ = item.get("type")
            if typ == "function_call" and item.get("name"):
                calls.append(LLMToolCall(name=str(item["name"]), arguments=_parse_args(item.get("arguments"))))
            elif typ == "message":
                for part in item.get("content") or []:
                    if part.get("type") in ("output_text", "text") and part.get("text"):
                        texts.append(str(part["text"]))
                    elif part.get("type") == "refusal" and part.get("refusal"):
                        texts.append(str(part["refusal"]))
        if not texts and not calls:
            if data.get("status") == "incomplete":
                reason = str((data.get("incomplete_details") or {}).get("reason") or "unknown")
                raise AgentError(
                    code="LLM_UNAVAILABLE",
                    status_code=503,
                    message=f"The language model response was incomplete ({reason}).",
                    localized_message="語言模型回應不完整，請換個問法或稍後再試。",
                )
            raise AgentError(
                code="LLM_UNAVAILABLE",
                status_code=503,
                message="The language model service returned an empty result.",
                localized_message="語言模型回傳空白結果。",
            )
        return "\n".join(texts), calls

    async def _chat(self, outbound: List[Dict[str, Any]]):
        body: Dict[str, Any] = {
            "model": self.model,
            "messages": outbound,
            "tools": tools_for(self.settings),
            "tool_choice": "auto",
            # reasoning 模型在 chat completions 帶 function tools 時只接受 "none"
            "reasoning_effort": "none",
        }
        data = await self._post("/chat/completions", body)
        choices = data.get("choices") or []
        if not choices:
            raise AgentError(
                code="LLM_UNAVAILABLE",
                status_code=503,
                message="The language model service returned an empty result.",
                localized_message="語言模型回傳空白結果。",
            )
        msg = choices[0].get("message") or {}
        calls = [
            LLMToolCall(name=str((tc.get("function") or {}).get("name")), arguments=_parse_args((tc.get("function") or {}).get("arguments")))
            for tc in msg.get("tool_calls") or []
            if (tc.get("function") or {}).get("name")
        ]
        return str(msg.get("content") or ""), calls
