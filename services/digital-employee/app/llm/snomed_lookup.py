"""local-knowledge 1214: SNOMED CT terminology lookup for the Digital MT (read-only local SQLite).  Operator doc: docs/digital-employee/snomed_rf2_ingest_1214_v1.md.

Flow (driven by the orchestrator when the model calls ``lookup_snomed`` and SNOMED_LOOKUP_ENABLED is true):

  1. Arguments: ``sctid`` is validated (digits, 6..18 long, no leading zero, Verhoeff check digit, concept partition 00 / 10); an invalid code is
     refused (status invalid_code, nothing queried).  A ``query`` made only of digits that is a valid concept SCTID is treated as ``sctid``; any other
     query goes through app.llm.lit_search.sanitize_query (identifiers stripped; mostly identifiers -> REJECTED, nothing queried).
  2. ``SnomedDB``: the SQLite built by tools/snomed/ingest_rf2_v1.py, opened read-only + immutable (``mode=ro&immutable=1``).  Parameterised SQL only;
     full-text MATCH input is built from quoted phrase tokens (never the raw text).  English: FTS5 unicode61 (diacritics removed); zh-TW: FTS5 trigram
     for >= 3 characters plus a LIKE fallback for 1-2 character CJK tokens.  Ancestors via a depth-capped recursive CTE (no closure table).
  3. Every term from the DB is untrusted data: cleaned with lit_search.clean_text and checked with app.guardrails.untrusted.is_injection (rules only);
     a flagged term is replaced by the placeholder (fail closed).  Results are rendered in a deterministic answer card (the orchestrator has no second
     model turn for tool results).
  4. ``strip_unverified_codes``: SCTID-shaped numbers in a reply that no lookup returned are removed (only in a terminology context).

Missing / unreadable DB -> status unavailable (never a stack trace to the user).  Never logged / audited / returned: the raw model query, the user's text.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sqlite3
import threading
import time
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple
from urllib.parse import quote

logger = logging.getLogger(__name__)

PUBLIC_LABEL = "terminology"
MAX_QUERY_CHARS = 200
SEARCH_LIMIT = 5
HARD_MAX_SEARCH = 10
SYNONYMS_CAP = 10
CHILDREN_CAP = 25
ANCESTORS_MAX_DEPTH = 8
ANCESTORS_MAX_COUNT = 40
TERM_MAX_CHARS = 255
DEFINITION_MAX_CHARS = 500
RELATIONS = ("none", "parents", "children", "ancestors")
EN_US_REFSET = "900000000000509007"

# ====================================================================================================================== 1. SCTID checks
_D = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9), (1, 2, 3, 4, 0, 6, 7, 8, 9, 5), (2, 3, 4, 0, 1, 7, 8, 9, 5, 6),
    (3, 4, 0, 1, 2, 8, 9, 5, 6, 7), (4, 0, 1, 2, 3, 9, 5, 6, 7, 8), (5, 9, 8, 7, 6, 0, 4, 3, 2, 1),
    (6, 5, 9, 8, 7, 1, 0, 4, 3, 2), (7, 6, 5, 9, 8, 2, 1, 0, 4, 3), (8, 7, 6, 5, 9, 3, 2, 1, 0, 4),
    (9, 8, 7, 6, 5, 4, 3, 2, 1, 0),
)
_P = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9), (1, 5, 7, 6, 2, 8, 3, 0, 9, 4), (5, 8, 0, 3, 7, 9, 6, 1, 4, 2),
    (8, 9, 1, 6, 0, 4, 3, 5, 2, 7), (9, 4, 5, 3, 1, 2, 6, 8, 7, 0), (4, 2, 8, 6, 5, 7, 3, 9, 0, 1),
    (2, 7, 9, 3, 8, 0, 6, 4, 1, 5), (7, 0, 4, 6, 9, 1, 3, 2, 5, 8),
)
_SCTID_SHAPE = re.compile(r"^[1-9][0-9]{5,17}$")
PARTITIONS = frozenset({"00", "01", "02", "10", "11", "12"})
CONCEPT_PARTITIONS = frozenset({"00", "10"})


def verhoeff_check(digits: str) -> bool:
    """True when the digit string (check digit last) passes the Verhoeff check."""
    if not isinstance(digits, str) or not digits or not digits.isascii() or not digits.isdigit():
        return False
    c = 0
    for i, ch in enumerate(reversed(digits)):
        c = _D[c][_P[i % 8][ord(ch) - 48]]
    return c == 0


def valid_sctid(s: Any) -> bool:
    """Well-formed SCTID: ASCII digits only, 6..18 long, no leading 0, partition (2nd + 3rd digit from the right) in 00/01/02/10/11/12, Verhoeff ok."""
    return isinstance(s, str) and bool(_SCTID_SHAPE.match(s)) and s[-3:-1] in PARTITIONS and verhoeff_check(s)


def concept_sctid(s: Any) -> bool:
    """A valid SCTID that identifies a concept (partition 00 short format or 10 long format)."""
    return valid_sctid(s) and s[-3:-1] in CONCEPT_PARTITIONS


# ====================================================================================================================== 2. read-only DB
class SnomedUnavailable(Exception):
    """The terminology DB cannot be used.  ``code`` is a fixed word (never a path or an exception text)."""

    def __init__(self, code: str = "unavailable") -> None:
        super().__init__(code)
        self.code = code


_CJK = re.compile(r"[㐀-䶿一-鿿豈-﫿\U00020000-\U0002ffff]")
_TOKEN = re.compile(r"[^\W_]+", re.UNICODE)                   # letters / digits only: no FTS operator or LIKE wildcard survives tokenising
_FSN_TAG = re.compile(r"\(([^()]{1,60})\)\s*$")


def _phrase(tok: str) -> str:
    return '"' + tok.replace('"', '""') + '"'


def _like_escape(tok: str) -> str:
    return "%" + tok.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _norm_query(text: Any) -> str:
    if not isinstance(text, str):
        return ""
    s = unicodedata.normalize("NFKC", text)[:MAX_QUERY_CHARS * 2]
    s = "".join(" " if unicodedata.category(ch).startswith("C") else ch for ch in s)
    return re.sub(r"\s+", " ", s).strip()[:MAX_QUERY_CHARS]


class SnomedDB:
    """Read-only access to the lookup DB.  Thread-safe (one connection, serialised by a lock)."""

    def __init__(self, path: Any) -> None:
        p = str(path or "")
        if not p or not os.path.isfile(p) or not os.access(p, os.R_OK):
            raise SnomedUnavailable("missing")
        try:
            self._con = sqlite3.connect(f"file:{quote(os.path.abspath(p), safe='/')}?mode=ro&immutable=1", uri=True, check_same_thread=False)
            self._con.execute("PRAGMA query_only=ON")
            tables = {r[0] for r in self._con.execute("SELECT name FROM sqlite_master WHERE type IN ('table')")}
        except sqlite3.Error:
            raise SnomedUnavailable("unreadable") from None
        if not {"concept", "description", "isa", "meta", "term_fts"} <= tables:
            self._con.close()
            raise SnomedUnavailable("bad_schema")
        self._trigram = "term_fts_tri" in tables
        self._lock = threading.Lock()
        self._meta: Optional[Dict[str, Any]] = None

    def close(self) -> None:
        with self._lock:
            self._con.close()

    def _q(self, sql: str, params: Sequence[Any] = ()) -> List[Tuple]:
        try:
            with self._lock:
                return self._con.execute(sql, tuple(params)).fetchall()
        except sqlite3.Error:
            raise SnomedUnavailable("query_failed") from None

    # --- meta ------------------------------------------------------------------------------------------------------
    def meta(self) -> Dict[str, Any]:
        if self._meta is None:
            out: Dict[str, Any] = {}
            for k, v in self._q("SELECT key, value FROM meta"):
                try:
                    out[k] = json.loads(v) if v[:1] in ("[", "{") else v
                except ValueError:
                    out[k] = v
            self._meta = out
        return dict(self._meta)

    # --- names -----------------------------------------------------------------------------------------------------
    def _names(self, cid: str) -> Dict[str, str]:
        rows = self._q("SELECT term, lang, type, is_preferred_any, preferred_in FROM description WHERE concept_id=? AND type IN ('fsn','synonym') "
                       "ORDER BY id", (cid,))
        fsn = term_en = term_zh = ""
        fsn_rank = en_rank = zh_rank = 99
        for term, lang, typ, pref, pin in rows:
            en = lang.lower().startswith("en")
            zh = lang.lower().startswith("zh")
            if typ == "fsn":
                r = (0 if en else 1) + (0 if pref else 2)
                if r < fsn_rank:
                    fsn, fsn_rank = term, r
                continue
            # preferred in en-US (0) > preferred in another refset (1) > any synonym of that language (2)
            r = (0 if f'"{EN_US_REFSET}":"P"' in (pin or "") else 1) if pref else 2
            if en and r < en_rank:
                term_en, en_rank = term, r
            if zh and (0 if pref else 2) < zh_rank:
                term_zh, zh_rank = term, (0 if pref else 2)
        m = _FSN_TAG.search(fsn)
        return {"fsn": fsn, "semantic_tag": m.group(1).strip().lower() if m else "", "term_en": term_en or "", "term_zh": term_zh or ""}

    def _related(self, ids: Sequence[str]) -> List[Dict[str, Any]]:
        out = []
        for cid in ids:
            n = self._names(cid)
            out.append({"sctid": cid, "term": n["term_en"] or n["fsn"], "term_zh": n["term_zh"]})
        return out

    # --- search ----------------------------------------------------------------------------------------------------
    def search(self, text: Any, lang: Optional[str] = None, limit: int = SEARCH_LIMIT, semantic_tag: Optional[str] = None) -> List[Dict[str, Any]]:
        q = _norm_query(text)
        toks = [t for t in _TOKEN.findall(q)][:12]
        if not toks:
            return []
        n = max(1, min(HARD_MAX_SEARCH, int(limit or SEARCH_LIMIT)))
        if lang not in ("en", "zh-TW"):
            lang = "zh-TW" if _CJK.search(q) else "en"
        tag = (semantic_tag or "").strip().strip("()").strip().lower() or None

        filt = " AND d.lang LIKE 'en%'" if lang == "en" else " AND d.lang LIKE 'zh%'"
        fparams: List[Any] = []
        if tag:
            filt += " AND c.semantic_tag = ?"
            fparams.append(tag)
        base = ("SELECT d.concept_id, d.term, d.lang, d.type, d.is_preferred_any, {score} FROM {src} "
                "JOIN concept c ON c.id = d.concept_id WHERE d.type IN ('fsn','synonym')")
        rows: List[Tuple] = []
        if lang == "en":
            for mode in ("and", "and_prefix", "or"):
                expr = (" OR " if mode == "or" else " AND ").join(_phrase(t) + ("*" if mode == "and_prefix" else "") for t in toks)
                sql = (base.format(score="bm25(term_fts)", src="term_fts JOIN description d ON d.id = term_fts.rowid")
                       + " AND term_fts MATCH ?" + filt + " ORDER BY 6 LIMIT 200")
                rows = self._q(sql, [expr] + fparams)
                if rows:
                    break
        else:
            # trigram needs >= 3 characters: shorter tokens (e.g. a 2-character CJK word) use LIKE on description.term (escaped, parameterised)
            tri_t = [t for t in toks if len(t) >= 3] if self._trigram else []
            like_t = [t for t in toks if t not in tri_t]
            for joiner in (" AND ", " OR "):
                params: List[Any] = []
                conds: List[str] = []
                if tri_t:
                    conds.append("d.id IN (SELECT rowid FROM term_fts_tri WHERE term_fts_tri MATCH ?)")
                    params.append(joiner.join(_phrase(t) for t in tri_t))
                for t in like_t:
                    conds.append("d.term LIKE ? ESCAPE '\\'")
                    params.append(_like_escape(t))
                sql = (base.format(score="0", src="description d") + " AND (" + joiner.join(conds) + ")" + filt
                       + " ORDER BY length(d.term), d.id LIMIT 200")
                rows = self._q(sql, params + fparams)
                if rows or len(toks) == 1:
                    break
        best: Dict[str, Tuple] = {}
        qcf = q.casefold()
        for cid, term, dlang, typ, pref, score in rows:
            key = (0 if term.casefold() == qcf else 1, float(score or 0), 0 if pref else 1, 0 if typ == "synonym" else 1, len(term))
            if cid not in best or key < best[cid][0]:
                best[cid] = (key, term, dlang)
        out = []
        for cid, (_k, term, dlang) in sorted(best.items(), key=lambda kv: (kv[1][0], kv[0]))[:n]:
            names = self._names(cid)
            out.append({"sctid": cid, **names, "matched_term": term, "lang": dlang})
        return out

    # --- concept ---------------------------------------------------------------------------------------------------
    def get(self, sctid: Any, max_synonyms: int = SYNONYMS_CAP, max_children: int = CHILDREN_CAP) -> Optional[Dict[str, Any]]:
        if not concept_sctid(sctid):
            return None
        row = self._q("SELECT id, effective_time, module_id, definition_status FROM concept WHERE id=?", (sctid,))
        if not row:
            return None
        names = self._names(sctid)
        syn_rows = self._q("SELECT term, lang FROM description WHERE concept_id=? AND type='synonym' ORDER BY is_preferred_any DESC, lang, length(term), id",
                           (sctid,))
        synonyms = [{"term": t, "lang": lg} for t, lg in syn_rows if t not in (names["term_en"], names["term_zh"])]
        defs = self._q("SELECT term FROM description WHERE concept_id=? AND type='definition' ORDER BY (lang LIKE 'en%') DESC, id LIMIT 1", (sctid,))
        parents = [r[0] for r in self._q("SELECT parent FROM isa WHERE child=? ORDER BY parent", (sctid,))]
        n_children = self._q("SELECT count(*) FROM isa WHERE parent=?", (sctid,))[0][0]
        children = [r[0] for r in self._q("SELECT child FROM isa WHERE parent=? ORDER BY child LIMIT ?", (sctid, max(0, int(max_children))))]
        return {
            "sctid": sctid, **names, "effective_time": row[0][1], "module_id": row[0][2], "definition_status": row[0][3],
            "synonyms": synonyms[:max(0, int(max_synonyms))], "synonym_count": len(synonyms),
            "definition": defs[0][0] if defs else "",
            "parents": self._related(parents),
            "children": self._related(children), "children_count": int(n_children),
        }

    def ancestors(self, sctid: Any, max_depth: int = ANCESTORS_MAX_DEPTH, max_count: int = ANCESTORS_MAX_COUNT) -> List[Dict[str, Any]]:
        if not concept_sctid(sctid):
            return []
        depth = max(1, min(50, int(max_depth)))
        cnt = max(1, min(500, int(max_count)))
        rows = self._q("WITH RECURSIVE anc(id, depth) AS (SELECT parent, 1 FROM isa WHERE child=? "
                       "UNION SELECT i.parent, a.depth + 1 FROM isa i JOIN anc a ON i.child = a.id WHERE a.depth < ?) "
                       "SELECT id, MIN(depth) AS d FROM anc GROUP BY id ORDER BY d, id LIMIT ?", (sctid, depth, cnt))
        rel = self._related([r[0] for r in rows])
        for item, r in zip(rel, rows):
            item["depth"] = int(r[1])
        return rel

    def is_a(self, a: Any, b: Any) -> bool:
        """True when concept ``a`` is ``b`` or a descendant of ``b`` (subsumption over active IS-A)."""
        if not (concept_sctid(a) and concept_sctid(b)):
            return False
        if a == b:
            return bool(self._q("SELECT 1 FROM concept WHERE id=?", (a,)))
        rows = self._q("WITH RECURSIVE anc(id, depth) AS (SELECT parent, 1 FROM isa WHERE child=? "
                       "UNION SELECT i.parent, a.depth + 1 FROM isa i JOIN anc a ON i.child = a.id WHERE a.depth < 60) "
                       "SELECT 1 FROM anc WHERE id=? LIMIT 1", (a, b))
        return bool(rows)


_DB_CACHE: Dict[Tuple[str, int, int], SnomedDB] = {}
_DB_LOCK = threading.Lock()


def open_db(path: Any) -> SnomedDB:
    """Cached SnomedDB per (path, mtime, size).  Raises SnomedUnavailable."""
    p = str(path or "").strip()
    if not p:
        raise SnomedUnavailable("not_configured")
    try:
        st = os.stat(p)
    except OSError:
        raise SnomedUnavailable("missing") from None
    key = (os.path.abspath(p), st.st_mtime_ns, st.st_size)
    with _DB_LOCK:
        db = _DB_CACHE.get(key)
        if db is None:
            db = SnomedDB(p)
            for k in [k for k in _DB_CACHE if k[0] == key[0]]:
                _DB_CACHE.pop(k).close()
            _DB_CACHE[key] = db
        return db


# ====================================================================================================================== 3. outcome + tool runner
@dataclass
class SnomedOutcome:
    status: str                                   # ok | empty | rejected | unavailable | invalid_code | disabled
    query: str = ""                               # sanitised query ("" for a code lookup / when rejected)
    check: Optional[Any] = None                   # app.llm.lit_search.QueryCheck
    sctid: str = ""
    relation: str = "none"
    items: List[Dict[str, Any]] = field(default_factory=list)
    release: str = ""
    latency_ms: int = 0
    injection_dropped: int = 0

    def audit_summary(self) -> Dict[str, Any]:
        """Sanitised query + counts + statuses only (never the raw model query, never the user's text)."""
        return {"query": self.query, **(self.check.summary() if self.check is not None else {}), "sctid": self.sctid, "relation": self.relation,
                "result_count": len(self.items), "status": self.status, "latency_ms": self.latency_ms,
                "injection_dropped": self.injection_dropped, "release": self.release}

    def public_items(self) -> List[Dict[str, Any]]:
        out = []
        for it in self.items:
            out.append({
                "sctid": it.get("sctid", ""), "fsn": it.get("fsn", ""), "semantic_tag": it.get("semantic_tag", ""),
                "term_en": it.get("term_en", ""), "term_zh": it.get("term_zh", ""), "matched_term": it.get("matched_term", ""),
                "synonyms": [dict(s) for s in it.get("synonyms") or []], "definition": it.get("definition", ""),
                "relation": it.get("relation", "none"),
                "related": [{"sctid": r.get("sctid", ""), "term": r.get("term", ""), "term_zh": r.get("term_zh", ""),
                             **({"depth": r["depth"]} if "depth" in r else {})} for r in it.get("related") or []],
                "related_total": int(it.get("related_total", 0) or 0),
            })
        return out

    def sctids(self) -> List[str]:
        """Every SCTID shown in the card (concepts + related concepts), in order, no duplicates."""
        seen: List[str] = []
        for it in self.items:
            for s in [it.get("sctid")] + [r.get("sctid") for r in it.get("related") or []]:
                if s and s not in seen:
                    seen.append(str(s))
        return seen


def _release_label(meta: Dict[str, Any]) -> str:
    """'<release folder name> + <...> (<latest effectiveTime>)': folder names reduced to [A-Za-z0-9_.-] (they are file-system data, not trusted text)."""
    names = meta.get("release_names") or []
    if isinstance(names, str):
        names = [names]
    label = " + ".join(c for c in (re.sub(r"[^A-Za-z0-9_.\-]", "", str(n))[:120] for n in names[:4]) if c)
    et = str(meta.get("effective_time") or "")
    et = et if re.fullmatch(r"\d{8}", et) else ""
    return f"{label} ({et})" if label and et else label or et


def _scrub_items(items: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], int]:
    """Every DB text is untrusted: cleaned + injection-checked (rules only) per term.  Fails closed."""
    from app.guardrails.untrusted import PLACEHOLDER, is_injection
    from app.llm.lit_search import clean_text
    dropped = 0

    def one(v: Any, limit: int = TERM_MAX_CHARS) -> str:
        nonlocal dropped
        s = clean_text(v, limit)
        if not s:
            return ""
        bad, _ = is_injection(s, use_classifier=False)
        if bad:
            dropped += 1
            return PLACEHOLDER
        return s
    out = []
    for it in items:
        o = dict(it)
        for k in ("fsn", "term_en", "term_zh", "matched_term"):
            o[k] = one(it.get(k))
        o["semantic_tag"] = clean_text(it.get("semantic_tag"), 60)
        o["definition"] = one(it.get("definition"), DEFINITION_MAX_CHARS)
        o["synonyms"] = [{"term": one(s.get("term")), "lang": clean_text(s.get("lang"), 12)} for s in it.get("synonyms") or []]
        o["related"] = [{**{k: v for k, v in r.items() if k == "depth"}, "sctid": r.get("sctid", ""), "term": one(r.get("term")),
                         "term_zh": one(r.get("term_zh"))} for r in it.get("related") or []]
        out.append(o)
    return out, dropped


def run(settings: Any, args: Optional[Dict[str, Any]], known_identifiers: Iterable[str] = ()) -> SnomedOutcome:
    """Validate / sanitise -> query the local DB -> clean + scrub.  Synchronous; never raises."""
    t0 = time.monotonic()

    def done(o: SnomedOutcome) -> SnomedOutcome:
        o.latency_ms = int((time.monotonic() - t0) * 1000)
        return o
    try:
        from app.llm.base import snomed_lookup_enabled
        if not snomed_lookup_enabled(settings):
            return done(SnomedOutcome(status="disabled"))
        args = args if isinstance(args, dict) else {}
        rel = str(args.get("relation") or "none").strip().lower()
        rel = rel if rel in RELATIONS else "none"
        raw_code = args.get("sctid")
        code = str(raw_code).strip() if isinstance(raw_code, (str, int)) and not isinstance(raw_code, bool) and str(raw_code).strip() else ""
        query = args.get("query")
        if not code and isinstance(query, str) and query.strip().isascii() and query.strip().isdigit() and concept_sctid(query.strip()):
            code = query.strip()
        if code:
            if not concept_sctid(code):
                return done(SnomedOutcome(status="invalid_code", relation=rel))
            out = SnomedOutcome(status="unavailable", sctid=code, relation=rel)
        else:
            from app.llm.lit_search import sanitize_query
            check = sanitize_query(query, known_identifiers)
            if check.status == "rejected":
                return done(SnomedOutcome(status="rejected", check=check, relation="none"))
            out = SnomedOutcome(status="unavailable", query=check.query, check=check, relation="none")
        try:
            db = open_db(getattr(settings, "snomed_db_path", ""))
            out.release = _release_label(db.meta())
            if code:
                got = db.get(code)
                items = []
                if got:
                    item = {**got, "relation": rel, "related": [], "related_total": 0}
                    if rel == "parents":
                        item["related"], item["related_total"] = got["parents"], len(got["parents"])
                    elif rel == "children":
                        item["related"], item["related_total"] = got["children"], got["children_count"]
                    elif rel == "ancestors":
                        anc = db.ancestors(code)
                        item["related"], item["related_total"] = anc, len(anc)
                    items = [item]
            else:
                items = [{**h, "relation": "none", "related": [], "related_total": 0, "synonyms": [], "definition": ""}
                         for h in db.search(out.query, limit=SEARCH_LIMIT)]
            items, dropped = _scrub_items(items)
            out.items, out.injection_dropped = items, dropped
            out.status = "ok" if items else "empty"
        except SnomedUnavailable as exc:
            logger.warning("terminology lookup unavailable (%s)", exc.code)
            out.status, out.items = "unavailable", []
        except Exception as exc:  # noqa: BLE001 - class name only
            logger.warning("terminology lookup failed (%s)", type(exc).__name__)
            out.status, out.items = "unavailable", []
        return done(out)
    except Exception as exc:  # noqa: BLE001
        logger.warning("terminology lookup failed (%s)", type(exc).__name__)
        return done(SnomedOutcome(status="unavailable"))


# ====================================================================================================================== 4. rendering (deterministic answer card)
def disabled_message(zh: bool) -> str:
    return "本系統目前未開放術語查詢。" if zh else "Terminology lookup is not available on this system."


_REL_LABEL = {
    "parents": ("Parents (IS-A)", "上層概念（IS-A）"),
    "children": ("Children (IS-A)", "下層概念（IS-A）"),
    "ancestors": ("Ancestors (IS-A)", "所有上層概念（IS-A）"),
}


def render(outcome: SnomedOutcome, zh: bool) -> Tuple[str, str]:
    """(lead, card).  The lead is the only text that echoes the (sanitised) query / the SCTID; the card holds the terminology data."""
    st = outcome.status
    if st == "disabled":
        return disabled_message(zh), ""
    if st == "rejected":
        return (("這個術語查詢的關鍵字含有可識別個人的資訊（例如姓名、編號、日期或聯絡方式），所以沒有查詢。請只用一般臨床用語或數字概念代碼重新提問。"
                 if zh else
                 "I did not run that terminology lookup: the search words contained details that could identify a person (such as a name, an ID number, "
                 "a date or contact details). Please ask again with clinical words only, or with the numeric concept identifier."), "")
    if st == "invalid_code":
        return (("這不是有效的概念代碼（格式或檢查碼不符），所以沒有查詢。請確認代碼後再試一次。"
                 if zh else
                 "That is not a valid concept identifier (the format or check digit does not match), so nothing was looked up. Please check the code and try again."), "")
    if st == "unavailable":
        return (("目前無法使用本系統的術語資料庫，這次沒有查詢，也不提供任何代碼。請稍後再試，或請系統管理員確認術語資料庫已安裝。"
                 if zh else
                 "The terminology database is not available on this system right now, so nothing was looked up and no codes are given. Please try again "
                 "later or ask your system administrator to check the terminology installation."), "")
    what_zh = f"代碼 {outcome.sctid}" if outcome.sctid else f"「{outcome.query}」"
    what_en = f"code {outcome.sctid}" if outcome.sctid else f"“{outcome.query}”"
    if st == "empty" or not outcome.items:
        return ((f"在本系統安裝的術語版本中，找不到符合{what_zh}的概念。" if zh else
                 f"No concept in the installed terminology release matched {what_en}."), "")
    note = ""
    if outcome.check is not None and getattr(outcome.check, "status", "") == "sanitized":
        note = "（查詢前已移除可能識別個人的字詞。）" if zh else " (Possible personal details were removed from the search words first.)"
    if outcome.sctid:
        lead = f"以下是代碼 {outcome.sctid} 在本系統術語版本中的資料。{note}" if zh else f"Concept {outcome.sctid} in the installed terminology release.{note}"
    else:
        lead = f"以「{outcome.query}」查詢術語，找到以下概念。{note}" if zh else f"Terminology matches for “{outcome.query}”.{note}"

    lines: List[str] = []
    for i, it in enumerate(outcome.items, start=1):
        block = [f"{i}. **SCTID {it.get('sctid', '')}** · {it.get('fsn', '')}"]
        prefs = []
        if it.get("term_zh"):
            prefs.append(f"中文偏好詞：{it['term_zh']}" if zh else f"zh-TW preferred: {it['term_zh']}")
        if it.get("term_en"):
            prefs.append(f"英文偏好詞：{it['term_en']}" if zh else f"en preferred: {it['term_en']}")
        if prefs:
            block.append("   " + " · ".join(prefs))
        mt = it.get("matched_term")
        if mt and mt not in (it.get("term_en"), it.get("term_zh"), it.get("fsn")):
            block.append(f"   符合詞：{mt}" if zh else f"   Matched term: {mt}")
        syns = [s.get("term") for s in it.get("synonyms") or [] if s.get("term")][:5]
        if syns:
            block.append(("   同義詞：" if zh else "   Synonyms: ") + "; ".join(syns))
        if it.get("definition"):
            block.append((f"   定義：{it['definition']}" if zh else f"   Definition: {it['definition']}"))
        rel = it.get("relation") or "none"
        if rel in _REL_LABEL:
            related = it.get("related") or []
            total = int(it.get("related_total") or len(related))
            label = _REL_LABEL[rel][1 if zh else 0]
            more = ""
            if total > len(related):
                more = f"（顯示 {len(related)} / {total}）" if zh else f" (showing {len(related)} of {total})"
            block.append(f"   {label}{more}：" if zh else f"   {label}{more}:")
            if not related:
                block.append("   - （無）" if zh else "   - (none)")
            for r in related:
                t = r.get("term_zh") if zh and r.get("term_zh") else r.get("term") or r.get("term_zh") or ""
                block.append(f"   - {r.get('sctid', '')} {t}")
        lines.append("\n".join(block))
    rel_label = outcome.release or ("版本未標示" if zh else "release not labelled")
    lines.append(f"SNOMED CT {rel_label}。{CARD_FOOTER_ZH}" if zh else f"SNOMED CT {rel_label}. {CARD_FOOTER_EN}")
    return lead, "\n\n".join(lines)


CARD_FOOTER_EN = "Terms are quoted from the terminology release installed on this system; they are reference data, not advice for a specific patient."
CARD_FOOTER_ZH = "以上術語引自本系統安裝的術語版本（僅為引用資料），並非針對特定病人的醫療建議。"


def card_hash(card: str) -> str:
    """16 hex of SHA-256 over the card text (UTF-8): identifies the stored span, never reveals it."""
    return hashlib.sha256(card.encode("utf-8", "replace")).hexdigest()[:16]


def card_location(start: int, card: str) -> Dict[str, Any]:
    """retention v2 1214: the keys stored in structured_payload.terminology for the retention purge (offsets are Python str indices of the content)."""
    return {"card_start": int(start), "card_chars": len(card), "card_sha256": card_hash(card)}


# ====================================================================================================================== 5. output-side code check
_CODE_RUN = re.compile(r"(?<![\d.])\d{6,18}(?!\d|\.\d)")
_PIPE_AFTER = re.compile(r"\s*\|[^|\n]{1,255}\|")
_CONTEXT = re.compile(r"SNOMED|\bSCTID\b|\bSCT\b|concept\s*id|concept\s+identifier|概念|代碼", re.I)


def strip_unverified_codes(text: str, allowed_sctids: Iterable[str] = (), zh: bool = False) -> Tuple[str, int]:
    """SCTID-shaped numbers (6..18 digits, valid partition, Verhoeff ok) that no lookup returned (this turn or an earlier answer card) are replaced by a
    marker -- only when the reply is in a terminology context (mentions SNOMED / SCTID / SCT / concept id / 概念 / 代碼) or the number is followed by the
    ``|term|`` pipe syntax.  Ordinary numbers in unrelated replies are untouched.  Returns (text, number removed)."""
    if not text or not isinstance(text, str):
        return text, 0
    allowed = {str(s) for s in allowed_sctids or () if s}
    marker = "［未經查證的代碼已移除］" if zh else "[unverified code removed]"
    in_context = bool(_CONTEXT.search(text))
    n = 0

    def _sub(m: "re.Match[str]") -> str:
        nonlocal n
        s = m.group(0)
        if s in allowed or not valid_sctid(s):
            return s
        if not in_context and not _PIPE_AFTER.match(text, m.end()):
            return s
        n += 1
        return marker
    return _CODE_RUN.sub(_sub, text), n


def history_codes(rows: Iterable[Any]) -> List[str]:
    """SCTIDs of earlier answer cards in the conversation (structured_payload.terminology.items[*].sctid and .related[*].sctid of stored messages)."""
    out: List[str] = []
    for r in rows or []:
        sp = getattr(r, "structured_payload", None) or {}
        term = sp.get("terminology") if isinstance(sp, dict) else None
        items = term.get("items") if isinstance(term, dict) else None
        for it in items or []:
            if not isinstance(it, dict):
                continue
            if it.get("sctid"):
                out.append(str(it["sctid"]))
            for rel in it.get("related") or []:
                if isinstance(rel, dict) and rel.get("sctid"):
                    out.append(str(rel["sctid"]))
    return out
