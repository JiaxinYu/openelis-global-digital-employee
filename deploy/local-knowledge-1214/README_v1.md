# deploy/local-knowledge-1214 (v1) — 32GB Mac side of the local guideline KB

Nothing here has been run on a Mac yet. Design and DE settings:
`docs/digital-employee/local_knowledge_1214_v1.md`.

| Folder | What | Listens |
|---|---|---|
| `kb-32gb_v1/kb_service_v1.py` | KB service: read-only SQLite, `POST /v1/kb/search`, `GET /v1/kb/meta`, body ≤16 KB, query ≤300 chars | 127.0.0.1:11713 only (refuses anything else) |
| `gw-32gb-kb_v1/mg_gateway_kb_v1.py` | copy of the v1 gateway with opt-in `--enable-kb`, `--enable-embeddings`, `--enable-rerank` (off = 404); v1 is unchanged | tailnet IP:11712 (as v1) |
| `verify-32gb_v1/verify_omlx_kb_v1.sh` | checks oMLX embeddings/rerank, KB service, gateway routes; `--dry-run` prints the plan only | — |

Licensed files live only in `~/astai-local-kb/` (see the doc). Never copy the
PDF or the KB SQLite into this repository, a container, or another host.

## Order

1. `python3 kb-32gb_v1/kb_service_v1.py --self-test` (synthetic, no network)
2. Ingest the licensed PDF with `tools/guideline_kb/ingest_pdf_v1.py`
   (`--edition "27th ed." --year 2017 --status superseded`), first `--dry-run`.
3. Start the KB service on the built DB (`--log-file`; log has no query text).
4. Stop the running v1 gateway, start `mg_gateway_kb_v1.py --enable-kb` with
   the same key file and options (`--self-test` first).
5. `/bin/bash verify-32gb_v1/verify_omlx_kb_v1.sh --dry-run`, then without it.
   Exit codes: 0 OK, 1 WARN, 2 FAIL, 3 usage, 4 no usable python.
6. On the DE: `LOCAL_KB_ENABLED=true`, `LOCAL_KB_URL=<gateway base URL>`.

## Rollback

DE: `LOCAL_KB_ENABLED=false`. Mac: restart the v1 gateway (or v1-kb without
`--enable-kb`) and stop the KB service.
