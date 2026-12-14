# SNOMED CT RF2 ingest and lookup (local-knowledge 1214, v1)

The Digital MT tool `lookup_snomed` answers terminology questions ("what is the
code for ...", "what are the parents of concept ...") from a **read-only SQLite
database built locally from the RF2 release files**. It never answers codes from
the model's memory: if the database is missing, the tool says the terminology DB
is not available and gives no codes.

| Piece | Path |
| --- | --- |
| Ingest tool (stdlib, Python >= 3.9) | `tools/snomed/ingest_rf2_v1.py` |
| Synthetic fixture generator | `tools/snomed/make_synthetic_rf2_v1.py` |
| Synthetic fixture (entirely invented) | `tests/fixtures/snomed/synthetic_rf2_v1/` |
| Lookup module | `services/digital-employee/app/llm/snomed_lookup.py` |
| Tests | `tests/digital-employee/unit/test_snomed_lookup_1214.py` |
| Settings | `SNOMED_LOOKUP_ENABLED` (default `false`), `SNOMED_DB_PATH` |

## 1. Expected folder layout of the real release

The Taiwan MOHW (衛福部) national RF2 release will be supplied later by the
owner. The exact folder and file names it uses are **未確認** (not yet seen); the
ingest only relies on the standard RF2 layout below and finds the files by glob,
searching recursively for every directory named `Snapshot`.

```
SnomedCT_<...>_TW<...>/                       e.g. SnomedCT_..._TW_PRODUCTION_<YYYYMMDD>T<hhmmss>Z
  Snapshot/
    Terminology/
      sct2_Concept_Snapshot*_*.txt
      sct2_Description_Snapshot*-<lang>_*.txt     every language file (en, zh-TW, ...)
      sct2_TextDefinition_Snapshot*-<lang>_*.txt  optional
      sct2_Relationship_Snapshot*_*.txt           inferred IS-A is read from this file
      sct2_StatedRelationship_Snapshot*_*.txt     ignored
    Refset/
      Language/
        der2_cRefset_LanguageSnapshot*-<lang>_*.txt
  Full/ Delta/                                    ignored (only Snapshot is read)
```

If the national release is an **extension** that has to be combined with the
International Edition, give both folders (`--rf2` twice). When the same
component id appears in both, the row with the later `effectiveTime` wins, so an
extension can inactivate an International row. Only active rows are kept after
that.

```
/data/snomed/rf2/SnomedCT_InternationalRF2_PRODUCTION_<date>T120000Z/Snapshot/...
/data/snomed/rf2/SnomedCT_<TW extension>_PRODUCTION_<date>T120000Z/Snapshot/...
```

What the ingest does with the files:

- Keeps only active concepts; active descriptions of active concepts; active
  IS-A relationships (`typeId 116680003`) between active concepts; and active
  language refset members.
- Description types: FSN `900000000000003001` becomes `fsn`, synonym
  `900000000000013009` becomes `synonym`, and text definitions become
  `definition`.
- Language: the tag in the file name (`-zh-TW_`) is used when it matches the
  row's `languageCode` (`zh`). This gives `en` and `zh-TW`.
- Acceptability: for each description, `preferred_in` holds a JSON object
  `{refsetId: "P" | "A"}` (preferred `900000000000548007` / acceptable
  `900000000000549004`). It also sets the flags `is_preferred_any` and
  `is_acceptable_any`.
- Every SCTID it reads is checked: digits only, 6 to 18 long, no leading zero,
  a Verhoeff check digit, and a partition that matches the file (concept 00/10,
  description 01/11, relationship 02/12). A row with a bad id is skipped and
  counted (warning on stderr, `invalid_id` per file in the summary).
- Ancestors come from a depth-capped **recursive CTE** over `isa(child, parent)`.
  There is no closure table, which keeps the file smaller and the build simpler.

Output tables: `concept`, `description`, `isa`, `meta`, plus two full-text
indexes:

- `term_fts`: FTS5 with `unicode61 remove_diacritics 2`.
- `term_fts_tri`: FTS5 with `trigram`, for zh-TW substring search. Trigram needs
  at least 3 characters, so 1-2 character CJK queries fall back to an escaped
  `LIKE` on `description.term`.

`meta` holds the release folder names (basename only), effective times, module
ids, languages, counts, the build time (UTC) and `schema_version`.

## 2. Ingest commands

Always run a dry run first: it scans and counts and writes nothing. Output files
carry a version suffix and are never overwritten. The DB is built in a temp file
next to `--out`, renamed at the end, and removed on failure.

```bash
# 0. (once) the synthetic fixture -- already committed; regenerate only into a NEW folder
python3 tools/snomed/make_synthetic_rf2_v1.py --out /tmp/snomed_synth_v1

# 1. dry run: file discovery, header check, row / active / inactive / invalid-id counts (JSON on stdout)
python3 tools/snomed/ingest_rf2_v1.py --rf2 /data/snomed/rf2/SnomedCT_<TW release folder> --dry-run

# 2. smoke build: first 1000 rows of every file
python3 tools/snomed/ingest_rf2_v1.py --rf2 /data/snomed/rf2/SnomedCT_<TW release folder> \
    --out /data/snomed/smoke_snomed_tw_<effectiveTime>_v1.sqlite --limit 1000

# 3a. real build, national release alone
python3 tools/snomed/ingest_rf2_v1.py --rf2 /data/snomed/rf2/SnomedCT_<TW release folder> \
    --out /data/snomed/snomed_tw_<effectiveTime>_v1.sqlite

# 3b. real build, International + TW extension
python3 tools/snomed/ingest_rf2_v1.py \
    --rf2 /data/snomed/rf2/SnomedCT_InternationalRF2_PRODUCTION_<date>T120000Z \
    --rf2 /data/snomed/rf2/SnomedCT_<TW extension folder> \
    --out /data/snomed/snomed_tw_<effectiveTime>_v1.sqlite

# 4. make it read-only and point the service at it
chmod 0444 /data/snomed/snomed_tw_<effectiveTime>_v1.sqlite
#    SNOMED_DB_PATH=/data/snomed/snomed_tw_<effectiveTime>_v1.sqlite
#    SNOMED_LOOKUP_ENABLED=true
```

Exit codes: `0` ok, `2` refused or failed (existing `--out`, missing folder, no
`Snapshot`, unexpected header). Progress goes to stderr and the summary JSON to
stdout.

A new release goes into a new file
(`snomed_tw_<newEffectiveTime>_v1.sqlite`). Switch `SNOMED_DB_PATH` to it and
restart. The service caches the open DB per (path, mtime, size).

### Expected runtime and size: ESTIMATES only (未確認)

None of these numbers have been measured on a real release. The only measured
run is the synthetic fixture (28 concepts, about 0.02 s, about 120 KB).

| Input | Rough runtime | Rough DB size |
| --- | --- | --- |
| International Edition only (about 370k concepts, 1.6M descriptions — 未確認) | 3-10 min | 1-2 GB (trigram index is the largest part) |
| International + TW extension | slightly more | slightly more |

Memory stays low (rows are streamed and inserted in batches of 5000). Disk
needs about 2-3 times the final size during the build (staging tables and
VACUUM). Check the free space next to `--out`.

## 3. Lookup API (`app/llm/snomed_lookup.py`)

```python
verhoeff_check(digits: str) -> bool
valid_sctid(s) -> bool            # digits, 6..18, no leading 0, partition 00/01/02/10/11/12, Verhoeff
concept_sctid(s) -> bool          # valid_sctid and partition 00 / 10

class SnomedUnavailable(Exception)              # .code: missing | unreadable | bad_schema | query_failed | not_configured
class SnomedDB(path):                           # file:<quoted path>?mode=ro&immutable=1, check_same_thread=False
    meta() -> dict
    search(text, lang=None, limit=5, semantic_tag=None) -> [{sctid, fsn, semantic_tag, term_en, term_zh, matched_term, lang}]
    get(sctid, max_synonyms=10, max_children=25) -> dict | None
        # {sctid, fsn, semantic_tag, term_en, term_zh, effective_time, module_id, definition_status,
        #  synonyms[{term, lang}], synonym_count, definition, parents[{sctid, term, term_zh}], children[...], children_count}
    ancestors(sctid, max_depth=8, max_count=40) -> [{sctid, term, term_zh, depth}]
    is_a(a, b) -> bool                          # a == b or b is an ancestor of a
open_db(path) -> SnomedDB                       # cached per (path, mtime, size)

run(settings, args, known_identifiers=()) -> SnomedOutcome      # synchronous, never raises
disabled_message(zh) -> str
render(outcome, zh) -> (lead, card)
strip_unverified_codes(text, allowed_sctids, zh=False) -> (text, n_removed)
history_codes(rows) -> [sctid, ...]             # structured_payload["terminology"]["items"][*].sctid / .related[*].sctid
```

`SnomedOutcome.status` is one of `ok`, `empty`, `rejected`, `unavailable`,
`invalid_code` or `disabled`.

- `public_items()` returns, per concept: `{sctid, fsn, semantic_tag, term_en,
  term_zh, matched_term, synonyms[{term, lang}], definition, relation,
  related[{sctid, term, term_zh[, depth]}], related_total}`.
- `audit_summary()` has the sanitised query only, never the raw model query.

Search rules:

- A free-text query goes through `lit_search.sanitize_query`, so identifiers are
  stripped and a query that is mostly identifiers is refused.
- A digits-only query that is a valid concept SCTID is treated as `sctid`.
- `relation` (`parents`, `children`, `ancestors`) applies to code lookups only.
- Search returns the top 5 concepts.
- Every DB term is cleaned with `clean_text` and checked with
  `is_injection(use_classifier=False)`. A flagged term is replaced by the
  placeholder.
- The full-text query is built from letter/digit tokens, each quoted as an FTS
  phrase and joined with AND (then a prefix AND, then OR). Raw user text never
  reaches `MATCH`, and SQL always uses parameters.

## 4. Licence and data handling

- SNOMED CT is licensed. Using the International Edition and a national release
  needs an **SNOMED CT Affiliate Licence** (in Taiwan through the national release
  centre / MOHW; the exact terms are 未確認 and are for the owner to confirm).
- The RF2 release files and the built `.sqlite` stay **inside the deployment**:
  they are never committed to git, never copied into images that leave the site,
  and never sent off-site, including to any LLM provider. The lookup runs
  entirely locally, and only the rendered answer card (a few terms and codes)
  reaches the user.
- `tests/fixtures/snomed/synthetic_rf2_v1/` is **entirely invented**. Its ids are
  made up (with valid Verhoeff check digits), its terms are "Synthetic ..." /
  「合成...」, and its extension namespace `9990017` is invented and not checked
  against the namespace registry. Only RF2 *metadata* constants (description
  types, acceptability, IS-A, core module, en-US language refset id) are reused
  so the files have the real shape. The synthetic ids are well-formed numbers,
  so it is 未確認 whether any of them happens to be an id in a real release. The
  tests never depend on that.

## 5. Rollback

Set `SNOMED_LOOKUP_ENABLED=false` (the default) and restart. The tool is then not
advertised to the model, and a model-produced call is refused with "Terminology
lookup is not available on this system." / 「本系統目前未開放術語查詢。」. The
DB file can stay where it is, or be removed. Nothing else depends on it.
