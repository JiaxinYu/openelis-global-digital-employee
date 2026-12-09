"""HTTP transport of the guardrails gray-zone judge (kept OUT of app/guardrails/, which must contain no network client code).

POSTs one small request to the Azure OpenAI `/responses` endpoint with the trial site's existing LLM settings (LLM_BASE_URL, key via load_api_key, LLM_HTTPS_PROXY, LLM_CA_BUNDLE; TLS always verified).
Raises JudgeError("http_error") on HTTP >= 400.  Never logs the body, the response or the key.
"""
from __future__ import annotations

from typing import Any, Awaitable, Callable, Dict

import httpx

from app.guardrails.judge import JudgeError
from app.llm.azure_openai import load_api_key


def make_azure_transport(settings: Any, timeout: float) -> Callable[[Dict[str, Any]], Awaitable[Dict[str, Any]]]:
    if getattr(settings, "llm_provider", "") != "azure_openai" or not getattr(settings, "llm_base_url", ""):
        raise JudgeError("disabled")
    key = load_api_key(settings)
    if not key:
        raise JudgeError("disabled")
    base = settings.llm_base_url.rstrip("/")
    bearer = (getattr(settings, "azure_openai_auth_header", "api-key") or "api-key").lower() == "bearer"

    async def post(body: Dict[str, Any]) -> Dict[str, Any]:
        kwargs: Dict[str, Any] = {"timeout": timeout}
        if getattr(settings, "llm_https_proxy", ""):
            kwargs["proxy"] = settings.llm_https_proxy
        if getattr(settings, "llm_ca_bundle", ""):
            kwargs["verify"] = settings.llm_ca_bundle
        headers = {"Content-Type": "application/json", ("Authorization" if bearer else "api-key"): ("Bearer " + key) if bearer else key}
        async with httpx.AsyncClient(**kwargs) as client:
            resp = await client.post(base + "/responses", json=body, headers=headers)
        if resp.status_code >= 400:
            ecode = ""
            try:
                ecode = str(((resp.json() or {}).get("error") or {}).get("code") or "")[:40]
            except Exception:                                      # noqa: BLE001
                pass
            raise JudgeError("http_error", f"{resp.status_code}:{ecode}")
        return resp.json()
    return post
