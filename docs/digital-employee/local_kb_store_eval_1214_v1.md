# Local guideline KB — vector store choice (local-knowledge-1214, v1)

Decision: **one SQLite file** holding chunks, an FTS5 index and embeddings as
float32 BLOBs, searched by **brute-force cosine in pure Python**. `sqlite-vec`
can be switched on (`KB_USE_SQLITE_VEC=1`) where the package is installed;
Qdrant is not used.

## Why this question is small

The KB holds a handful of licensed documents (first: CLSI M100, 27th ed., 2017).
Expected chunk count per document: a few hundred to a few thousand table rows
and prose chunks — **estimate, 未確認** until the real PDF is ingested on the
32GB Mac (`ingest_pdf_v1.py` prints the counts). The synthetic fixture gives
10 table rows + prose chunks for 6 pages, which says nothing about the real size.

## Options

| | BLOB + brute force (chosen) | sqlite-vec | Qdrant (local) |
|---|---|---|---|
| Extra dependency | none (stdlib `sqlite3`) | `sqlite-vec` loadable extension | separate server process or `qdrant-client` local mode |
| Files | one SQLite file | same file | separate storage directory |
| Copy / backup / delete | one file | one file | directory + service |
| Lexical search | FTS5 in the same DB | FTS5 in the same DB | needs a second store (or sparse vectors) |
| Exact vs approximate | exact | exact (`vec_distance_cosine` scan) | HNSW approximate by default |
| Scale where it starts to hurt | see measurements below | not measured here (package not installed in this container) | not measured |
| Attack surface on the Mac | none beyond the KB service | native extension loaded into the process | another listening service to keep on loopback |

Qdrant brings value at a scale (hundreds of thousands of vectors and more —
**未確認**, not measured here) that this KB will not reach, and it would be one
more process holding licensed text that must be kept on loopback and backed up.

## Measurements (this dev container only)

Source: `python3 tools/guideline_kb/bench_store_v1.py --n 5000,20000 --dim 1024 --queries 3`,
run on 2026-12-14 in the Linux dev container (Python 3.13.5, SQLite 3.46.1),
synthetic random vectors and random token text. **Not measured on the 32GB Mac**;
re-run the same command there before quoting these numbers.

| chunks | dim | DB size | build | vector query median / max | BM25 query median | max RSS |
|---|---|---|---|---|---|---|
| 5,000 | 1024 | 28.7 MB | 2.6 s | 119 ms / 165 ms | 2.1 ms | 67 MB |
| 20,000 | 1024 | 115.2 MB | 11.0 s | 551 ms / 766 ms | 11.0 ms | 67 MB |

Reading: query time grows linearly with chunk count (pure-Python scan). At the
expected size (a few thousand chunks, estimate) a query costs well under a
second, small against the 20 s tool budget (`LOCAL_KB_TIMEOUT_SECONDS`). The
embedding call for the query itself (oMLX `/v1/embeddings` through the gateway)
is not included and was not measured (no live calls in this work) — **未確認**.

`sqlite_vec` / `numpy` are not installed in this container, so their speed-up
was not measured. `bench_store_v1.py --sqlite-vec` reports it where installed.

## When to revisit

- More than ~20k chunks, or a vector query above ~1 s on the Mac → turn on
  `KB_USE_SQLITE_VEC=1` (no schema change; same BLOB column).
- Many documents or many concurrent users → re-evaluate Qdrant then.
