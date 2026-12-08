"""Model provider abstraction (Phase 0: interface + deterministic mock only; no real model).

Coexists with the legacy ``llm/base.py::LLMProvider``; nothing here changes ``llm/factory.py``
or any existing provider. Routing / circuit breaking / fallback chains are Phase 1.
"""
from __future__ import annotations

import hashlib
import json
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Any, Dict, List, Optional


class DataClass(IntEnum):
    """Data sensitivity class; larger = more sensitive."""
    L0 = 0  # public / rule text, no case information
    L1 = 1  # synthetic data or aggregate statistics (no case level)
    L2 = 2  # de-identified case data (requires a documented 164.514(b) basis)
    L3 = 3  # PHI or not proven de-identified (accession, MRN, free text, dates)


@dataclass(frozen=True)
class ProviderCapabilities:
    chat: bool = True
    tool_call: bool = False
    json_mode: bool = False
    embedding: bool = False
    streaming: bool = False
    max_context_tokens: Optional[int] = None  # unknown stays None; never guessed
    locality: str = "unknown"  # "local" | "cloud" | "mock"; anything else is treated as cloud by the gate
    max_data_class: DataClass = DataClass.L0


@dataclass
class ChatRequest:
    task: str
    messages: List[Dict[str, Any]]
    data_class: DataClass  # caller's declaration; the PHI gate recomputes and never trusts it
    locale: str = "zh-TW"
    tools: Optional[List[Dict[str, Any]]] = None
    response_schema: Optional[Dict[str, Any]] = None
    temperature: float = 0.1
    max_output_tokens: int = 1024
    prompt_id: str = ""
    prompt_hash: str = ""  # computed by the gate, not by the caller
    trace_id: str = ""

    @property
    def requires_tools(self) -> bool:
        return bool(self.tools)


@dataclass
class ToolCall:
    name: str
    arguments: Dict[str, Any]
    parse_ok: bool = True


@dataclass
class ChatResult:
    content: str
    tool_calls: List[ToolCall] = field(default_factory=list)
    provider_id: str = ""
    model: str = ""
    model_version: str = "unknown"
    prompt_tokens: Optional[int] = None
    completion_tokens: Optional[int] = None
    latency_ms: int = 0
    finish_reason: str = ""


@dataclass
class HealthStatus:
    ok: bool
    detail: str = ""


class ModelProvider(ABC):
    provider_id: str = ""

    @abstractmethod
    def capabilities(self) -> ProviderCapabilities: ...

    @abstractmethod
    async def chat(self, req: ChatRequest) -> ChatResult: ...

    @abstractmethod
    async def health(self) -> HealthStatus: ...

    async def tool_call(self, req: ChatRequest) -> List[ToolCall]:
        """Convenience: tool calls from a chat turn; refuses providers that cannot do tool calls."""
        if not self.capabilities().tool_call:
            raise NotImplementedError(f"provider {self.provider_id} does not support tool calls")
        return (await self.chat(req)).tool_calls

    async def embed(self, texts):  # pragma: no cover - interface default
        raise NotImplementedError("embedding not supported")


class MockModelProvider(ModelProvider):
    """Deterministic, zero-cost provider for tests. Fault injection is deferred to Phase 1."""

    provider_id = "mock"

    def __init__(self, model: str = "mock-model-v1") -> None:
        self.model = model
        self.call_count = 0
        self.last_request: Optional[ChatRequest] = None

    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(chat=True, tool_call=True, json_mode=True, embedding=False,
                                    locality="mock", max_data_class=DataClass.L3)

    async def chat(self, req: ChatRequest) -> ChatResult:
        self.call_count += 1
        self.last_request = req
        digest = hashlib.sha256(json.dumps(req.messages, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:12]
        calls: List[ToolCall] = []
        if req.tools:
            fn = (req.tools[0].get("function") or req.tools[0]).get("name", "")
            calls.append(ToolCall(name=fn, arguments={}))
        return ChatResult(content=f"mock-reply:{digest}", tool_calls=calls, provider_id=self.provider_id,
                          model=self.model, model_version="mock-1", latency_ms=0, finish_reason="stop")

    async def health(self) -> HealthStatus:
        return HealthStatus(ok=True, detail="mock")
