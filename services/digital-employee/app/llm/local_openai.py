"""LLM_PROVIDER=local_openai: our own OpenAI-compatible model server (medgemma-switch 1214).

Target: oMLX serving MedGemma on a Mac mini (``/v1/models`` + ``/v1/chat/completions``; one request at a time; replies sometimes wrapped in ```json fences;
native tool calling UNVERIFIED).  The provider therefore works with or without native tool calling:

  LOCAL_LLM_TOOLS=native  send ``tools`` + ``tool_choice=auto`` and read ``message.tool_calls``
  LOCAL_LLM_TOOLS=prompt  no ``tools``; the system prompt carries the TOOL PROTOCOL block (prompt_policy) and the model answers with one JSON object
  LOCAL_LLM_TOOLS=auto    native first; an HTTP 400/422 (or a template error) about tools switches this process to prompt mode and the call is retried once

In every mode a tool call is also read out of the reply text when no native ``tool_calls`` came back (bare JSON or JSON in a ```json fence, with trailing prose or
``<think>`` blocks around it).  Only tool names of AGENT_TOOLS_SCHEMA (+ the literature tool, refused by the orchestrator when LIT_SEARCH_ENABLED is off)
with an object as arguments are accepted; anything else stays plain text.

Same system prompt as the Azure provider (prompt_policy.harden + rule 6), same PHI redaction (LOCAL_LLM_PHI_REDACTION), same error style (AgentError LLM_UNAVAILABLE,
no host / model / vendor in the message, the server log carries only the exception class or the HTTP status).  The API key is read once and never logged.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import weakref
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx

from app.core.config import Settings
from app.core.errors import ERROR_CATALOG, AgentError
from app.core.privacy import PHIRedactor, requires_phi_redaction
from app.llm import prompt_policy
from app.llm.azure_openai import normalize_tool_call
from app.llm.base import AGENT_TOOLS_SCHEMA, ALL_TOOL_SCHEMAS, LLMProvider, LLMResponse, LLMToolCall, tools_for
from app.llm.openai_compatible import OpenAICompatibleProvider

logger = logging.getLogger(__name__)

TOOL_NAMES = frozenset(str((t.get("function") or {}).get("name") or "") for t in AGENT_TOOLS_SCHEMA) - {""}
# lit-search 1214: a call to the literature tool is parsed whatever LIT_SEARCH_ENABLED says (the JSON never reaches the user as text);
# the orchestrator refuses it when the flag is off.  The tool is only ADVERTISED (native tools / prompt protocol) when the flag is on.
KNOWN_TOOL_NAMES = frozenset(str((t.get("function") or {}).get("name") or "") for t in ALL_TOOL_SCHEMAS) - {""}
READY_TIMEOUT_SECONDS = 3.0


def load_local_api_key(settings: Any) -> str:
    """LOCAL_LLM_API_KEY_FILE (preferred) or LOCAL_LLM_API_KEY.  The key only lives in memory; it is never logged and never part of an error text."""
    key_file = str(getattr(settings, "local_llm_api_key_file", "") or "").strip()
    if key_file:
        try:
            key = Path(key_file).read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise ValueError(f"LOCAL_LLM_API_KEY_FILE is not readable ({type(exc).__name__})") from None
        if key:
            return key
    return str(getattr(settings, "local_llm_api_key", "") or "").strip()


# ====================================================================================================================== errors
def _unavailable(message: str = "The language model service is unavailable.", localized: str = "無法連線至語言模型服務，請稍後再試。") -> AgentError:
    return AgentError(code="LLM_UNAVAILABLE", status_code=503, message=message, localized_message=localized)


def _http_error(status: int) -> AgentError:
    return _unavailable(f"The language model service returned an error (HTTP {status}).", f"語言模型服務回應錯誤（HTTP {status}）。")


def _empty() -> AgentError:
    return _unavailable("The language model service returned an empty result.", "語言模型回傳空白結果。")


def busy_error() -> AgentError:
    return AgentError(code="LLM_BUSY", status_code=503, message=ERROR_CATALOG["LLM_BUSY"]["en"], localized_message=ERROR_CATALOG["LLM_BUSY"]["zh-TW"],
                      headers={"Retry-After": "5"})


class _ToolsRejected(Exception):
    """The server refused the request because of ``tools`` / ``tool_choice`` (auto mode switches to the prompt protocol)."""

    def __init__(self, status: int) -> None:
        super().__init__(status)
        self.status = status


# ====================================================================================================================== concurrency gate
class _Gate:
    def __init__(self, limit: int) -> None:
        self.sem = asyncio.Semaphore(max(1, int(limit)))
        self.waiting = 0


# one gate per (event loop, limit): process-wide in production (one loop per uvicorn worker); separate loops (tests) never share an asyncio primitive
_GATES: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, Dict[int, _Gate]]" = weakref.WeakKeyDictionary()


def _gate(limit: int) -> _Gate:
    loop = asyncio.get_running_loop()
    per_loop = _GATES.setdefault(loop, {})
    g = per_loop.get(limit)
    if g is None:
        g = per_loop[limit] = _Gate(limit)
    return g


async def _acquire(gate: _Gate, max_queue: int, wait_seconds: float) -> None:
    """Take a slot at once, or wait (at most ``max_queue`` waiters, at most ``wait_seconds``); otherwise LLM_BUSY."""
    if not gate.sem.locked():
        await gate.sem.acquire()
        return
    if gate.waiting >= max(0, int(max_queue)):
        raise busy_error()
    gate.waiting += 1
    try:
        await asyncio.wait_for(gate.sem.acquire(), timeout=max(0.0, float(wait_seconds)))
    except asyncio.TimeoutError:
        raise busy_error() from None
    finally:
        gate.waiting -= 1


# ====================================================================================================================== message normalisation
def normalize_messages(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Gemma-style chat templates want strict alternation: drop empty / unknown-role messages, merge consecutive same-role messages,
    and start the conversation (after the system message) with a user turn (leading assistant turns are dropped)."""
    out: List[Dict[str, Any]] = []
    for m in messages or []:
        role = str(m.get("role") or "")
        content = m.get("content")
        text = content if isinstance(content, str) else ("" if content is None else str(content))
        if role not in ("system", "user", "assistant") or not text.strip():
            continue
        if role == "system":
            if out and out[0]["role"] == "system":
                out[0]["content"] += "\n\n" + text
            else:
                out.insert(0, {"role": "system", "content": text})
            continue
        if out and out[-1]["role"] == role:
            out[-1]["content"] += "\n\n" + text
        else:
            out.append({"role": role, "content": text})
    start = 1 if out and out[0]["role"] == "system" else 0
    while len(out) > start and out[start]["role"] != "user":
        out.pop(start)
    return out


# ====================================================================================================================== reply cleanup + text tool calls
_THINK_BLOCK = re.compile(r"<(think|thinking|reasoning)>.*?</\1>", re.S | re.I)
_THINK_TAIL = re.compile(r"^.*</(?:think|thinking|reasoning)>", re.S | re.I)         # closing tag without an opening one: everything before it is reasoning
_THINK_TAG = re.compile(r"</?(?:think|thinking|reasoning)>", re.I)
_TURN_TOKENS = re.compile(r"<(?:end_of_turn|start_of_turn)>(?:model|user)?|<\|im_end\|>|<\|eot_id\|>|<eos>", re.I)
_FENCE = re.compile(r"```[ \t]*([A-Za-z0-9_+\-]*)[ \t]*\r?\n?(.*?)```", re.S)
_WHOLE_FENCE = re.compile(r"^```[ \t]*([A-Za-z0-9_+\-]*)[ \t]*\r?\n(.*?)\r?\n?[ \t]*```$", re.S)
_UNWRAP_LANGS = frozenset({"", "json", "text", "txt", "plain", "plaintext", "markdown", "md", "none"})
_JSON_FENCE_LANGS = frozenset({"", "json", "tool_call", "tool_code", "tool", "javascript", "js"})
_ANSWER_KEYS = ("answer", "response", "content", "text", "reply", "message")


def strip_think(text: str) -> str:
    t = _THINK_BLOCK.sub("", text or "")
    t = _THINK_TAIL.sub("", t)
    t = _THINK_TAG.sub("", t)
    t = _TURN_TOKENS.sub("", t)
    return t.strip()


def _args_object(raw: Any) -> Optional[Dict[str, Any]]:
    if raw is None:
        return {}
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        if not raw.strip():
            return {}
        try:
            val = json.loads(raw)
        except (ValueError, TypeError):
            return None
        return val if isinstance(val, dict) else None
    return None


def _one_call(item: Any) -> Optional[LLMToolCall]:
    """{"name","arguments"} | {"name","parameters"} | {"function":{"name","arguments"}} -> LLMToolCall, only for a known tool with object arguments."""
    if not isinstance(item, dict):
        return None
    if isinstance(item.get("function"), dict):
        item = item["function"]
    name = item.get("name")
    if not isinstance(name, str) or name not in KNOWN_TOOL_NAMES:
        return None
    raw = item["arguments"] if "arguments" in item else item.get("parameters")
    args = _args_object(raw)
    if args is None:
        return None
    return normalize_tool_call(LLMToolCall(name=name, arguments=dict(args)))


def calls_from_payload(obj: Any) -> Optional[List[LLMToolCall]]:
    """The tool calls of one parsed JSON value, or None when it is not a (valid) tool-call envelope."""
    if not isinstance(obj, dict):
        return None
    items: List[Any]
    if "tool_calls" in obj and isinstance(obj["tool_calls"], list):
        items = list(obj["tool_calls"])
    elif "tool_call" in obj and isinstance(obj["tool_call"], dict):
        items = [obj["tool_call"]]
    elif "name" in obj and ("arguments" in obj or "parameters" in obj):
        items = [obj]
    else:
        return None
    calls = [c for c in (_one_call(i) for i in items) if c is not None]
    return calls or None


def _json_spans(text: str, limit: int = 60):
    """(start, end, value) of every JSON object that starts at a "{" of ``text`` (trailing prose allowed)."""
    dec = json.JSONDecoder()
    i, n = 0, 0
    while n < limit:
        i = text.find("{", i)
        if i < 0:
            return
        n += 1
        try:
            val, end = dec.raw_decode(text, i)
        except ValueError:
            i += 1
            continue
        yield i, end, val
        i = end


def extract_tool_calls(text: str) -> Tuple[List[LLMToolCall], str]:
    """Tool calls written into the reply text -> (calls, remaining text without the JSON / its fence).  No valid call -> ([], text unchanged)."""
    if not text or "{" not in text:
        return [], text
    for m in _FENCE.finditer(text):
        if m.group(1).lower() not in _JSON_FENCE_LANGS:
            continue
        body = m.group(2).strip()
        for start, end, val in _json_spans(body, limit=10):
            calls = calls_from_payload(val)
            if calls:
                rest = (text[:m.start()] + text[m.end():]).strip()
                return calls, rest
    for start, end, val in _json_spans(text):
        calls = calls_from_payload(val)
        if calls:
            return calls, (text[:start] + text[end:]).strip()
    return [], text


def clean_reply(text: str) -> str:
    """A plain reply: one fenced block with a json / text / markdown tag (or none) around the whole reply is unwrapped; real code fences (sql, python ...) stay.
    A whole-reply JSON object of the form {"answer": "..."} (JSON-mode habit) becomes its text."""
    t = (text or "").strip()
    m = _WHOLE_FENCE.match(t)
    if m and "```" not in m.group(2) and m.group(1).lower() in _UNWRAP_LANGS:
        t = m.group(2).strip()
    if t.startswith("{") and t.endswith("}"):
        try:
            val = json.loads(t)
        except ValueError:
            val = None
        if isinstance(val, dict) and len(val) == 1:
            k, v = next(iter(val.items()))
            if k.lower() in _ANSWER_KEYS and isinstance(v, str) and v.strip():
                t = v.strip()
    return t


# ====================================================================================================================== provider
class LocalOpenAIProvider(LLMProvider):
    """LLM_PROVIDER=local_openai (see module docstring).  Configuration only from LOCAL_LLM_*; the Azure LLM_* variables are used by the optional fallback only."""

    provider_name = "local_openai"
    _prompt_mode_endpoints: set = set()          # auto mode: endpoints that refused native tools (process-wide)
    _fallback_warned = False

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        base = str(getattr(settings, "local_llm_base_url", "") or "").strip()
        if not base:
            raise ValueError("LOCAL_LLM_BASE_URL is required for LLM_PROVIDER=local_openai")
        if not re.match(r"^https?://", base, re.I):
            raise ValueError("LOCAL_LLM_BASE_URL must start with http:// or https://")
        self.base_url = base.rstrip("/")
        self.model = str(getattr(settings, "local_llm_model", "") or "").strip() or "medgemma-2-26B-A4B-it-4bit"
        self._api_key = load_local_api_key(settings)
        self.tools_mode = str(getattr(settings, "local_llm_tools", "auto") or "auto").lower()
        if self.tools_mode not in ("auto", "native", "prompt"):
            raise ValueError("LOCAL_LLM_TOOLS must be auto, native or prompt")
        self.read_timeout = float(getattr(settings, "local_llm_timeout_seconds", 75.0) or 75.0)
        self.connect_timeout = float(getattr(settings, "local_llm_connect_timeout_seconds", 5.0) or 5.0)
        self.max_tokens = int(getattr(settings, "local_llm_max_tokens", 768) or 768)
        self.temperature = float(getattr(settings, "local_llm_temperature", 0.1))
        self.max_concurrency = max(1, int(getattr(settings, "local_llm_max_concurrency", 1) or 1))
        self.queue_wait = float(getattr(settings, "local_llm_queue_wait_seconds", 20.0))
        self.max_queue = int(getattr(settings, "local_llm_max_queue", 3))
        self.fallback_enabled = bool(getattr(settings, "local_llm_fallback_to_azure", False))
        self.ready_cache_seconds = float(getattr(settings, "local_llm_ready_cache_seconds", 15.0))
        self.redactor = PHIRedactor()
        self._fallback: Optional[LLMProvider] = None
        self._fallback_failed = False
        self._ready_cache: Optional[Tuple[float, bool]] = None
        # httpx logs every request URL at INFO ("HTTP Request: POST http://<host>/v1/..."): with the readiness probe that is the model host in the log every
        # few seconds.  The provider's own warnings carry what an operator needs (exception class / HTTP status).
        hx = logging.getLogger("httpx")
        if hx.level < logging.WARNING:
            hx.setLevel(logging.WARNING)

    def __repr__(self) -> str:                    # never the key
        return f"LocalOpenAIProvider(tools_mode={self.tools_mode!r})"

    # --- HTTP -------------------------------------------------------------------------------
    def _headers(self) -> Dict[str, str]:
        h = {"Content-Type": "application/json"}
        if self._api_key:
            h["Authorization"] = f"Bearer {self._api_key}"
        return h

    def _timeout(self) -> httpx.Timeout:
        return httpx.Timeout(connect=self.connect_timeout, read=self.read_timeout, write=10.0, pool=5.0)

    async def _post_chat(self, body: Dict[str, Any], *, native_tools: bool) -> Dict[str, Any]:
        try:
            async with httpx.AsyncClient(timeout=self._timeout(), trust_env=False) as client:
                # total budget: the read timeout restarts on every received byte, a non-streaming reply is one read - the outer bound keeps a trickling server in check
                resp = await asyncio.wait_for(client.post(f"{self.base_url}/chat/completions", json=body, headers=self._headers()),
                                              timeout=self.read_timeout + self.connect_timeout + 1.0)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - connection refused / timeout / protocol error: class name only (the text may carry the host)
            logger.warning("local LLM connection failed (%s)", type(exc).__name__)
            raise _unavailable() from None
        if resp.status_code >= 400:
            if native_tools and resp.status_code in (400, 422, 500) and self._mentions_tools(resp):
                raise _ToolsRejected(resp.status_code)
            logger.warning("local LLM HTTP %s", resp.status_code)        # status only: an error body may echo prompt text
            raise _http_error(resp.status_code)
        try:
            data = resp.json()
        except Exception:  # noqa: BLE001
            logger.warning("local LLM returned a non-JSON body (HTTP %s)", resp.status_code)
            raise _empty() from None
        if not isinstance(data, dict):
            raise _empty()
        return data

    @staticmethod
    def _mentions_tools(resp: Any) -> bool:
        try:
            body = str(resp.text or "")[:4000].lower()
        except Exception:  # noqa: BLE001
            return False
        return bool(re.search(r"tool|function|template", body))

    # --- prompt ------------------------------------------------------------------------------
    def _system_prompt(self, locale: str, page_context: Optional[Dict[str, Any]], allowed_templates: Optional[List[str]], prompt_tools: bool) -> str:
        sp = OpenAICompatibleProvider._build_system_prompt(locale, page_context, allowed_templates)
        sp += "\n" + prompt_policy.AZURE_RULE_6 + prompt_policy.AZURE_RULE_6_TZ.format(tz=getattr(self.settings, "default_timezone", "UTC"))
        sp += prompt_policy.lit_rule(self.settings)                              # lit-search 1214: rule 7 only when LIT_SEARCH_ENABLED
        sp += prompt_policy.local_knowledge_rules(self.settings)                 # local-knowledge 1214: rules 8 / 9 only with their flags
        if prompt_tools:
            sp += "\n" + prompt_policy.tool_protocol_block(self.settings)
        return prompt_policy.harden(sp, self.settings)

    def _effective_mode(self) -> str:
        if self.tools_mode == "auto" and (self.base_url, self.model) in self._prompt_mode_endpoints:
            return "prompt"
        return self.tools_mode

    # --- generate ----------------------------------------------------------------------------
    async def generate(
        self,
        *,
        messages: List[Dict[str, Any]],
        locale: str,
        page_context: Optional[Dict[str, Any]] = None,
        allowed_templates: Optional[List[str]] = None,
    ) -> LLMResponse:
        try:
            return await self._generate_local(messages=messages, locale=locale, page_context=page_context, allowed_templates=allowed_templates)
        except AgentError as exc:
            if not self.fallback_enabled or exc.code not in ("LLM_UNAVAILABLE", "LLM_BUSY"):
                raise
            fb = self._fallback_provider()
            if fb is None:
                raise
            # the local slot is already released here: the Azure call never holds the semaphore
            logger.warning("local LLM unavailable (%s); answering with the fallback provider", exc.code)
            return await fb.generate(messages=messages, locale=locale, page_context=page_context, allowed_templates=allowed_templates)

    async def _generate_local(self, *, messages, locale, page_context, allowed_templates) -> LLMResponse:
        gate = _gate(self.max_concurrency)
        await _acquire(gate, self.max_queue, self.queue_wait)
        try:
            mode = self._effective_mode()
            try:
                return await self._call(messages, locale, page_context, allowed_templates, native=(mode in ("native", "auto")))
            except _ToolsRejected as rej:
                if mode != "auto":
                    logger.warning("local LLM rejected native tool calling (HTTP %s) and LOCAL_LLM_TOOLS=native; use auto or prompt", rej.status)
                    raise _http_error(rej.status) from None
                logger.warning("local LLM rejected native tool calling (HTTP %s); switching to the prompt tool protocol for this process", rej.status)
                type(self)._prompt_mode_endpoints.add((self.base_url, self.model))
                try:
                    return await self._call(messages, locale, page_context, allowed_templates, native=False)
                except _ToolsRejected as again:  # cannot happen without tools; kept as a plain error for safety
                    raise _http_error(again.status) from None
        finally:
            gate.sem.release()

    async def _call(self, messages, locale, page_context, allowed_templates, *, native: bool) -> LLMResponse:
        system_prompt = self._system_prompt(locale, page_context, allowed_templates, prompt_tools=not native)
        outbound: List[Dict[str, Any]] = [{"role": "system", "content": system_prompt}, *list(messages or [])]
        redacted_count = 0
        if requires_phi_redaction(self.settings):
            outbound, mapping = self.redactor.redact_messages(outbound)
            redacted_count = len(mapping)
        outbound = normalize_messages(outbound)
        body: Dict[str, Any] = {
            "model": self.model,
            "messages": outbound,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "stream": False,
        }
        if native:
            body["tools"] = tools_for(self.settings)
            body["tool_choice"] = "auto"
        data = await self._post_chat(body, native_tools=native)
        choices = data.get("choices") or []
        if not choices or not isinstance(choices[0], dict):
            raise _empty()
        msg = choices[0].get("message") or {}
        raw_content = msg.get("content")
        if isinstance(raw_content, list):                 # content parts
            raw_content = "".join(str(p.get("text") or "") for p in raw_content if isinstance(p, dict))
        content = strip_think(str(raw_content or ""))
        calls: List[LLMToolCall] = []
        for tc in msg.get("tool_calls") or []:
            c = _one_call(tc)
            if c is not None:
                calls.append(c)
        if not calls:
            calls, content = extract_tool_calls(content)
        if not calls:
            content = clean_reply(content)
        if not content.strip() and not calls:
            raise _empty()
        return LLMResponse(content=content, tool_calls=calls, provider=self.provider_name, model=self.model, redacted_phi_count=redacted_count)

    # --- fallback ----------------------------------------------------------------------------
    def _fallback_settings(self) -> Any:
        s = self.settings
        if hasattr(s, "model_copy"):
            return s.model_copy(update={"llm_provider": "azure_openai"})       # the Azure provider then redacts PHI exactly as it does as primary provider
        from types import SimpleNamespace
        return SimpleNamespace(**{**vars(s), "llm_provider": "azure_openai"})

    def _fallback_provider(self) -> Optional[LLMProvider]:
        if self._fallback is not None:
            return self._fallback
        if self._fallback_failed:
            return None
        try:
            from app.llm.azure_openai import AzureOpenAIProvider
            self._fallback = AzureOpenAIProvider(self._fallback_settings())
        except Exception as exc:  # noqa: BLE001 - missing LLM_* configuration: the local error is raised
            self._fallback_failed = True
            if not type(self)._fallback_warned:
                type(self)._fallback_warned = True
                logger.warning("LOCAL_LLM_FALLBACK_TO_AZURE=true but the fallback provider cannot be built (%s); local errors are returned as they are", type(exc).__name__)
            return None
        return self._fallback

    # --- readiness ---------------------------------------------------------------------------
    async def ready(self) -> bool:
        now = time.monotonic()
        if self._ready_cache is not None and now - self._ready_cache[0] < self.ready_cache_seconds:
            return self._ready_cache[1]
        ok = False
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(READY_TIMEOUT_SECONDS), trust_env=False) as client:
                resp = await client.get(f"{self.base_url}/models", headers=self._headers())
            ok = resp.status_code == 200
            if not ok:
                logger.info("local LLM readiness probe: HTTP %s", resp.status_code)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.info("local LLM readiness probe failed (%s)", type(exc).__name__)
            ok = False
        if not ok and self.fallback_enabled:
            ok = self._fallback_provider() is not None
        self._ready_cache = (time.monotonic(), ok)
        return ok
