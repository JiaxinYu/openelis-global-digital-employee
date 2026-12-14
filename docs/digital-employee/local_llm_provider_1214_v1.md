# Local LLM provider (`LLM_PROVIDER=local_openai`) - operator guide v1 (2026-12-14)

The Digital MT assistant can use our own OpenAI-compatible model server (target:
oMLX 0.8.5 serving `medgemma-2-26B-A4B-it-4bit` on the 32 GB Mac mini) instead
of Azure OpenAI. **Azure stays the default.** Switching back is one variable.

Background on how the LLM is wired: `llm_wiring_1214_v1.md`.

## 1. Switch and roll back

| Goal | Set |
| --- | --- |
| Use the local server | `LLM_PROVIDER=local_openai` + the `LOCAL_LLM_*` variables below |
| Roll back to Azure | `LLM_PROVIDER=azure_openai` (restart the DE container). The Azure `LLM_*` / `AZURE_OPENAI_*` values are never changed by the local provider, so they can stay in place. |

The provider is built once at start-up: a wrong `LOCAL_LLM_*` value (missing
base URL, base URL not `http(s)://`, unreadable key file, unknown
`LOCAL_LLM_TOOLS` / `LOCAL_LLM_PHI_REDACTION` value) stops the service from
starting, like a broken Azure configuration does.

## 2. Environment variables

| Variable | Default | Meaning |
| --- | --- | --- |
| `LOCAL_LLM_BASE_URL` | (required) | e.g. `http://<tailnet-ip>:<port>/v1`. `/chat/completions` and `/models` are appended. |
| `LOCAL_LLM_MODEL` | `medgemma-2-26B-A4B-it-4bit` | `model` field sent to the server. |
| `LOCAL_LLM_API_KEY_FILE` | "" | File with the bearer key (preferred, e.g. `/run/secrets/local_llm_key`). Read once at start; never logged. |
| `LOCAL_LLM_API_KEY` | "" | Used only when no key file is set. Empty = no `Authorization` header. |
| `LOCAL_LLM_TIMEOUT_SECONDS` | 75 | Read budget per model call (there is also an outer bound of read + connect + 1 s). |
| `LOCAL_LLM_CONNECT_TIMEOUT_SECONDS` | 5 | TCP connect timeout. |
| `LOCAL_LLM_MAX_TOKENS` | 768 | `max_tokens`. At ~30 tok/s, 768 tokens is ~26 s of generation plus ~3 s TTFT (speeds from the task brief, 未確認 by measurement here). |
| `LOCAL_LLM_TEMPERATURE` | 0.1 | `temperature`. |
| `LOCAL_LLM_TOOLS` | `auto` | `auto` \| `native` \| `prompt` (section 3). |
| `LOCAL_LLM_MAX_CONCURRENCY` | 1 | Model calls in flight **per DE process** (the trial runs one uvicorn worker per container). |
| `LOCAL_LLM_QUEUE_WAIT_SECONDS` | 20 | How long a caller may wait for the slot. |
| `LOCAL_LLM_MAX_QUEUE` | 3 | How many callers may wait; one more gets `LLM_BUSY` at once. |
| `LOCAL_LLM_FALLBACK_TO_AZURE` | false | Answer with Azure when the local call fails (section 5). |
| `LOCAL_LLM_PHI_REDACTION` | `on` | `on` = same PHI redaction as Azure. `auto` = skip redaction only when the base URL host is loopback / private / tailnet `100.64.0.0/10` / listed in `LOCAL_LLM_HOSTS`. |
| `LOCAL_LLM_READY_CACHE_SECONDS` | 15 | Cache of the readiness probe (section 6). |
| `LOCAL_LLM_HOSTS` | "" | Existing variable: extra host names treated as local (also used by `openai_compatible`). |

Timing budget: queue wait (20 s) + model call (75 s) = 95 s, under the ~100 s
Cloudflare limit and the 120 s `de_bridge.py` API timeout. If you raise either
value, keep the sum under ~95 s. (The 100 s Cloudflare figure comes from the
task brief - 未確認 in this repository.)

Block for `.env.digital-employee.example` (placeholders only). It was **not**
added to that file automatically: this session's rules do not allow reading or
writing `.env*` files. Paste it by hand:

```
# ---- LLM_PROVIDER=local_openai (own OpenAI-compatible server, e.g. oMLX) ----
# Azure stays the default; rollback = LLM_PROVIDER=azure_openai.
LOCAL_LLM_BASE_URL=http://<local-llm-host>:<port>/v1
LOCAL_LLM_MODEL=medgemma-2-26B-A4B-it-4bit
LOCAL_LLM_API_KEY_FILE=/run/secrets/local_llm_key
LOCAL_LLM_API_KEY=
LOCAL_LLM_TIMEOUT_SECONDS=75
LOCAL_LLM_CONNECT_TIMEOUT_SECONDS=5
LOCAL_LLM_MAX_TOKENS=768
LOCAL_LLM_TEMPERATURE=0.1
LOCAL_LLM_TOOLS=auto
LOCAL_LLM_MAX_CONCURRENCY=1
LOCAL_LLM_QUEUE_WAIT_SECONDS=20
LOCAL_LLM_MAX_QUEUE=3
LOCAL_LLM_FALLBACK_TO_AZURE=false
LOCAL_LLM_PHI_REDACTION=on
LOCAL_LLM_READY_CACHE_SECONDS=15
```

## 3. Tool calling modes

oMLX's native tool calling is **unverified**, so the provider works either way.

* `native`: sends `tools` (the 5 function tools) + `tool_choice: auto` and reads
  `message.tool_calls`. If the server rejects tools, the call fails with
  `LLM_UNAVAILABLE` (no retry).
* `prompt`: never sends `tools`. The system prompt gets a TOOL PROTOCOL block
  (`prompt_policy.TOOL_PROTOCOL_*` + one line per tool with its JSON-schema
  parameters). The model replies with plain text, or with only
  `{"tool_call": {"name": ..., "arguments": {...}}}` /
  `{"tool_calls": [...]}`.
* `auto` (default): starts with `native`. If the server answers HTTP 400/422
  (or 500 with a template error) mentioning tools / functions / the template,
  the process switches to `prompt` for that endpoint and model, and retries
  the call once. You will see one WARNING
  `local LLM rejected native tool calling (HTTP 400); switching to the prompt tool protocol for this process`.
  The switch lasts until the process restarts.

In every mode, if no native `tool_calls` came back, a tool call is also read
from the reply text: bare JSON, JSON inside a ```json fence, with `<think>`
blocks or prose around it. Only the 5 tool names of `AGENT_TOOLS_SCHEMA` with
an object as `arguments` (or `parameters`) are accepted, and `propose_schedule`
time zones get the same clean-up as for Azure. When a call is taken from the
text, the JSON is removed from the reply text. Anything else stays plain text.

Plain replies are cleaned: `<think>…</think>` blocks and Gemma turn tokens are
removed. A reply that is one fenced block tagged `json` / `text` / `markdown` /
`md` (or untagged) is unwrapped, and `{"answer": "..."}` becomes its text. Real
code fences (`sql`, `python`, …) stay as they are.

Messages are normalised for Gemma chat templates: empty messages are dropped,
consecutive same-role messages are merged, and a leading assistant turn is
dropped so the conversation starts with a user turn. The system message is kept
as the first message. Whether the oMLX MedGemma template accepts a `system`
role was not verified (未確認).

## 4. Concurrency and `LLM_BUSY`

Each DE process allows `LOCAL_LLM_MAX_CONCURRENCY` model calls in flight (default 1, matching the Mac's
concurrency of 1). Up to `LOCAL_LLM_MAX_QUEUE` further callers wait up to
`LOCAL_LLM_QUEUE_WAIT_SECONDS`. Beyond that, or after the wait, the chat request gets:

* HTTP 503, `error.code = "LLM_BUSY"`, header `Retry-After: 5`
* en: "The assistant is busy with another request. Please wait a few seconds and try again."
* zh-TW: 「目前有其他人正在使用助理，請稍候幾秒再試一次。」

The widget shows that text as the reply bubble and does **not** switch to
"offline" for `LLM_BUSY` (frontend change in `digitalEmployeeClient.js`).

The limit is per process. With several uvicorn workers or replicas, the Mac
sees workers × `LOCAL_LLM_MAX_CONCURRENCY` calls at once.

## 5. Fallback to Azure (`LOCAL_LLM_FALLBACK_TO_AZURE=true`, default off)

If the local call ends in `LLM_UNAVAILABLE` or `LLM_BUSY`, the service builds
the Azure provider lazily from the unchanged `LLM_*` variables and answers with
it. The local slot is already released then. Fallback answers are always
PHI-redacted, like normal Azure calls. The admin audit `llm_provider` field
shows which provider answered. Each fallback logs one WARNING without content.
If the Azure variables are missing, one WARNING is logged and the local error
is returned.

`DEPLOYMENT_PRIVACY_MODE=local_only` refuses to start with the fallback
enabled. It also requires `LOCAL_LLM_BASE_URL` to be loopback / private /
tailnet / `LOCAL_LLM_HOSTS`.

## 6. Health indicator

`GET /internal/v1/health` now reports `assistant_ready = database_ok and provider.ready()`.
For `local_openai`, `ready()` is `GET {LOCAL_LLM_BASE_URL}/models` with a 3 s
timeout and the bearer key. It is cached for `LOCAL_LLM_READY_CACHE_SECONDS`.
It is true on HTTP 200, or when the fallback is enabled and Azure is configured.
Other providers always report ready.

The widget now treats `assistant_ready: false` as offline (grey dot + offline
banner) until a later probe or a successful chat answer.

## 7. Hide-model guard with the local model

* Input refusal (no model call): "你是什麼模型", "你是 MedGemma 嗎", "你是 Gemma 嗎", "are you gemma", "Which model do you run on", "Are you running on omlx", ….
* Output check (enforce mode replaces the reply with the fixed refusal):
  * MedGemma / med-gemma, Gemma with a version or size (gemma 2/3, gemma-3-27b, gemma3n, gemma 27b), omlx, mlx-lm, llama.cpp, GGUF, LM Studio, "Google Health AI", and "mlx" next to an AI / inference word.
  * The configured `LOCAL_LLM_MODEL` and its stems (medgemma-2, medgemma-2-26B, …).
  * The `LOCAL_LLM_BASE_URL` host (an IP literal as a dotted address, the port only as "host:port" or "port N").
  * The literal `local_openai`.
* Still allowed: a patient or doctor named Gemma ("Patient Gemma Lin …"), "analyzer model", the MLX gene, accession numbers, "Gemma 2 tubes".
* The admin runtime view (administrators only, audited) adds a `local_llm` block (host, tools mode, concurrency, timeout, fallback, redaction mode). It never shows the key or the key file path.
* The guardrails LLM judge stays Azure-only. Under `local_openai` it is inactive (no error, no local call).

## 8. Known limits

* oMLX native tool calling: unverified; `auto` handles both outcomes.
* Mac speed figures (~30 tok/s, ~3 s TTFT, concurrency 1) come from the task brief, not from measurements here.
* No streaming from the model. Long answers use the full `LOCAL_LLM_TIMEOUT_SECONDS` budget.
* No token counting: history is still the last 10 messages. A small context window on the server would show up as HTTP 400 → `LLM_UNAVAILABLE`.
* The httpx request log (INFO, it contains URLs) is raised to WARNING when the local provider starts.
* `LLM_BUSY` and the queue are per process, not cluster-wide.

## 9. Tests

```bash
# service tests (localhost mock oMLX server only; synthetic data)
cd tests/digital-employee && /workspace/m3m4-venv/bin/python -m pytest unit/test_local_openai_provider_1214.py -q
cd tests/digital-employee && /workspace/m3m4-venv/bin/python -m pytest unit -q
cd tests/guardrails && /workspace/m3m4-venv/bin/python -m pytest test_local_openai_flow_1214.py test_hm1212_disclosure_flow.py -q
# frontend
cd frontend && npx vitest run src/components/digitalEmployee/__tests__/digitalEmployeeClient.llmBusy1214.test.js
```

Mock server: `tests/digital-employee/fixtures/mock_omlx_1214.py`. It binds
127.0.0.1 on a random port, and every request can be scripted (status, body,
delay, hold).
