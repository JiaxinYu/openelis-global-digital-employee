# Literature / guideline lookup (`LIT_SEARCH_ENABLED`) - operator guide v1 (2026-12-14)

The Digital MT assistant can look up published guidelines and articles in
**PubMed** (NCBI E-utilities) and **Europe PMC**. It answers with the
articles the sources returned: PMID link, title, journal, publication date,
first author and a short abstract excerpt. **The feature is off by default.**
It works the same with `LLM_PROVIDER=azure_openai` and `LLM_PROVIDER=local_openai`
(native tools and the prompt-JSON tool protocol).

Code: `services/digital-employee/app/llm/lit_search.py` (sanitiser, client,
cache, rate limiter, parsers, answer card, citation check). The handler is in
`app/api/orchestrator.py` (`search_literature` branch +
`_literature_lookup`), the tool schema is in `app/llm/base.py`
(`LIT_SEARCH_TOOL_SCHEMA`, `tools_for(settings)`), and rule 7 is in
`app/llm/prompt_policy.py` (`LIT_RULE_7`).

## 1. Switch on / roll back

| Goal | Set |
| --- | --- |
| Enable | `LIT_SEARCH_ENABLED=true` (restart the DE api container) and allow outbound HTTPS to the two hosts in section 5 |
| Roll back | `LIT_SEARCH_ENABLED=false` (or remove the variable) and restart. The tool is then not advertised to the model, rule 7 is not in the prompt, and a call the model makes anyway is refused (audit `CHAT_TOOL_CALL`, `DENIED`, `TOOL_DISABLED`; the user sees "Literature lookup is not available on this system." / 「本系統目前未開放文獻查詢。」). Behaviour is then the same as before this change. |

## 2. Environment variables

| Variable | Default | Meaning |
| --- | --- | --- |
| `LIT_SEARCH_ENABLED` | `false` | Master switch. |
| `LIT_SEARCH_SOURCES` | `pubmed,europepmc` | Order = preference. PubMed first; Europe PMC fills up to the result count or replaces PubMed when PubMed fails. Unknown names are ignored. |
| `LIT_SEARCH_MAX_RESULTS` | `5` | Articles per answer. The model may ask for fewer. Hard maximum in code: 8. |
| `LIT_SEARCH_TIMEOUT_SECONDS` | `12` | Budget for the **whole** lookup (all requests). Each connection attempt has its own 5 s connect timeout. |
| `LIT_SEARCH_CACHE_TTL_SECONDS` | `3600` | In-memory cache per process, keyed by the sanitised query (case-insensitive), result count, year filter and sources. Holds at most 128 entries. `0` turns it off. Failed lookups are never cached. |
| `LIT_SEARCH_NCBI_API_KEY_FILE` | "" | Optional file that holds an NCBI API key (e.g. `/run/secrets/ncbi_api_key`). It is read on each lookup and sent **only** as the `api_key` parameter to `eutils.ncbi.nlm.nih.gov`. It is never logged, audited or returned. An unreadable file, or one that does not hold a plain alphanumeric key, gives one WARNING and the lookup runs without a key. |
| `LIT_SEARCH_CONTACT_EMAIL` | "" | Optional NCBI `email` parameter (NCBI etiquette). Use a team mailbox, not a person. |
| `LIT_SEARCH_RATE_PER_SECOND` | `3` | Requests per second per host for this process. NCBI is capped in code at 3/s without a key and 10/s with one. Europe PMC is capped at 10/s. |
| `LIT_SEARCH_HTTPS_PROXY` | "" | Optional egress proxy for these requests only (like `LLM_HTTPS_PROXY`). Environment proxy variables (`HTTPS_PROXY`, `NO_PROXY`, ...) are **ignored** (`trust_env=False`), so nothing can route around the configured path. |

The NCBI `tool` parameter is always `openelis-digital-mt`.

Block for `.env.digital-employee.example` (placeholders only). This session's
rules do not allow reading or writing `.env*` files, so it was **not** added to
that file. Paste it by hand:

```
# ---- literature / guideline lookup (lit-search 1214; off by default) ----
LIT_SEARCH_ENABLED=false
LIT_SEARCH_SOURCES=pubmed,europepmc
LIT_SEARCH_MAX_RESULTS=5
LIT_SEARCH_TIMEOUT_SECONDS=12
LIT_SEARCH_CACHE_TTL_SECONDS=3600
LIT_SEARCH_NCBI_API_KEY_FILE=
LIT_SEARCH_CONTACT_EMAIL=
LIT_SEARCH_RATE_PER_SECOND=3
LIT_SEARCH_HTTPS_PROXY=
```

### Trial deployment (medgemma-switch-1214)

No new files in `deploy/medgemma-switch-1214/` are needed. The knobs are plain,
non-secret environment variables:

* **Local mode** (`switch-llm_v1.sh local`): add the lines to
  `~/astai-trial/local-llm-1214.env` (that file is the `env_file` of
  `compose.local-llm-1214.yml`). Then run
  `FORCE_AGAIN=1 /bin/bash ~/astai-trial/switch-llm_v1.sh local`.
* **Azure mode**: `local-llm-1214.env` is only read through the local overlay.
  Put the same lines in the environment of the DE api service of the running
  compose file.
* An NCBI key is optional. If you use one, mount it as a file (for example
  `secrets/ncbi_api_key`, mode 600) and set `LIT_SEARCH_NCBI_API_KEY_FILE` to
  the in-container path. **Never** put the key itself in an env file.

Minimal lines for `local-llm-1214.env`:

```
LIT_SEARCH_ENABLED=true
LIT_SEARCH_SOURCES=pubmed,europepmc
LIT_SEARCH_MAX_RESULTS=5
LIT_SEARCH_TIMEOUT_SECONDS=12
```

## 3. When the model uses it

The tool (`search_literature`, an internal name that is never shown to users)
is advertised only with the flag on. Its description and **rule 7** of the
system prompt say:

* use it only for questions about guidelines, literature, new knowledge or the latest evidence;
* questions about the laboratory's own data keep using the data tools (`run_analytics_template`, `run_guarded_sql`, ...);
* cite only articles that the lookup returned in this turn, state the publication date, say so when nothing was found, never present literature as advice for a specific patient;
* the query holds medical words only.

Every authenticated role that can chat may use it. No lab data is read and no
RBAC permission is needed. The chat rate limit (`app/ratelimit/chat.py`), the
suspension gate and the guardrails run **before** the model is called, as for
every other turn. At most one lookup runs per turn; further calls in the same
reply are ignored.

## 4. What the user sees (no second model turn)

The orchestrator calls the model once per turn and never sends tool results
back to it. This is the existing design: analytics replies are the tool's
`summary_text`. A summary written by the model would therefore need a second,
new model call, and that text could not be checked well against the sources
(numbers, claims). So the reply is a **deterministic answer card** in the
user's locale (en / zh-TW):

* one lead line with the sanitised query (plus a note when personal details were removed);
* a header with the source names, the retrieval date, the article count and the reminder that this is general background, not advice for a specific patient;
* per article: title (with "Guideline" / "Preprint, not peer reviewed" tags), journal, publication date (`YYYY-MM-DD`, `YYYY-MM` or `YYYY`), first author + "et al.", `[PMID n](https://pubmed.ncbi.nlm.nih.gov/n/)` (or a Europe PMC link for items without a PMID), DOI, and the abstract excerpt in quotation marks (at most about 700 characters).

The model's own text in that turn is dropped. Other outcomes:

| Outcome | en | zh-TW |
| --- | --- | --- |
| query rejected (personal data) | "I did not run that literature lookup: the search words contained details that could identify a person ..." | 「這個文獻查詢的關鍵字含有可識別個人的資訊……所以沒有送出。」 |
| sources unreachable / timeout / 429 / 5xx | "The literature databases could not be reached just now, so nothing was looked up. ... without a source I will not quote literature from memory." | 「目前無法連線到文獻資料庫，這次沒有查到任何資料……」 |
| nothing found | "No published articles matched "...". You could try broader or different medical wording." | 「……沒有找到相符的文章。……」 |

The response and the stored message carry an additive `literature` key:
`status`, `query`, `query_status`, `count`, and `items` (pmid, doi, title,
journal, pub_date, authors, url, source, guideline, preprint, snippet). The
frontend does not need it; it is the provenance for later citation checks.

## 5. Egress

Hard-coded allow-list in the client (`ALLOWED_HOSTS`):

| Host | Used for |
| --- | --- |
| `eutils.ncbi.nlm.nih.gov` (HTTPS 443) | `esearch.fcgi`, `esummary.fcgi`, `efetch.fcgi` under `/entrez/eutils/` |
| `www.ebi.ac.uk` (HTTPS 443) | `/europepmc/webservices/rest/search` |

The client only uses `https`, port 443, and URLs without user info. Redirects
are not followed (a 3xx counts as "source unavailable"). A request hook
checks every request again before it is sent, so no hop can leave the
allow-list. TLS is always verified. The only links that appear in an answer
are built by the code itself: `https://pubmed.ncbi.nlm.nih.gov/<PMID>/` and
`https://europepmc.org/article/<SRC>/<ID>`. The browser opens these links;
the server never calls them.

**Network change needed (16GB trial / Mac mini):** the DE api container needs
outbound HTTPS 443 to `eutils.ncbi.nlm.nih.gov` and `www.ebi.ac.uk`. The Mac
mini trial container has direct internet access. On the box sim stack, the
`llm-egress` allow-list would need these two hosts (or set
`LIT_SEARCH_HTTPS_PROXY` to an egress proxy that allows them). Without
egress, every lookup ends as "could not be reached". Nothing breaks.

## 6. Personal data (PHI) rules for the query

The query the model proposes is **never sent as it is**. `sanitize_query`:

1. drops control characters, applies NFKC, and caps the input (2000 characters read, 200 sent);
2. removes the identifiers the user typed in this message (found with the same detectors), even when the model changed their case;
3. removes what the existing detectors find: `PHIRedactor` (e-mail, labelled DOB, national / MRN-style IDs, labelled names, phones); all `safe_harbor` shapes (dates other than a bare year, phones, fax, e-mail, URL, MRN / account / accession / licence labels, IP, addresses ...); the output guard's record-reference shape (`SIM26-000123`, `INF000123`); guardrails identifier tokens (7+ digits, national ID); `entity_check` patient / specimen entities; any URL; names (honorific + name, a capitalised possessive such as "John Smith's", capitalised word runs outside a medical / organisation vocabulary with common given names, labelled or titled Chinese names such as 「王小明先生」); and any run of 5 or more digits (a year range such as `2019-2024` is kept). Leftover labels ("DOB", "MRN") are removed too;
4. keeps standard references (`ISO 15189`, `CLSI M100`, `ATCC 25922`, `ICD-10`);
5. applies a character allow-list (letters in any script, digits, space, `- + / ( ) . , : ; ' % &`).

Decision:

* **clean**: nothing removed. The query is sent unchanged (e.g. "Clostridioides difficile testing algorithm guideline 2024", 「糖化血色素 診斷標準 最新指引」).
* **sanitized**: identifiers were removed, but more medical text than identifier text remains. The cleaned query is sent and the answer says that personal details were removed.
* **rejected**: the query was mostly identifiers (removed characters >= kept characters, or less than 40 % of the text kept), or no medical word is left. **Nothing is sent.** The user gets the localized message and an audit row is written.

Limits: lower-case names that the user did not type in the same message, and
Chinese names without a title or label, cannot be recognised by pattern. Rule 7
and the tool description tell the model to send medical words only. The PHI
redaction of the model call itself is unchanged.

## 7. Untrusted results (indirect prompt injection)

Result text comes from outside. Per article, HTML tags and entities, URLs,
bare domains, control characters and markdown control characters are removed,
and the lengths are capped. The title / journal / authors / excerpt then go
through `app.guardrails.untrusted.sanitize_untrusted` (rules + local
classifier, per field and joined windows). A flagged field is replaced by
"[content removed: suspected instruction injection in untrusted data]", and
the audit row counts it (`injection_dropped`). The excerpt is shown in
quotation marks under a header that says it is quoted data. The text never
goes back to the model in the same turn. The model cannot act on it, because
there is no second turn.

In later turns, the card is ordinary assistant history: it was already
scrubbed and passed both output guards.

## 8. Output-side checks

* **No invented citations** (flag on): before the output guards, every `PMID n`, PubMed URL and DOI in the reply must come from this turn's lookup or from an earlier answer card of the same conversation (`structured_payload.literature`). Anything else is replaced by "[unverified reference removed]" / 「［未經查證的文獻編號已移除］」, and an audit row `LIT_CITATION_UNVERIFIED` records the count. With the flag off, replies are not changed (same as before).
* **Output privacy guard**: the card is checked as its own surface. Its text is registered as provenance, so publication dates, PMIDs and DOIs from public sources are not mistaken for patient identifiers.
* **Disclosure guard (hide-model)**: the card is a *data* surface. Article titles may name AI products ("ChatGPT and Gemini for report drafting"), so the vendor lexicon (D4/D6/D7) is not applied to it. The canary, prompt text, configured deployment names and internal tool names (D1/D2/D3/D5) still are. The lead line is model-facing free text and is fully checked. The card joins the reply only after both guards have passed. If a guard blocks, the card is dropped.
* The tool name `search_literature`, its description and rule 7 are part of the guard's fingerprint **whether the flag is on or off** (`ALL_TOOL_SCHEMAS`, `static_prompt_texts()`). A reply that contains them is replaced by the fixed refusal.

## 9. Audit

One row per lookup, `action_type = LIT_SEARCH`, tier 0,
`tool_name = search_literature`. Non-administrators see the label
`literature` (`disclosure_guard._PUBLIC_TOOL`). `input_summary` holds:
`query` (sanitised only, "" when rejected), `query_status`, `removed`
(category -> count, never values), `reason`, `sources`, `source_status`
(`ok` / `empty` / `not_needed` / `timeout` / `connection_error` / `http_429` /
`http_5xx` / `http_4xx` / `redirect_refused` / `egress_refused` /
`bad_response`), `result_count`, `status`, `latency_ms`, `cached`,
`injection_dropped`. The outcome is `SUCCESS` (ok / empty), `DENIED`
(rejected, `LIT_QUERY_PERSONAL_DATA`) or `FAILED` (`LIT_SOURCE_UNAVAILABLE`).
The audit never holds the model's raw query, the user's text, the API key or
request URLs. The `CHAT` row of the turn carries `tool_name = search_literature`.
Metrics: `lit_search_<status>_total`.

## 10. Failure modes

| Situation | Result |
| --- | --- |
| Network error, DNS failure, TLS error | source `connection_error`, next source is tried; both fail -> "could not be reached" |
| Timeout (connect 5 s, or the whole budget) | `timeout` -> "could not be reached" |
| HTTP 429 | one retry after `min(Retry-After, 2 s)`; a second 429 -> `http_429` |
| HTTP 5xx / 4xx / 3xx | `http_5xx` / `http_4xx` / `redirect_refused`, next source |
| Malformed JSON | `bad_response`, next source |
| Malformed / entity-declaring XML from `efetch` | citations are kept without abstracts |
| Any other exception | logged as class name only; "could not be reached" |

The user never sees a stack trace. Logs carry the source name and the status
word only. httpx request logging is raised to WARNING, because its INFO lines
contain URLs, and with a key the URL would hold `api_key=`.

## 11. Adding a future source

1. Add its host to `ALLOWED_HOSTS` and its base URL constant in `lit_search.py` (HTTPS only), and open egress for it.
2. Add a name to `KNOWN_SOURCES`, a parser `parse_<source>(data) -> [item]` that returns the same item keys (`pmid`, `doi`, `title`, `journal`, `pub_date`, `authors`, `pub_types`, `source`, `preprint`, `abstract`), runs every text through `clean_text`, and never passes a URL from the source through.
3. Add a `_<source>(client, query, n, from_year)` method, and dispatch it in `LitSearchClient._run`. `_merge` already dedupes by PMID / DOI.
4. If the answer should link to the new source, build its link in `_link()` from validated ids only.
5. Add synthetic fixtures and tests (parsing, allow-list, failure modes), and update this document.

## 12. Tests

```bash
cd tests/digital-employee && /workspace/m3m4-venv/bin/python -m pytest unit/test_lit_search_1214.py -q
cd tests/guardrails && /workspace/m3m4-venv/bin/python -m pytest test_lit_search_flow_1214.py -q
```

The sources are `httpx.MockTransport` (no socket). Model servers are the
localhost mock oMLX server (`tests/digital-employee/fixtures/mock_omlx_1214.py`).
All data is synthetic (PMIDs 99000001.., invented journals and authors).

Optional live smoke test (the owner runs it by hand; it is never run by CI or
the tests): `scripts/lit_search_live_smoke_1214_v1.py`. It sends one synthetic
query ("hemoglobin A1c diagnostic criteria guideline") to the real sources and
prints counts and statuses only.
