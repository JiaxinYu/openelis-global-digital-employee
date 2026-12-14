from __future__ import annotations

from app.core.config import Settings
from app.llm.anthropic_provider import AnthropicProvider
from app.llm.azure_openai import AzureOpenAIProvider
from app.llm.base import LLMProvider
from app.llm.gemini_provider import GeminiProvider
from app.llm.mock_provider import MockLLMProvider
from app.llm.openai_compatible import OpenAICompatibleProvider


def create_llm_provider(settings: Settings) -> LLMProvider:
    if settings.llm_provider == "mock":
        return MockLLMProvider(model=settings.llm_model or "mock-v1")
    if settings.llm_provider == "openai_compatible":
        return OpenAICompatibleProvider(settings)
    if settings.llm_provider == "azure_openai":
        return AzureOpenAIProvider(settings)
    if settings.llm_provider == "gemini":
        return GeminiProvider(settings)
    if settings.llm_provider == "anthropic":
        return AnthropicProvider(settings)
    if settings.llm_provider == "local_openai":
        from app.llm.local_openai import LocalOpenAIProvider
        return LocalOpenAIProvider(settings)
    raise ValueError(f"Unsupported LLM_PROVIDER: {settings.llm_provider}")
