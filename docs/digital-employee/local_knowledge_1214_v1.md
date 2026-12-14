# Digital MT — local knowledge (phase 2, local-knowledge-1214, v1)

Two optional lookups for the Digital MT assistant, both **off by default**:

| Tool (model-facing name) | Public label | Flag | Data |
|---|---|---|---|
| `lookup_snomed` | terminology | `SNOMED_LOOKUP_ENABLED` | SNOMED CT RF2 snapshot → read-only SQLite in the DE container |
| `search_local_guidelines` | guideline | `LOCAL_KB_ENABLED` | licensed guideline PDFs → SQLite KB **on the 32GB Mac only** |

They follow the `search_literature` pattern (`lit_search_1214_v1.md`):

- Flag off → the tool is not advertised; a call the model makes anyway is
  refused with a fixed message and audited.
- Tool names, descriptions and the new prompt rules are in
  `ALL_TOOL_SCHEMAS` / `static_prompt_texts`, so the disclosure guard protects
  them whether the flag is on or off.
- The query is cleaned by the literature-search personal-data sanitizer; a query
  that is mostly identifiers is rejected (`*_QUERY_PERSONAL_DATA` audit).
- Results are untrusted: cleaned with `sanitize_untrusted` and shown quoted.
- The answer card is built deterministically from the results and appended
  **after** the output guards (no second model turn).
- Invented references are removed from the model's text: concept ids that the
  lookup did not return → `[unverified code removed]`; guideline citations
  (CLSI/EUCAST/M100 table/edition/supplement) not returned →
  `[unverified guideline citation removed]` / `［未經查證的指引出處已移除］`.
- Works with Azure (tools), `local_openai` native tools, and `local_openai`
  prompt-JSON mode.

## Architecture

```
 DE container (Linux)                                  32GB Mac (local model host)
 ───────────────────────────────                       ─────────────────────────────────────────────
 orchestrator ── lookup_snomed ──► snomed_lookup.py
                                   └─ SQLite (RO mount, SNOMED_DB_PATH)

 orchestrator ── search_local_guidelines
                 └─ local_kb.py ──HTTPS + key──►  mg_gateway_kb_v1.py  (--enable-kb, tailnet IP:11712)
                    (LOCAL_KB_MODE=remote)              │ POST /v1/kb/search, GET /v1/kb/meta
                                                        ▼
                                                  kb_service_v1.py (127.0.0.1:11713, read-only DB)
                                                        │            └─ optional /v1/embeddings,
                                                        ▼               /v1/rerank on oMLX (loopback)
                                                  ~/astai-local-kb/kb/guideline_kb_v1.sqlite
                                                        ▲
                                                  ingest_pdf_v1.py ◄── ~/astai-local-kb/licensed/*.pdf
```

`LOCAL_KB_MODE=local` (open a KB file inside the container) exists for tests
and development with the **synthetic** fixture only.

## Data flow of one guideline question

1. The model calls `search_local_guidelines {query, doc_id?, edition?}`.
2. `local_kb.py` sanitizes the query (≤300 chars), sends it to the gateway with
   the key from `LOCAL_KB_KEY_FILE` (empty → `LOCAL_LLM_API_KEY_FILE`),
   timeout `LOCAL_KB_TIMEOUT_SECONDS` (20 s), no proxies, no redirects.
3. Gateway checks the key and its separate aux queue (2 in flight, 4 waiting,
   10 s wait, 15 s budget), then forwards to the KB service on loopback.
4. KB service: edition selection (newest `current` edition wins unless an
   edition is named), FTS5 BM25 + table-row match + optional vectors, merged
   by RRF, relevance gate, optional rerank → top-k rows with citation
   (e.g. `CLSI M100 27th ed. (2017), Table 2A, p. 32`).
5. DE: items validated and cleaned, card rendered (superseded-edition warning
   first, zh-TW + en), audit `LOCAL_KB_SEARCH` (the cleaned query, counts,
   status, edition ids, latency — no raw user text, no document text).
6. Nothing found → `本地指引中查無相關內容，無法依記憶作答` (and English) and the
   model's own figures are not shown as guideline values.

Error mapping (card says “not available”, audit carries the reason): 401/403
`auth`, 404 `route_disabled`, 429 `busy`, 504 / timeout `timeout`, other
`http_Nxx`, malformed body `bad_response`.

## Latency budget

Cloudflare closes a proxied request after about 100 s (figure from the task
brief; 未確認 against the current Cloudflare plan). One DE turn = one model
call + at most one lookup, so the lookup is capped at 20 s
(`LOCAL_KB_TIMEOUT_SECONDS`; gateway aux budget 15 s; KB service embed/rerank
budget 8 s). Store query cost on synthetic data: see
`local_kb_store_eval_1214_v1.md` (measured in the dev container, not on the Mac).

## License boundary (CLSI M100)

- The PDF and the KB file stay on the 32GB Mac under `~/astai-local-kb/`
  (mode 600). They are never committed, copied, mounted into containers or
  sent anywhere. The repository contains only a **synthetic** look-alike
  (`tests/fixtures/local_kb/`, “SYNTHETIC” on every page).
- The KB service binds 127.0.0.1 only and refuses to start otherwise; its
  log and `/v1/kb/meta` contain no document text; the DB is opened read-only.
- Only the few rows that answer a question travel to the DE (top-k ≤ 8).
- In later turns the guideline card is **not** re-sent to the model
  (`[quoted reference-document text omitted]` in history), so quoted rows do not
  go to Azure on follow-ups.
- The shown card is stored in the DE conversation database like any answer,
  but only for `LOCAL_KB_CONTENT_RETENTION_DAYS` (default 7, owner decision
  2026-12-14); see "Retention (7 days)" below.
- With `LLM_PROVIDER=azure_openai` the model sees the tool result of the
  current turn; keep the KB flag off with Azure if rows must not reach Azure at
  all.

## What 家鑫 must provide

On the 32GB Mac (never in the repo or the DE container):

```
~/astai-local-kb/
  licensed/CLSI-M100-27ed-2017.pdf     # licensed copy, chmod 600
  kb/guideline_kb_v1.sqlite            # built by ingest_pdf_v1.py
  logs/
```

For SNOMED CT (Taiwan release from 衛福部, under the SNOMED International /
national licence): the RF2 release folder, e.g.
`SnomedCT_..._PRODUCTION_YYYYMMDDT.../Snapshot/Terminology/...` — see
`snomed_rf2_ingest_1214_v1.md`. Only the built SQLite file is mounted read-only
into the DE container.

Also: which embedding / rerank models oMLX serves (names for `--embed-model`,
`--rerank-model`). (Conversation retention: decided 2026-12-14, 7 days — see
"Retention (7 days)".)

## Ingest (on the Mac)

```
python3 tools/guideline_kb/ingest_pdf_v1.py --dry-run \
  --pdf ~/astai-local-kb/licensed/CLSI-M100-27ed-2017.pdf \
  --doc-id CLSI-M100 --title "Performance Standards for Antimicrobial Susceptibility Testing" \
  --edition "27th ed." --year 2017 --status superseded

python3 tools/guideline_kb/ingest_pdf_v1.py \
  --pdf ~/astai-local-kb/licensed/CLSI-M100-27ed-2017.pdf \
  --doc-id CLSI-M100 --title "Performance Standards for Antimicrobial Susceptibility Testing" \
  --edition "27th ed." --year 2017 --status superseded \
  --out ~/astai-local-kb/kb/guideline_kb_v1.sqlite \
  [--embed-url http://127.0.0.1:11711 --embed-model <model>]
```

`--edition` and `--year` are mandatory. The 27th edition (2017) is outdated, so
ingest it with `--status superseded`: every answer from it starts with the
outdated-edition warning. Add a newer edition later with `--append`. The tool
prints counts only, never document text. Without `--embed-url` the KB is
lexical-only (works; warning printed).

Check the result: table rows per page and `unresolved comments` should look
plausible. The parser was built against the synthetic layout; **the real M100
layout has not been parsed yet** (未確認).

## Start on the Mac

```
python3 deploy/local-knowledge-1214/kb-32gb_v1/kb_service_v1.py --self-test
python3 deploy/local-knowledge-1214/kb-32gb_v1/kb_service_v1.py \
  --db ~/astai-local-kb/kb/guideline_kb_v1.sqlite --log-file ~/astai-local-kb/logs/kb_v1.log
python3 deploy/local-knowledge-1214/gw-32gb-kb_v1/mg_gateway_kb_v1.py --enable-kb [...usual gateway options]
/bin/bash deploy/local-knowledge-1214/verify-32gb_v1/verify_omlx_kb_v1.sh --dry-run
```

See `deploy/local-knowledge-1214/README_v1.md`.

## DE settings (to add to `.env.digital-employee.example`)

Already added (commented out) to the .env.digital-employee.example file:

```
# --- Local knowledge (local-knowledge-1214), both OFF by default ---
SNOMED_LOOKUP_ENABLED=false
SNOMED_DB_PATH=
LOCAL_KB_ENABLED=false
LOCAL_KB_MODE=remote
LOCAL_KB_URL=
# key FILE path; empty = reuse LOCAL_LLM_API_KEY_FILE
LOCAL_KB_KEY_FILE=
LOCAL_KB_DB_PATH=
LOCAL_KB_TOP_K=4
LOCAL_KB_TIMEOUT_SECONDS=20
# "DOC-ID:edition,..." forced superseded
LOCAL_KB_SUPERSEDED=
# LOCAL_KB_MODE=local only
LOCAL_KB_EMBED_URL=
LOCAL_KB_EMBED_MODEL=
LOCAL_KB_RERANK_MODEL=
```

## Retention (7 days)

Owner decision (家鑫, 2026-12-14): conversation content that quotes licensed
local-guideline text is kept **7 days** only. After that the DE replaces the
quoted card with a placeholder (zh-TW + English) and keeps only the lead line
and the citation metadata (document, edition, year, table, pages), so later
turns of the same conversation and the citation check keep working. The purge
runs in its own thread every `LOCAL_KB_PURGE_INTERVAL_MINUTES` (default 60),
also when `LOCAL_KB_ENABLED=false` or `ENABLE_SCHEDULER=false`; audit tables
are never changed (one counts-only `LOCAL_KB_RETENTION_PURGE` row is appended
per run that purged something). Manual run:
`python -m app.maintenance.kb_retention --dry-run`. SNOMED CT cards are not
purged (recommendation). Details, what is kept, and the residual risks
(backups, WAL, replicas, logs outside the service, browser tabs):
[local_kb_retention_1214_v1.md](local_kb_retention_1214_v1.md).

```
LOCAL_KB_CONTENT_RETENTION_DAYS=7      # 1-3650, whole days
LOCAL_KB_PURGE_INTERVAL_MINUTES=60     # >= 5
LOCAL_KB_PURGE_ENABLED=true            # false = content is NOT purged (logged as a warning at start-up)
```

## Rollback

Set `SNOMED_LOOKUP_ENABLED=false` and/or `LOCAL_KB_ENABLED=false` and restart
the DE. On the Mac, start the gateway without `--enable-kb` (routes answer 404)
and stop the KB service. No schema or data migration is involved.

## Known limitations

- Guideline search is tuned for English queries (the documents are English);
  zh-TW queries work only through words that also occur in the document.
- The citation check removes guideline citations that were not returned; it
  does not verify the document name beyond the CLSI/EUCAST/M100 patterns.
- One lookup per turn.
- Real M100 table layout, embedding/rerank models on oMLX and Mac-side latency
  are not verified (no access to the Mac or the document in this work).
