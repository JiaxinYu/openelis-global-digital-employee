# Digital MT — retention of quoted reference text, v2: SNOMED CT text (retention-v2-1214)

**Owner decision (家鑫, 2026-12-14):** SNOMED CT description text (terms, fully
specified names, synonyms, definitions) shown in stored answers is kept
**30 days**, then purged. Concept identifiers stay.

This extends v1 (`local_kb_retention_1214_v1.md`: licensed local-guideline
text, 7 days). Everything in v1 is still valid unless this page says
otherwise. DB-backup retention is a separate page:
`db_backup_retention_1214_v1.md`.

Code: `services/digital-employee/app/maintenance/kb_retention.py` (SNOMED
section, `purge_all`, `run_all`), `app/llm/snomed_lookup.py`
(`card_location`), `app/api/orchestrator.py` (stores the card location).
Tests (synthetic data only): `tests/digital-employee/unit/test_snomed_retention_1214.py`,
`tests/guardrails/test_retention_v2_flow_1214.py`.

## Settings

| Variable | Default | Rule |
|---|---|---|
| `SNOMED_CONTENT_RETENTION_DAYS` | `30` | whole days, 1–3650; `0`, negative, `abc`, `7.5`, `true` refuse start-up (same validator as `LOCAL_KB_CONTENT_RETENTION_DAYS`) |
| `LOCAL_KB_PURGE_ENABLED` / `LOCAL_KB_PURGE_INTERVAL_MINUTES` | `true` / `60` | shared: one purger thread, one run guard (process lock + PostgreSQL advisory lock), both sources per run |

The purge runs whatever `SNOMED_LOOKUP_ENABLED`, `LOCAL_KB_ENABLED` and
`ENABLE_SCHEDULER` say. The compose files pass `LOCAL_KB_CONTENT_RETENTION_DAYS`,
`SNOMED_CONTENT_RETENTION_DAYS` and `DB_BACKUP_RETENTION_DAYS` to the DE api
container (before v2 they were read only if set inside the container).

Add to `.env.digital-employee.example` (not edited by this change — that file
could not be opened in the work session):

```
# retention v2 1214: SNOMED CT description text in stored answers is kept N days, then replaced by a placeholder + concept ids
# SNOMED_CONTENT_RETENTION_DAYS=30           # 1-3650
```

## Where the card is (going forward)

The orchestrator assembles a reply as `lead(s)` + `\n\n` + literature card +
`\n\n` + **terminology card** + `\n\n` + guideline card (the guideline card is
always last; its `lead_chars` = everything before it, so it includes the
terminology card). From v2 the orchestrator also stores, in
`structured_payload.terminology`:

| Key | Meaning |
|---|---|
| `card_start` | Python string offset of the card in the stored `content` |
| `card_chars` | length of the card |
| `card_sha256` | first 16 hex of SHA-256 over the card text (identifies the span; reveals nothing) |

Only cards appended **after** the terminology card (the guideline card) come
later in the text, so these offsets are stable when both cards are present.

## What the purge does

Selection: assistant rows whose `structured_payload` has a `terminology` object,
`created_at` strictly older than `now − N days` (UTC), not yet `purged`.

Locating the card in `content` (first that works):

1. **recorded** — `card_start` / `card_chars` and the hash of that span matches
   `card_sha256`;
2. **located** — rows stored before v2 (or a span moved by an earlier rewrite):
   the card's own deterministic markers — exactly one `1. **SCTID <first id>** · `
   at the start of a paragraph, every item marker `<i>. **SCTID <id>**` in
   order, ending with the fixed footer line (`SNOMED CT <release>. Terms are
   quoted from …` / `…並非針對特定病人的醫療建議。`);
3. **payload_only** — there is no card in `content` and none of the row's
   description strings occurs in it (e.g. the reply was replaced by a guard):
   only the payload is reduced;
4. otherwise the row is **not changed** and counted as `skipped_unlocatable`
   (shown in the CLI output, the log line and the audit row): never left
   silently with text, and never other text removed. Operator follow-up: look at
   the count; such rows are not expected from any released build.

Rewrite of one row:

* `content`: the card span → fixed bilingual placeholder + the concept ids:

  ```
  ［術語說明文字已移除］依本系統的保存規定，引用的術語說明文字只保留 30 天，現已自動移除，下方只保留概念代碼。如需再次查看，請重新提問。
  [Terminology text removed] Quoted terminology descriptions are kept for 30 days only and have been removed automatically; only the concept identifiers are listed below. To see them again, ask the question again.
  概念代碼 / Concept IDs:
  - SCTID <id>
  …
  ```

  Text outside the card is **never** touched: the lead line (it echoes the
  user's own sanitised query), the literature card, the guideline card and its
  placeholder. Deliberately no fragment scrub outside the card (unlike v1):
  SNOMED terms are common clinical words ("Staphylococcus aureus") that
  legitimately appear in a guideline card or in the user's question, and
  scrubbing them there would delete other text.
* `structured_payload.terminology` → kept: `status`, `query` (the user's own
  sanitised words), `query_status`, `count`, `release`, `trust` (+ `edition`,
  `module_id`, `effective_time` if present); per item `sctid`, `relation`,
  `related_total`, `synonym_count`, (`definition_status`, `module_id`,
  `effective_time` if present) and `related[*].sctid` (+ `depth`).
  Dropped: `fsn`, `term_en`, `term_zh`, `matched_term`, `synonyms`,
  `definition`, `semantic_tag` (the FSN's tag is part of the FSN text),
  `related[*].term` / `term_zh`. Added: `purged=true`, `purged_at`,
  `retention_days`, `purge_method` (`recorded` / `located` / `payload_only`),
  `card_start` / `card_chars` of the placeholder.
* `structured_payload.guideline.lead_chars` is shifted by the length change
  (the guideline card follows the terminology card), so the v1 guideline purge
  and `_history_text` keep working in either order. Other payload keys are
  copied unchanged.

Still working after the purge: `snomed_lookup.history_codes()` (reads
`items[*].sctid` / `related[*].sctid`) → a later reply may still cite those
codes, invented codes are still removed; the conversation read / export
endpoint shows the placeholder.

Both cards in one message: each source is purged on its own schedule
(guideline after 7 days, terminology after 30 days); the order does not matter
(tested both ways).

Properties (same as v1): idempotent (`purged=true` rows are never rewritten),
keyset-paginated batches with one commit per batch, strictly older, dry-run,
counts only in output / logs / audit, no audit table is ever changed.

## Audit

One appended `LOCAL_KB_RETENTION_PURGE` row per non-empty real run of the
purger / CLI, counts per source:

```json
{"only": "all",
 "guideline": {"retention_days": 7, "cutoff_epoch": 0, "scanned": 0, "purged": 0, "already_purged": 0, "skipped": 0, "by_kind": {}, "batches": 0},
 "snomed": {"retention_days": 30, "cutoff_epoch": 0, "scanned": 0, "purged": 0, "already_purged": 0, "skipped": 0, "skipped_unlocatable": 0,
            "by_method": {}, "batches": 0}}
```

(`purge_expired()` called directly keeps the v1 row shape — guideline counts
at the top level.)

## CLI

```
python -m app.maintenance.kb_retention [--only guideline|snomed|all] [--dry-run] [--days N] [--snomed-days N] [--batch N] [--json]
```

* `--only` default `all`; `--days` = guideline only, `--snomed-days` = SNOMED
  only (using one with the other source alone is refused, exit 2).
* `--json`: `{"only", "dry_run", "audit_written", "guideline": {…}|null,
  "snomed": {…}|null}`; when the guideline source ran its counts are also
  mirrored at the top level (v1 output shape kept for existing callers).
* Exit 0 ok / 2 bad arguments / 1 error. Inside the container (operator; not
  run in this work session):

```
docker exec <de-api-container> python -m app.maintenance.kb_retention --only snomed --dry-run
```

## Logs

The DE log lines of `app.llm.local_kb`, `app.llm.snomed_lookup`,
`app.maintenance.kb_retention` and the orchestrator carry status words, counts
and exception class names only — never snippet, card or description text
(checked by grep of every `logger.*` call in those modules for this change).
Residual: `logger.exception(...)` in the orchestrator prints a Python
traceback (exception type, message, stack); none of the guarded code paths
puts content into an exception message, but this is not enforced by a test.

## Residual risks

Everything in v1 "Residual risks" applies to SNOMED text as well (backups —
now rotated, see `db_backup_retention_1214_v1.md` — WAL, `VACUUM`, rendered
browser tabs, earlier exports, purge interval delay). In addition:

* `skipped_unlocatable` rows keep their text until an operator looks at them.
* The user's own question (and the conversation title) may contain a term; it
  is the user's text and is kept.
