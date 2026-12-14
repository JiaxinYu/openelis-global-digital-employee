# Digital MT - how the LLM is wired (as of origin/main 5ee021b, 2026-12-14)

Read-only survey written before adding `LLM_PROVIDER=local_openai` (medgemma-switch 1214).
Paths are relative to the repository root; the service lives in
`services/digital-employee/`. Numbers are taken from the files named next to
them.

## 1. Provider selection

| Piece | File | What it does |
| --- | --- | --- |
| Settings | `app/core/config.py` | `LLM_PROVIDER` Literal `mock \| openai_compatible \| azure_openai \| gemini \| anthropic` (code default `mock`; the trial compose sets `azure_openai`). `LLM_MODEL`, `LLM_BASE_URL`, `LLM_API_KEY(_FILE)`, `LLM_TIMEOUT_SECONDS` (code default 30; trial compose 45), `LLM_HTTPS_PROXY`, `LLM_CA_BUNDLE`, `LLM_REASONING_EFFORT`, `AZURE_OPENAI_AUTH_HEADER`, `AZURE_OPENAI_API` (`responses` default \| `chat`), `LOCAL_LLM_HOSTS`, `DEPLOYMENT_PRIVACY_MODE` (`dev_hybrid` \| `local_only`). |
| Factory | `app/llm/factory.py` | `create_llm_provider(settings)` - one provider object per process, built in `app/main.py:create_app` and stored on `app.state.llm_provider`; the same object is handed to `AgentOrchestrator` (and to `GuardEngine` inside it). |
| Interface | `app/llm/base.py` | `LLMProvider.generate(messages, locale, page_context, allowed_templates) -> LLMResponse(content, tool_calls[LLMToolCall(name, arguments)], links, provider, model, redacted_phi_count)`. `AGENT_TOOLS_SCHEMA` = 5 function tools (`run_analytics_template`, `run_guarded_sql`, `propose_schedule`, `propose_webhook`, `propose_form_fill`). |
| Azure | `app/llm/azure_openai.py` | Subclass of `OpenAICompatibleProvider`. Responses API (`POST {LLM_BASE_URL}/responses`, `instructions` = system prompt, `input` = user/assistant items, `tools` flattened, `tool_choice: auto`, `store: false`, optional `reasoning.effort`). `chat` style: `/chat/completions` with `reasoning_effort: none`. Key from `LLM_API_KEY_FILE` (preferred) via `load_api_key`; header `api-key` (default) or bearer. `normalize_tool_call` drops a non-IANA `timezone` from `propose_schedule`. |
| OpenAI-compatible | `app/llm/openai_compatible.py` | `/chat/completions` with tools + `temperature 0.1`. `_build_system_prompt` (static parts from `prompt_policy`), reply language from `app/llm/lang.py:language_name(locale)` (e.g. "Traditional Chinese (zh-TW)"). |
| Prompt policy | `app/llm/prompt_policy.py` | Static prompt sentences; `AZURE_RULE_6` (+ `_TZ`) = "decide on the latest message, call a tool only for data/report/schedule/form"; `harden()` appends the confidentiality clause + per-deployment canary; `static_prompt_texts()` feeds the output-side fingerprint (hide-model 1212). |

## 2. Privacy (`app/core/privacy.py`)

* `requires_phi_redaction(settings)`: `mock` False; `gemini/anthropic/azure_openai` True; `openai_compatible` = not a local endpoint.
* `is_local_or_private_url` decides from the URL text only (loopback / RFC 1918 / link-local / `localhost` / `ollama` / `vllm` / `local-llm` / `*.local` / `*.internal` / `LOCAL_LLM_HOSTS`); DNS is never used. 100.64.0.0/10 (tailnet) is NOT local here.
* `validate_privacy_mode_on_startup`: in `local_only` the cloud providers fail closed; `openai_compatible` must be local.
* `PHIRedactor.redact_messages` replaces e-mail, labelled DOB, national IDs / MRN-style IDs, labelled patient names and 8+ digit phone shapes with `[REDACTED_*]`; the canary survives by design.

## 3. Orchestrator (`app/api/orchestrator.py`)

1. Guard engine (`app/guardrails/engine.py`) and the hide-model input probe (`disclosure_guard.probe_input`) run first; a refused turn never calls the LLM.
2. Messages: the last 10 rows of the conversation (newest 10, then reversed), `{"role", "content"}` only, turns flagged with `structured_payload.guard` are skipped. No `tool` role messages are ever sent back (single-shot tool use).
3. `llm_provider.generate(messages=..., locale=reply_locale, page_context, allowed_templates=user_ctx.allowed_templates())`.
4. `llm_resp.content` is the reply text; each `tool_call` is dispatched by name (`run_analytics_template`, `run_guarded_sql`, clinical rule check, patient lookup, `propose_schedule`, `propose_webhook`, `propose_form_fill`). Analytics tools replace the text with the tool summary; the `propose_*` tools create HITL pending actions and keep the model text. RBAC / SQL guard / cron / SSRF checks apply to every call; failures audit `CHAT_TOOL_CALL`.
5. Output side: `output_guard` (identifiers) then `disclosure_guard.check_output` (prompt / model / vendor / host / tool names; enforce = reply replaced by the fixed refusal, fails closed on an exception).
6. Audit `CHAT` row keeps `llm_provider` / `llm_model` (administrator-only fields).

## 4. Health and readiness

* `GET /internal/v1/health` (`app/api/routes.py`): `assistant_ready = db_ok and app.state.llm_provider is not None` - i.e. always true once the app started; no model probe.
* `GET /health` (public): status only.
* Admin-only `GET /internal/v1/admin/assistant/runtime` -> `disclosure_guard.runtime_info(settings)` (audited).

## 5. Guardrails LLM judge

`GuardEngine._get_judge()` returns a judge only when `GUARD_LLM_JUDGE=true` **and** `llm_provider == "azure_openai"`; `judge_status()["active"]`, `app/api/guard_routes.py` and `app/guardrails/cli.py status` use the same condition; `app/llm/judge_transport.py` refuses any other provider. Any other provider therefore degrades to "judge inactive" without an exception.

## 6. Timeouts / concurrency along the request path

| Hop | Setting | Value | Source |
| --- | --- | --- | --- |
| Browser -> public URL | Cloudflare tunnel | ~100 s per request (from the task brief, 未確認 in repo) | brief |
| `deploy/trial-macmini/front_proxy.mjs` | Node `http.createServer` defaults; no explicit timeout set | Node defaults (未確認 which Node version on the Mac) | file |
| nginx (`deploy/trial-full/nginx-full.conf`) | `proxy_read_timeout` for `/api/OpenELIS-Global/rest/digital-employee/` | 3600 s | file line 47 |
| `deploy/trial-full/de_bridge.py` | `httpx.Timeout(120.0, connect=5.0, pool=5.0)` for API calls; browser socket timeout 130 s | 120 s | file lines 58, 234 |
| DE service | uvicorn, `CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]`, no `--workers` | 1 worker per container | `Dockerfile:36`, `entrypoint.sh` only runs migrations |
| Azure call | `LLM_TIMEOUT_SECONDS` | 45 s on the trial | `deploy/trial-macmini/compose.mac.yml:143` |

## 7. Frontend (`frontend/src/components/digitalEmployee`)

* `api/digitalEmployeeClient.js:requestJson` turns any non-2xx into `DigitalEmployeeApiError(code, message, localizedMessage, isOffline)`; `isOffline` is true for HTTP 502/503/504 or `AGENT_UNAVAILABLE` - so `LLM_UNAVAILABLE` (503) also flips the widget to "offline".
* `components/DigitalEmployeeContext.jsx:sendMessage` shows a failed chat turn as an assistant bubble: zh locales use `localizedMessage`, other locales `message`.
* The green/grey dot (`de-status-dot`) and the offline banner follow `isOffline`; it is cleared by any successful call (`markOnline`). The `/health` probe runs every 30 s (10 s while offline). Before this change the UI did **not** read `assistant_ready`.

## 8. Capability table (today)

| Capability | Azure (`azure_openai`, responses) | `openai_compatible` |
| --- | --- | --- |
| Tool calling | yes (native function tools, `tool_choice: auto`) | yes (native, assumed supported) |
| Streaming from the model | no (`stream` is never set on the model call; how the chat API's own `stream` option delivers the answer was not reviewed - 未確認) | no |
| JSON mode / `response_format` | no / no | no / no |
| Max context handling | history capped at the last 10 messages; page context capped at 1500 chars in the prompt; no token counting | same |
| Timeout | `LLM_TIMEOUT_SECONDS` (one number, httpx) | same |
| Per-process concurrency limit | none (bounded only by uvicorn / bridge pool) | none |
| PHI redaction | always | only for a non-local endpoint |
