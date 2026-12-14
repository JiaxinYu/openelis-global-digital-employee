"""local-knowledge 1214: guideline knowledge base core - ONE SQLite file (chunks + FTS5/BM25 + float32 embeddings), hybrid search, edition policy, citations.

Pure stdlib, Python >= 3.9, NO imports from ``app`` - the same file is used by
  * tools/guideline_kb/ingest_pdf_v1.py   (builds / appends the KB on the 32GB Mac),
  * deploy/local-knowledge-1214/kb-32gb_v1/kb_service_v1.py   (the KB service on the 32GB Mac, behind the gateway),
  * app/llm/local_kb.py   (LOCAL_KB_MODE=local: dev / tests).
Store comparison and why plain BLOB + brute force: docs/digital-employee/local_kb_store_eval_1214_v1.md.

Search = reciprocal rank fusion (k=60) of
  1. BM25 over the chunk text / agent / caption (FTS5, unicode61 remove_diacritics 2),
  2. structured hits: table rows whose agent name occurs in the query (ordered by how many query words match the organism group / caption),
  3. cosine similarity of the query embedding (only when an embedder is configured AND the stored vectors were made by the same model),
then an optional rerank of the top 20 (Cohere / Jina style /v1/rerank).  A vector-only hit must reach MIN_VECTOR_ONLY_COSINE (no "nearest garbage").
Edition policy: per doc_id, the newest edition with status current; if a doc has only superseded editions, the newest superseded one; an explicit edition
filter wins.  ``superseded_overrides`` (KB_SUPERSEDED / LOCAL_KB_SUPERSEDED) can only ADD the superseded status (it never makes an edition current).
"""
from __future__ import annotations

import json
import math
import operator
import os
import re
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
from array import array
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

SCHEMA_VERSION = "1"
MAX_TOP_K = 8
MAX_QUERY_CHARS = 300
RRF_K = 60
CANDIDATES = 50
RERANK_POOL = 20
MIN_VECTOR_ONLY_COSINE = 0.5
SNIPPET_CHARS = 700
STATUSES = ("current", "superseded")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS docs (
  doc_key INTEGER PRIMARY KEY, doc_id TEXT NOT NULL, title TEXT NOT NULL, citation_name TEXT NOT NULL, edition TEXT NOT NULL, edition_norm TEXT NOT NULL,
  year INTEGER NOT NULL, status TEXT NOT NULL CHECK (status IN ('current','superseded')), source_name TEXT NOT NULL, pages INTEGER NOT NULL,
  ingested_at TEXT NOT NULL, stats_json TEXT NOT NULL DEFAULT '{}', UNIQUE (doc_id, edition_norm));
CREATE TABLE IF NOT EXISTS chunks (
  id INTEGER PRIMARY KEY, doc_key INTEGER NOT NULL REFERENCES docs(doc_key), kind TEXT NOT NULL, table_id TEXT, table_caption TEXT, organism_group TEXT,
  drug_class TEXT, agent TEXT, section TEXT, page_start INTEGER NOT NULL, page_end INTEGER NOT NULL, text TEXT NOT NULL, data_json TEXT NOT NULL DEFAULT '{}');
CREATE INDEX IF NOT EXISTS chunks_doc ON chunks(doc_key);
CREATE INDEX IF NOT EXISTS chunks_agent ON chunks(agent);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(text, agent, caption, tokenize = 'unicode61 remove_diacritics 2');
CREATE TABLE IF NOT EXISTS embeddings (chunk_id INTEGER PRIMARY KEY REFERENCES chunks(id), model TEXT NOT NULL, dim INTEGER NOT NULL, vec BLOB NOT NULL);
"""

_STOP = frozenset("""
a an the of and or for in on at to by with without from about into vs versus what which how is are was were be does do did can could should would will
please find show tell give list search look me my our this that these those value values breakpoint breakpoints cut off cutoff guideline guidelines
document documents table tables edition latest current new according say says said state states stated per using use
zone zones diameter diameters mic mics disk disks content mm ug mcg µg ml ug/ml µg/ml interpretive category categories criteria susceptible susceptibility
intermediate resistant sdd comment comments note notes test testing report group agent agents antimicrobial
""".split())
_TOKEN = re.compile(r"[A-Za-z0-9À-ɏ][A-Za-z0-9À-ɏ\-/.]*")


class KBError(Exception):
    """A safe, fixed message (never document text, never a path the caller did not give)."""


class EmbeddingUnavailable(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


# ====================================================================================================================== open / schema
def open_rw(path: str, create: bool) -> sqlite3.Connection:
    if create and os.path.exists(path):
        raise KBError("output exists; refusing to overwrite (use a new versioned path or --append)")
    if not create and not os.path.isfile(path):
        raise KBError("knowledge base file not found")
    conn = sqlite3.connect(path)
    conn.executescript(_SCHEMA)
    if create:
        set_meta(conn, "schema_version", SCHEMA_VERSION)
        set_meta(conn, "created_at", _utc())
    elif get_meta(conn).get("schema_version") != SCHEMA_VERSION:
        conn.close()
        raise KBError("knowledge base schema version mismatch")
    return conn


def open_ro(path: str) -> sqlite3.Connection:
    """Read-only (mode=ro; the file is never modified by a reader).  Raises KBError when missing / not a KB."""
    if not path or not os.path.isfile(path):
        raise KBError("knowledge base not available")
    uri = "file:%s?mode=ro" % urllib.parse.quote(os.path.abspath(path))
    try:
        conn = sqlite3.connect(uri, uri=True, check_same_thread=False)
        conn.execute("SELECT 1 FROM docs LIMIT 1").fetchall()
    except sqlite3.Error:
        raise KBError("knowledge base not available") from None
    return conn


def _utc() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def set_meta(conn: sqlite3.Connection, key: str, value: Any) -> None:
    conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", (key, value if isinstance(value, str) else json.dumps(value)))


def get_meta(conn: sqlite3.Connection) -> Dict[str, str]:
    return {k: v for k, v in conn.execute("SELECT key, value FROM meta")}


# ====================================================================================================================== editions
def normalize_edition(ed: Any) -> str:
    """'27th ed.' / '27' / 'Synthetic 27th ed.' / '27th Edition' -> '27'; a string without a number -> folded text."""
    s = str(ed or "").strip()
    m = re.search(r"(\d{1,3})(?:st|nd|rd|th)?\b", s, re.I)
    if m:
        return str(int(m.group(1)))
    return re.sub(r"\W+", "", s.casefold())[:40]


def citation_name(doc_id: str) -> str:
    return re.sub(r"[-_]+", " ", str(doc_id or "")).strip()


def parse_overrides(raw: Any) -> frozenset:
    """'CLSI-M100:27th ed., SYN-M100:27' -> {('CLSI-M100', '27'), ('SYN-M100', '27')}  (doc ids compared case-insensitively)."""
    out = set()
    for part in re.split(r"[,;\n]+", str(raw or "")):
        if ":" in part:
            d, e = part.split(":", 1)
            if d.strip() and e.strip():
                out.add((d.strip().casefold(), normalize_edition(e)))
    return frozenset(out)


def add_document(conn: sqlite3.Connection, doc_id: str, title: str, edition: str, year: int, status: str, source_name: str, pages: int,
                 name: Optional[str] = None) -> int:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._\-]{0,63}", doc_id or ""):
        raise KBError("doc-id must be 1-64 characters of letters, digits, '.', '_' or '-'")
    if not str(edition or "").strip():
        raise KBError("edition is mandatory")
    if not isinstance(year, int) or not 1900 <= year <= 2100:
        raise KBError("year is mandatory (1900-2100)")
    if status not in STATUSES:
        raise KBError("status must be current or superseded")
    norm = normalize_edition(edition)
    if conn.execute("SELECT 1 FROM docs WHERE doc_id = ? AND edition_norm = ?", (doc_id, norm)).fetchone():
        raise KBError("this doc-id / edition is already in the knowledge base")
    cur = conn.execute(
        "INSERT INTO docs(doc_id, title, citation_name, edition, edition_norm, year, status, source_name, pages, ingested_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (doc_id, str(title or doc_id)[:300], name or citation_name(doc_id), str(edition).strip()[:60], norm, year, status, os.path.basename(source_name or "")[:200],
         int(pages), _utc()))
    return int(cur.lastrowid)


def add_chunk(conn: sqlite3.Connection, doc_key: int, ch: Dict[str, Any]) -> int:
    data = ch.get("data") or {}
    cur = conn.execute(
        "INSERT INTO chunks(doc_key, kind, table_id, table_caption, organism_group, drug_class, agent, section, page_start, page_end, text, data_json) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (doc_key, ch["kind"], ch.get("table_id"), ch.get("table_caption"), ch.get("organism_group"), ch.get("drug_class"), ch.get("agent"), ch.get("section"),
         int(ch["page_start"]), int(ch.get("page_end") or ch["page_start"]), ch["text"], json.dumps(data, ensure_ascii=False, sort_keys=True)))
    cid = int(cur.lastrowid)
    conn.execute("INSERT INTO chunks_fts(rowid, text, agent, caption) VALUES (?,?,?,?)",
                 (cid, ch["text"], ch.get("agent") or "", " ".join(x for x in (ch.get("table_caption"), ch.get("organism_group"), ch.get("drug_class")) if x)))
    return cid


# ====================================================================================================================== vectors
def vec_to_blob(vec: Sequence[float]) -> bytes:
    return array("f", [float(x) for x in vec]).tobytes()


def blob_to_vec(blob: bytes) -> array:
    a = array("f")
    a.frombytes(blob)
    return a


def _norm(v: Sequence[float]) -> float:
    return math.sqrt(sum(x * x for x in v)) or 1.0


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    return sum(x * y for x, y in zip(a, b)) / (_norm(a) * _norm(b))


def unit(v: Sequence[float]) -> List[float]:
    n = _norm(v)
    return [float(x) / n for x in v]


def store_embeddings(conn: sqlite3.Connection, chunk_ids: Sequence[int], vecs: Sequence[Sequence[float]], model: str) -> None:
    """Vectors are stored unit-normalised (float32), so a cosine at query time is one dot product."""
    for cid, v in zip(chunk_ids, vecs):
        conn.execute("INSERT OR REPLACE INTO embeddings(chunk_id, model, dim, vec) VALUES (?,?,?,?)", (int(cid), model, len(v), vec_to_blob(unit(v))))


def embedding_model(conn: sqlite3.Connection, doc_keys: Sequence[int]) -> Tuple[str, int]:
    """(model, dim) of the stored vectors of these docs ('' when none or mixed)."""
    if not doc_keys:
        return "", 0
    q = "SELECT DISTINCT e.model, e.dim FROM embeddings e JOIN chunks c ON c.id = e.chunk_id WHERE c.doc_key IN (%s)" % ",".join("?" * len(doc_keys))
    rows = conn.execute(q, list(doc_keys)).fetchall()
    return (rows[0][0], int(rows[0][1])) if len(rows) == 1 else ("", 0)


# ====================================================================================================================== HTTP clients (stdlib; environment proxies ignored)
def _base(url: str) -> str:
    u = str(url or "").strip().rstrip("/")
    if not re.match(r"^https?://", u, re.I):
        raise EmbeddingUnavailable("disabled")
    return u[:-3] if u.endswith("/v1") else u


def _post_json(url: str, body: Dict[str, Any], key: str, timeout: float) -> Any:
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST", headers={"Content-Type": "application/json", "Accept": "application/json"})
    if key:
        req.add_header("Authorization", "Bearer " + key)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=timeout) as r:
            raw = r.read(8_000_000)
    except urllib.error.HTTPError as e:
        raise EmbeddingUnavailable("http_%d" % e.code) from None
    except Exception as e:  # noqa: BLE001 - timeout / connection: class name only
        raise EmbeddingUnavailable("timeout" if "timeout" in type(e).__name__.lower() else "connection_error") from None
    try:
        return json.loads(raw.decode("utf-8"))
    except ValueError:
        raise EmbeddingUnavailable("bad_response") from None


class HttpEmbedder:
    """POST {base}/v1/embeddings {model, input:[...]} -> data[i].embedding.  Any failure -> EmbeddingUnavailable (the caller falls back to lexical)."""

    def __init__(self, base_url: str, model: str, key: str = "", timeout: float = 10.0) -> None:
        self.url = _base(base_url) + "/v1/embeddings"
        self.model, self._key, self.timeout = model, key, timeout

    def __repr__(self) -> str:
        return "HttpEmbedder(model=%r)" % self.model

    def __call__(self, texts: Sequence[str]) -> List[List[float]]:
        j = _post_json(self.url, {"model": self.model, "input": list(texts)}, self._key, self.timeout)
        data = j.get("data") if isinstance(j, dict) else None
        if not isinstance(data, list) or len(data) != len(texts):
            raise EmbeddingUnavailable("bad_response")
        out: List[List[float]] = [[] for _ in texts]
        for i, d in enumerate(data):
            idx = d.get("index", i) if isinstance(d, dict) else i
            emb = d.get("embedding") if isinstance(d, dict) else None
            if not isinstance(idx, int) or not 0 <= idx < len(texts) or not isinstance(emb, list) or not emb or not all(isinstance(x, (int, float)) for x in emb):
                raise EmbeddingUnavailable("bad_response")
            out[idx] = [float(x) for x in emb]
        if len({len(v) for v in out}) != 1:
            raise EmbeddingUnavailable("bad_response")
        return out


class HttpReranker:
    """POST {base}/v1/rerank {model, query, documents, top_n} -> results[{index, relevance_score}] (Cohere / Jina format)."""

    def __init__(self, base_url: str, model: str, key: str = "", timeout: float = 10.0) -> None:
        self.url = _base(base_url) + "/v1/rerank"
        self.model, self._key, self.timeout = model, key, timeout

    def __repr__(self) -> str:
        return "HttpReranker(model=%r)" % self.model

    def __call__(self, query: str, documents: Sequence[str], top_n: int) -> List[Tuple[int, float]]:
        j = _post_json(self.url, {"model": self.model, "query": query, "documents": [d[:4000] for d in documents], "top_n": top_n}, self._key, self.timeout)
        res = j.get("results") if isinstance(j, dict) else None
        if not isinstance(res, list):
            raise EmbeddingUnavailable("bad_response")
        out = []
        for r in res:
            if isinstance(r, dict) and isinstance(r.get("index"), int) and 0 <= r["index"] < len(documents) and isinstance(r.get("relevance_score"), (int, float)):
                out.append((r["index"], float(r["relevance_score"])))
        if not out:
            raise EmbeddingUnavailable("bad_response")
        return sorted(out, key=lambda t: -t[1])


# ====================================================================================================================== search
def query_tokens(query: str) -> List[str]:
    toks = []
    for t in _TOKEN.findall(str(query or "")[:MAX_QUERY_CHARS]):
        t = t.strip(".-/").casefold()
        if len(t) >= 2 and t not in _STOP and t not in toks:
            toks.append(t)
    return toks[:24]


def _fts_query(tokens: Sequence[str]) -> str:
    """Every token is a quoted FTS5 phrase (no operator / column syntax can be injected); OR-joined, BM25 ranks."""
    return " OR ".join('"%s"' % t.replace('"', '""') for t in tokens)


def list_editions(conn: sqlite3.Connection, overrides: frozenset = frozenset()) -> List[Dict[str, Any]]:
    out = []
    for row in conn.execute("SELECT doc_key, doc_id, title, citation_name, edition, edition_norm, year, status, pages, ingested_at, stats_json FROM docs ORDER BY doc_id, year"):
        d = dict(zip(("doc_key", "doc_id", "title", "citation_name", "edition", "edition_norm", "year", "status", "pages", "ingested_at", "stats_json"), row))
        if (d["doc_id"].casefold(), d["edition_norm"]) in overrides:
            d["status"] = "superseded"
        out.append(d)
    return out


def _ed_order(d: Dict[str, Any]) -> Tuple[int, int]:
    n = d["edition_norm"]
    return (int(d["year"]), int(n) if n.isdigit() else 0)


def select_editions(conn: sqlite3.Connection, doc_id: Optional[str] = None, edition: Optional[str] = None,
                    overrides: frozenset = frozenset()) -> Tuple[List[Dict[str, Any]], str]:
    """-> (editions used (one per doc_id), reason).  reason: '' | 'doc_not_found' | 'edition_not_found' | 'empty_kb'."""
    eds = list_editions(conn, overrides)
    if not eds:
        return [], "empty_kb"
    if doc_id:
        eds = [d for d in eds if d["doc_id"].casefold() == str(doc_id).strip().casefold()]
        if not eds:
            return [], "doc_not_found"
    if edition:
        norm = normalize_edition(edition)
        eds = [d for d in eds if d["edition_norm"] == norm]
        if not eds:
            return [], "edition_not_found"
    by_doc: Dict[str, List[Dict[str, Any]]] = {}
    for d in eds:
        by_doc.setdefault(d["doc_id"], []).append(d)
    used = []
    for _doc, lst in sorted(by_doc.items()):
        cur = [d for d in lst if d["status"] == "current"]
        used.append(max(cur or lst, key=_ed_order))
    return used, ""


def _lexical(conn: sqlite3.Connection, tokens: Sequence[str], doc_keys: Sequence[int]) -> List[int]:
    if not tokens or not doc_keys:
        return []
    q = ("SELECT f.rowid FROM chunks_fts f JOIN chunks c ON c.id = f.rowid WHERE chunks_fts MATCH ? AND c.doc_key IN (%s) "
         "ORDER BY bm25(chunks_fts, 1.0, 6.0, 2.0) LIMIT ?" % ",".join("?" * len(doc_keys)))
    try:
        return [r[0] for r in conn.execute(q, [_fts_query(tokens), *doc_keys, CANDIDATES])]
    except sqlite3.Error:
        return []


def _structured(conn: sqlite3.Connection, tokens: Sequence[str], doc_keys: Sequence[int]) -> List[int]:
    """Table rows whose agent name is in the query (each agent word must match), ordered by organism-group / caption word overlap."""
    if not tokens or not doc_keys:
        return []
    q = "SELECT id, agent, organism_group, table_caption, drug_class FROM chunks WHERE kind = 'table_row' AND doc_key IN (%s)" % ",".join("?" * len(doc_keys))
    tset = set(tokens)
    scored = []
    for cid, agent, org, cap, cls in conn.execute(q, list(doc_keys)):
        aw = [w for w in re.split(r"[\s/\-]+", (agent or "").casefold()) if len(w) >= 3]
        full = (agent or "").casefold()
        if not aw or not (full in tset or all(any(w == t or (len(t) >= 5 and w.startswith(t)) for t in tset) for w in aw)):
            continue
        ctx = set(re.split(r"[^a-z0-9]+", " ".join(x or "" for x in (org, cap, cls)).casefold()))
        ctx |= {w.split("-")[0] for w in ctx if "-" in w}
        overlap = sum(1 for t in tset if t in ctx or t.split("-")[0] in ctx)
        scored.append((-overlap, cid))
    return [cid for _s, cid in sorted(scored)][:CANDIDATES]


def _vector(conn: sqlite3.Connection, qvec: Sequence[float], doc_keys: Sequence[int], model: str) -> List[Tuple[int, float]]:
    """Brute-force cosine over the stored float32 vectors (optional sqlite-vec scalar function when importable and KB_USE_SQLITE_VEC=1)."""
    ph = ",".join("?" * len(doc_keys))
    if os.environ.get("KB_USE_SQLITE_VEC") == "1":
        try:                                                  # optional acceleration (untested here: sqlite-vec is not installed in the test venv)
            import sqlite_vec  # type: ignore
            conn.enable_load_extension(True)
            sqlite_vec.load(conn)
            conn.enable_load_extension(False)
            q = ("SELECT e.chunk_id, 1.0 - vec_distance_cosine(e.vec, ?) FROM embeddings e JOIN chunks c ON c.id = e.chunk_id "
                 "WHERE e.model = ? AND c.doc_key IN (%s) ORDER BY 2 DESC LIMIT ?" % ph)
            return [(int(a), float(b)) for a, b in conn.execute(q, [vec_to_blob(qvec), model, *doc_keys, CANDIDATES])]
        except Exception:  # noqa: BLE001 - fall back to pure python
            pass
    qu = unit(qvec)
    mul = operator.mul
    out = []
    q = "SELECT e.chunk_id, e.vec FROM embeddings e JOIN chunks c ON c.id = e.chunk_id WHERE e.model = ? AND c.doc_key IN (%s)" % ph
    for cid, blob in conn.execute(q, [model, *doc_keys]):
        v = blob_to_vec(blob)
        if len(v) != len(qu):
            continue
        out.append((int(cid), sum(map(mul, v, qu))))                  # stored vectors are unit length (store_embeddings)
    out.sort(key=lambda t: -t[1])
    return out[:CANDIDATES]


def _coverage(tokens: Sequence[str], text: str) -> float:
    t = (text or "").casefold()
    words = set(re.split(r"[^0-9a-z\u00c0-\u024f]+", t))
    hit = 0
    for tok in tokens:
        parts = [p for p in re.split(r"[\-/.]+", tok) if p]
        if all(p in words for p in parts) or tok in t:
            hit += 1
    return hit / max(1, len(tokens))


def rrf(lists: Iterable[Sequence[int]], k: int = RRF_K) -> List[int]:
    score: Dict[int, float] = {}
    for lst in lists:
        for rank, cid in enumerate(lst):
            score[cid] = score.get(cid, 0.0) + 1.0 / (k + rank + 1)
    return [cid for cid, _s in sorted(score.items(), key=lambda t: (-t[1], t[0]))]


def _pages(a: int, b: int) -> str:
    return "p. %d" % a if a == b else "pp. %d–%d" % (a, b)


def make_citation(ed: Dict[str, Any], table_id: Optional[str], page_start: int, page_end: int, section: Optional[str] = None) -> str:
    """'CLSI M100 27th ed. (2017), Table 2A, p. 32'"""
    parts = ["%s %s (%d)" % (ed["citation_name"], ed["edition"], int(ed["year"]))]
    if table_id:
        parts.append("Table %s" % table_id)
    elif section:
        parts.append("section %s" % section[:60])
    parts.append(_pages(int(page_start), int(page_end)))
    return ", ".join(parts)


def _item(ed: Dict[str, Any], row: Tuple) -> Dict[str, Any]:
    cid, kind, table_id, caption, org, cls, agent, section, ps, pe, text, data_json = row
    try:
        data = json.loads(data_json or "{}")
    except ValueError:
        data = {}
    it = {"chunk_id": cid, "doc_id": ed["doc_id"], "citation_name": ed["citation_name"], "title": ed["title"], "edition": ed["edition"], "year": int(ed["year"]),
          "status": ed["status"],
          "kind": kind, "table_id": table_id or "", "table_caption": caption or "", "organism_group": org or "", "drug_class": cls or "", "agent": agent or "",
          "section": section or "", "page_start": int(ps), "page_end": int(pe), "citation": make_citation(ed, table_id, ps, pe, section)}
    if kind == "table_row":
        it.update({"disk_content": data.get("disk_content") or "", "zone": data.get("zone") or {}, "mic": data.get("mic") or {},
                   "comments": data.get("comments") or [], "test_group": data.get("test_group") or ""})
        it["text"] = ""
    else:
        it["text"] = text[:SNIPPET_CHARS]
    return it


def search(conn: sqlite3.Connection, query: str, doc_id: Optional[str] = None, edition: Optional[str] = None, top_k: int = 4,
           embedder: Optional[Callable[[Sequence[str]], List[List[float]]]] = None, reranker: Optional[Callable] = None,
           overrides: frozenset = frozenset(), embed_model: str = "") -> Dict[str, Any]:
    """Never raises for retrieval problems (embedding / rerank failures degrade to lexical).  Returns
    {status: ok|empty, reason, results: [item], editions_used: [{doc_id, edition, year, status, citation_name}], superseded: bool, retrieval: {...}}."""
    t0 = time.monotonic()
    k = max(1, min(MAX_TOP_K, int(top_k or 4)))
    q = re.sub(r"\s+", " ", str(query or ""))[:MAX_QUERY_CHARS].strip()
    eds, reason = select_editions(conn, doc_id, edition, overrides)
    used = [{"doc_id": d["doc_id"], "edition": d["edition"], "year": int(d["year"]), "status": d["status"], "citation_name": d["citation_name"]} for d in eds]
    retrieval: Dict[str, Any] = {"lexical": 0, "structured": 0, "vector": "off", "rerank": "off"}
    out = {"status": "empty", "reason": reason, "results": [], "editions_used": used, "superseded": any(d["status"] == "superseded" for d in eds),
           "retrieval": retrieval}
    tokens = query_tokens(q)
    if not eds or not tokens:
        out["reason"] = reason or "no_terms"
        out["latency_ms"] = int((time.monotonic() - t0) * 1000)
        return out
    by_key = {d["doc_key"]: d for d in eds}
    keys = list(by_key)
    lex = _lexical(conn, tokens, keys)
    struct = _structured(conn, tokens, keys)
    retrieval["lexical"], retrieval["structured"] = len(lex), len(struct)
    vec_hits: List[Tuple[int, float]] = []
    if embedder is not None:
        model, _dim = embedding_model(conn, keys)
        if not model:
            retrieval["vector"] = "no_vectors"
        elif embed_model and model != embed_model:
            retrieval["vector"] = "model_mismatch"
        else:
            try:
                qv = embedder([q])[0]
                vec_hits = _vector(conn, qv, keys, model)
                retrieval["vector"] = "ok"
            except EmbeddingUnavailable as e:
                retrieval["vector"] = "unavailable:" + e.code
            except Exception as e:  # noqa: BLE001
                retrieval["vector"] = "unavailable:" + type(e).__name__
    lexical_set = set(lex) | set(struct)
    vec_list = [cid for cid, s in vec_hits if cid in lexical_set or s >= MIN_VECTOR_ONLY_COSINE]
    fused = rrf([struct, lex, vec_list])
    if not fused:
        out["reason"] = "no_match"
        out["latency_ms"] = int((time.monotonic() - t0) * 1000)
        return out
    cols = "id, kind, table_id, table_caption, organism_group, drug_class, agent, section, page_start, page_end, text, data_json"
    cand = fused[:2 * CANDIDATES]
    rows = {r[0]: r for r in conn.execute("SELECT %s, doc_key FROM chunks WHERE id IN (%s)" % (cols, ",".join("?" * len(cand))), cand)}
    # relevance gate: a lexical-only hit must cover MORE than half of the query words (an unknown drug + a known organism is not a match: refusal,
    # not a list of unrelated rows); structured agent hits and confident vector hits pass
    confident = set(struct) | {cid for cid, sc in vec_hits if sc >= MIN_VECTOR_ONLY_COSINE}
    pool = [c for c in cand if c in rows and (c in confident or _coverage(tokens, rows[c][10]) > 0.5)][:RERANK_POOL]
    retrieval["gated_out"] = len([c for c in cand if c in rows]) - len(pool) if len(pool) < RERANK_POOL else 0
    if not pool:
        out["reason"] = "no_match"
        out["latency_ms"] = int((time.monotonic() - t0) * 1000)
        return out
    if reranker is not None and len(pool) > 1:
        try:
            ranked = reranker(q, [rows[c][10] or "" for c in pool], min(len(pool), RERANK_POOL))
            pool = [pool[i] for i, _s in ranked] + [c for j, c in enumerate(pool) if j not in {i for i, _s in ranked}]
            retrieval["rerank"] = "ok"
        except EmbeddingUnavailable as e:
            retrieval["rerank"] = "unavailable:" + e.code
        except Exception as e:  # noqa: BLE001
            retrieval["rerank"] = "unavailable:" + type(e).__name__
    out["results"] = [_item(by_key[rows[c][-1]], rows[c][:-1]) for c in pool[:k] if c in rows]
    out["status"] = "ok" if out["results"] else "empty"
    out["reason"] = ""
    out["latency_ms"] = int((time.monotonic() - t0) * 1000)
    return out


def kb_meta(conn: sqlite3.Connection, overrides: frozenset = frozenset()) -> Dict[str, Any]:
    """Docs / editions / status / counts.  No document text."""
    docs = []
    for d in list_editions(conn, overrides):
        n_rows = conn.execute("SELECT kind, COUNT(*) FROM chunks WHERE doc_key = ? GROUP BY kind", (d["doc_key"],)).fetchall()
        n_vec = conn.execute("SELECT COUNT(*) FROM embeddings e JOIN chunks c ON c.id = e.chunk_id WHERE c.doc_key = ?", (d["doc_key"],)).fetchone()[0]
        model, dim = embedding_model(conn, [d["doc_key"]])
        docs.append({"doc_id": d["doc_id"], "edition": d["edition"], "year": int(d["year"]), "status": d["status"], "pages": int(d["pages"]),
                     "ingested_at": d["ingested_at"], "chunks": {k: int(v) for k, v in n_rows}, "embeddings": int(n_vec), "embedding_model": model,
                     "embedding_dim": dim})
    m = get_meta(conn)
    return {"schema_version": m.get("schema_version", ""), "docs": docs}
