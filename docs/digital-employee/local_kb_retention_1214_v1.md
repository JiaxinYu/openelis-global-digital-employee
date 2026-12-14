# Digital MT — retention of quoted local-guideline text (kb-retention-1214, v1)

**Owner decision (家鑫, 2026-12-14):** conversation content that carries text
quoted from a licensed local guideline (CLSI M100 via the local guideline KB,
`LOCAL_KB_ENABLED`) is kept **7 days** only.

Code: `services/digital-employee/app/maintenance/kb_retention.py`.
Tests: `tests/digital-employee/unit/test_local_kb_retention_1214.py`,
`tests/guardrails/test_local_kb_retention_flow_1214.py` (synthetic data only).

## Settings

| Variable | Default | Rule |
|---|---|---|
| `LOCAL_KB_CONTENT_RETENTION_DAYS` | `7` | whole days, 1–3650; `0`, negative, `abc`, `7.5` refuse start-up (validation error) |
| `LOCAL_KB_PURGE_INTERVAL_MINUTES` | `60` | 5–10080 |
| `LOCAL_KB_PURGE_ENABLED` | `true` | `false` = nothing is purged (a WARNING is logged at start-up) |

The purge does **not** depend on `LOCAL_KB_ENABLED` (content stored while the
tool was on must still expire after it is switched off) nor on
`ENABLE_SCHEDULER` (the report scheduler). `AUDIT_RETENTION_YEARS` (floor 6) is
unrelated and unchanged.

Add to `.env.digital-employee.example` (not edited by this change — reading
that file was not permitted in the work session; 未確認 whether it already lists them):

```
# --- kb-retention-1214: quoted local-guideline text in conversations ---
LOCAL_KB_CONTENT_RETENTION_DAYS=7
LOCAL_KB_PURGE_INTERVAL_MINUTES=60
LOCAL_KB_PURGE_ENABLED=true
```

## What is stored where

| Place | Guideline text? | Handling |
|---|---|---|
| `agent_meta.messages.content` (assistant) | yes: lead line + quoted card (rows, comments, prose snippets) | **purged** after N days |
| `agent_meta.messages.structured_payload.guideline` | yes: `items[*]` snippet / comments / zone / mic / disk_content / agent / organism_group / drug_class | **purged** to metadata |
| other keys of the same payload (`links`, `form_fill_plan`, `pending_action`, `analytics`, `entity_check`) | not by design (the model never sees the card: no second model turn, history omits it) | defensively scrubbed: any quoted passage ≥ 16 characters found there is replaced by `[removed]` |
| `structured_payload.terminology` (SNOMED CT) | SNOMED descriptions, not CLSI text | **kept** (see SNOMED below) |
| `structured_payload.literature` | public bibliographic data | kept |
| `agent_meta.messages` (user) | the user's own question | kept (if a user pastes document text into a question, that is not detected — residual risk) |
| `agent_meta.conversations.title` | first 80 characters of the user's first question | kept |
| `agent_meta.audit_logs` `LOCAL_KB_SEARCH` | sanitised query, counts, edition ids, retrieval status — **no document text** | never changed (see Audit) |
| `agent_meta.guard_event`, `feedback_event`, rating store, `oe_audit` | no guideline text (KB turns write none; checked by test) | never changed |
| `agent_meta.pending_actions` (HITL) | model-produced arguments only | not touched |
| service logs (`app.llm.local_kb`, orchestrator) | status words / exception type only | not touched |
| `/metrics` | counters only | — |
| frontend (DE widget) | no `localStorage` / `sessionStorage` copy of messages; it does not read `structured_payload.guideline` | an already rendered browser tab keeps showing the old text until reloaded |
| LLM provider | the card is never sent to the model (history keeps only the lead + `[quoted reference-document text omitted]`) | — |

## What the purge does

Selection: assistant rows whose `structured_payload` has a `guideline` object,
`created_at` **strictly older** than `now − N days` (UTC; naive SQLite values
are treated as UTC), not yet marked `purged`.

Rewrite of one row:

* `content` = `content[:guideline.lead_chars]` (the lead line(s) — this includes
  a literature / terminology card of the same turn, which precede the guideline
  card) + a blank line + the placeholder:

  ```
  ［授權參考文件引文已移除］依本系統的保存規定，引用自授權參考文件的內容只保留 7 天，現已自動移除，下方只保留出處。如需再次查看內容，請重新提問，系統會重新查詢。
  [Licensed reference text removed] Text quoted from licensed reference documents is kept for 7 days only and has been removed automatically; only the sources are listed below. To see the content again, ask the question again and it will be looked up again.
  出處 / Sources:
  - <citation 1>
  - ...
  ```
* `structured_payload.guideline` = `{status, query, query_status, count, items,
  superseded, editions, trust, lead_chars, purged: true, purged_at,
  retention_days}` with `items[*]` = `{doc_id, edition, year, status, kind,
  table_id, page_start, page_end, citation}`. `lead_chars` is recomputed for the
  new content.
* the other payload keys are copied (with the defensive scrub above). A **new**
  dict is assigned, so PostgreSQL JSONB always flushes it.

Kept on purpose (needed by later turns of the same conversation):
`orchestrator._history_text` (`content[:lead_chars]` + omitted marker) and
`local_kb.history_citations` (citation, table_id, page_start/page_end, edition)
— a follow-up answer citing the purged card is still accepted by the output-side
citation check; an invented citation is still removed (tested).

Not purged / skipped: guideline results without quoted text (empty, rejected,
unavailable, blocked), rows younger than N days, everything else.

Engine properties: idempotent (`purged: true` rows are counted as
`already_purged` and never rewritten), keyset pagination over
`(created_at, id)`, one commit per batch (`--batch`, default 200; a failing
batch rolls back alone), dialect-neutral SQL (a textual
`CAST(structured_payload AS VARCHAR) LIKE '%"guideline"%'` prefilter works on
SQLite and PostgreSQL; the decision is made in Python). Results, logs and the
audit row contain counts only.

Scheduling: `RetentionPurger` (own daemon thread, started/stopped in the FastAPI
lifespan of `app/main.py`): first run ~30 s after start, then every
`LOCAL_KB_PURGE_INTERVAL_MINUTES`. A failed run is logged with the exception
**type** only (SQL errors can carry row values) and counted
(`local_kb_purge_errors_total`); the thread keeps going. Several workers /
replicas: one run per process (lock) and, on PostgreSQL, one per database
(`pg_try_advisory_lock`, released after the run); a skipped run is counted
(`local_kb_purge_lock_skipped_total`) and retried next interval. Metrics:
`local_kb_purge_runs_total`, `local_kb_purged_total`.

## Audit interaction

* No audit row is ever updated or deleted. The module does not import the audit
  ORM model; tests capture every SQL statement of a purge and assert there is no
  `UPDATE`/`DELETE` on `audit_logs` / `guard_event`, that all earlier audit rows
  are byte-identical, and that the `guard_event` SHA-256 chain
  (`GuardStore.verify_chain`) and a reference SHA-256 chain over `audit_logs`
  verify unchanged before and after.
* Each real (non dry-run) run that purged ≥ 1 row **appends one** row via
  `record_audit_log`: `action_type=LOCAL_KB_RETENTION_PURGE`, `tier=0`,
  `user_id=login_name="system"`, `tool_name=kb_retention`,
  `input_summary={retention_days, cutoff_epoch, scanned, purged,
  already_purged, skipped, by_kind, batches}` — no text, no message ids. It is
  visible in the administrator audit view only (no user's SELF view), and passes
  the hide-model sanitisers.
* Going forward the `LOCAL_KB_SEARCH` summary stores the KB's `reason` and
  `retrieval` values only when they are short status tokens
  (`[A-Za-z0-9_.:-]{0,48}`); anything else is stored as `other:<12-hex SHA-256
  prefix>`. Before this change a (remote) KB could in principle have put free
  text there. This cannot break a hash chain: chains hash the row **as
  written**, old rows are never rewritten, and new rows are simply hashed with
  the new value. `oe_audit` is not written by guideline turns at all.
* The 6-year audit retention (`AUDIT_RETENTION_YEARS`, floor 6) is unchanged:
  audit rows never held the quoted text, so they do not conflict with the
  7-day rule.

## Manual run / CLI

```
python -m app.maintenance.kb_retention [--dry-run] [--days N] [--batch N] [--json]
```

Reads the settings from the environment like the app (same `DATABASE_URL`),
prints counts only. Exit code 0 ok / 2 bad arguments (`--days` < 1 or > 3650,
`--batch` out of 1–5000, unknown option) / 1 error (configuration, database,
another run holds the lock). Without `--dry-run` it really purges (and appends
the audit row). Inside the container (operator; not run in this work session):

```
docker exec openelisglobal-digital-employee python -m app.maintenance.kb_retention --dry-run
docker exec openelisglobal-digital-employee python -m app.maintenance.kb_retention --json
```

## SNOMED CT

> **Superseded (2026-12-14, owner decision):** SNOMED CT description text is now
> purged after `SNOMED_CONTENT_RETENTION_DAYS` (default 30) — see
> [`local_kb_retention_1214_v2.md`](local_kb_retention_1214_v2.md). DB backup
> retention: [`db_backup_retention_1214_v1.md`](db_backup_retention_1214_v1.md).
> The text below is the v1 recommendation, kept for the record.

Recommendation: **not purged by default** (SNOMED descriptions are distributed
to the member country for use in its systems; it is not the CLSI licence). An
optional `SNOMED_CONTENT_RETENTION_DAYS` was **not implemented**: the
terminology card has no stored offset in `content` (only the guideline card has
`lead_chars`), so removing its description text reliably needs an orchestrator
change (store `terminology.card_start/card_end`) first. When needed: add the
offsets, then reuse `plan_purge` keeping `items[*].sctid` and
`related[*].sctid` (what `snomed_lookup.history_codes` reads). A test asserts
the setting does not exist, so nobody assumes it is enforced.

## Residual risks (stated plainly)

* **Backups / dumps / WAL / replicas**: `pg_dump` files, base backups, WAL
  archives, streaming replicas, VM snapshots and the SQLite file of a dev
  setup keep the pre-purge text until **their own** rotation. The 7-day rule
  holds only if backup retention of the DE database is also ≤ 7 days or the
  backups are access-controlled accordingly (未確認: current backup policy).
* PostgreSQL keeps old row versions until `VACUUM` reclaims them (autovacuum;
  dead tuples are not readable through SQL but remain on disk for a while).
* Logs outside the service (reverse proxy bodies if body logging is on,
  container log drivers, debugging captures) are not covered.
* A browser tab that already rendered the answer shows it until reloaded; a
  user can copy or screenshot text at any time.
* The conversation read / export endpoint (`GET /internal/v1/conversations`)
  returns the purged form after the purge; anything exported before is outside
  the service.
* Up to `LOCAL_KB_PURGE_INTERVAL_MINUTES` (+ start-up delay, + downtime) past
  the 7 days before the purge runs; `LOCAL_KB_PURGE_ENABLED=false` disables it.
* A user who pastes document text into a question: that user message is kept.
* Messages stored by a pre-`lead_chars` build would only get the item scrub
  (no such build was released; the field exists since the first KB version).
