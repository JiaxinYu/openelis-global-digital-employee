"""local-knowledge 1214: the local guideline knowledge-base tool of the Digital MT (``search_local_guidelines``).  Operator doc:
docs/digital-employee/local_knowledge_1214_v1.md.

Flow (driven by the orchestrator when the model calls the tool and LOCAL_KB_ENABLED is true) - the same pattern as app/llm/lit_search.py:
  1. the model's query goes through ``lit_search.sanitize_query`` (identifiers removed; mostly identifiers -> REJECTED, nothing is sent);
  2. LOCAL_KB_MODE=remote: POST {LOCAL_KB_URL}/v1/kb/search through the authenticated gateway on the 32GB Mac (Bearer key from LOCAL_KB_KEY_FILE, falling
     back to LOCAL_LLM_API_KEY_FILE; environment proxies ignored; no redirects; LOCAL_KB_TIMEOUT_SECONDS for the whole call).  The licensed text stays on
     that Mac: only the few rows / snippets of this query come back.  LOCAL_KB_MODE=local: app.llm.kb_core against LOCAL_KB_DB_PATH (dev / tests);
  3. every returned text is UNTRUSTED: cleaned (HTML / URLs / markdown control characters), structured short fields checked by the injection rules,
     comments / prose by app.guardrails.untrusted.sanitize_untrusted; rendered as quoted data in a deterministic answer card (no second model turn);
  4. nothing found -> a refusal ("本地指引中查無相關內容，無法依記憶作答"), never the model's memory; a superseded edition -> the card starts with a warning;
  5. ``strip_unverified_guideline_citations``: "Table X ... p. N" and "<doc> Nth ed." strings in a reply that no lookup returned are removed.
Never logged / audited / returned: the raw model query, the user's text, the gateway key, document text in logs.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple
from urllib.parse import urlsplit

from app.llm import kb_core
from app.llm.base import LOCAL_KB_TOOL_NAME, local_kb_enabled

logger = logging.getLogger(__name__)

TOOL_NAME = LOCAL_KB_TOOL_NAME
PUBLIC_LABEL = "guideline"
HARD_MAX_K = 8
DEFAULT_K = 4
MAX_RESPONSE_BYTES = 1_000_000
CONNECT_TIMEOUT = 5.0
SNIPPET_MAX = 700
COMMENT_MAX = 500

REFUSAL_ZH = "本地指引中查無相關內容，無法依記憶作答。"
REFUSAL_EN = "Nothing relevant was found in the locally stored guidelines, so I cannot answer this from memory."
SUPERSEDED_WARNING_ZH = "⚠ 注意：以下內容引自已被取代的舊版（{eds}），其中的折點（breakpoints）可能已經過時，使用前務必以最新版 CLSI 標準核對。"
SUPERSEDED_WARNING_EN = ("⚠ Warning: the text below is quoted from a superseded edition ({eds}). Its breakpoints may be outdated and must be checked "
                         "against the current CLSI edition before use.")

# set by tests (httpx.MockTransport); production always uses the default transport
_TRANSPORT_OVERRIDE: Any = None


def set_transport_for_tests(transport: Any) -> None:
    global _TRANSPORT_OVERRIDE
    _TRANSPORT_OVERRIDE = transport


# ====================================================================================================================== outcome
_AUDIT_TOKEN = re.compile(r"^[A-Za-z0-9_.:\-]{0,48}$")


def _audit_token(v: Any) -> Any:
    """kb-retention 1214: status words / counters the KB answered with go to the audit row only when they ARE short tokens ("no_match", 3,
    "unavailable:timeout").  Anything else (free text from a remote KB) is stored as "other" + a 12-hex SHA-256 prefix: never document text in an audit row."""
    if v is None or isinstance(v, (bool, int, float)):
        return v
    s = str(v)
    if _AUDIT_TOKEN.match(s):
        return s
    return "other:" + hashlib.sha256(s.encode("utf-8", "replace")).hexdigest()[:12]


@dataclass
class KbOutcome:
    status: str                                   # ok | empty | unavailable | rejected | disabled
    query: str = ""                               # sanitised query
    check: Any = None                             # lit_search.QueryCheck
    mode: str = ""
    reason: str = ""                              # empty / unavailable detail (fixed words only)
    items: List[Dict[str, Any]] = field(default_factory=list)
    editions_used: List[Dict[str, Any]] = field(default_factory=list)
    superseded: bool = False
    retrieval: Dict[str, Any] = field(default_factory=dict)
    latency_ms: int = 0
    injection_dropped: int = 0

    def audit_summary(self) -> Dict[str, Any]:
        """Sanitised query, counts, statuses, edition ids.  Never the raw model query, the user's text, the key or document text."""
        return {"query": self.query, **(self.check.summary() if self.check else {}), "mode": self.mode, "status": self.status, "reason": _audit_token(self.reason),
                "result_count": len(self.items), "superseded": self.superseded,
                "editions": [f"{e.get('doc_id')}:{e.get('edition')}:{e.get('status')}" for e in self.editions_used][:6],
                "retrieval": {k: _audit_token(v) for k, v in (self.retrieval or {}).items() if k in ("lexical", "structured", "vector", "rerank")},
                "latency_ms": self.latency_ms, "injection_dropped": self.injection_dropped}

    def public_items(self) -> List[Dict[str, Any]]:
        keys = ("doc_id", "edition", "year", "status", "kind", "table_id", "organism_group", "drug_class", "agent", "disk_content", "zone", "mic", "comments",
                "page_start", "page_end", "citation", "snippet")
        return [{k: it.get(k) for k in keys} for it in self.items]

    def citations(self) -> List[str]:
        return [it["citation"] for it in self.items if it.get("citation")]


# ====================================================================================================================== result validation + scrubbing
_TABLE_ID = re.compile(r"^\d{1,2}[A-Z]?(?:-\d{1,2})?$")
_SHORT_VALUE = re.compile(r"^[\w ./<>=≥≤–\-+()%,:µμ]{0,40}$", re.UNICODE)


def _txt(v: Any, limit: int) -> str:
    from app.llm.lit_search import clean_text
    return clean_text(v, limit)


def _val(v: Any) -> str:
    s = _txt(v, 40)
    return s if _SHORT_VALUE.match(s) else ""


def _int(v: Any, lo: int = 0, hi: int = 100000) -> Optional[int]:
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        return None
    return v


def normalise_item(raw: Any) -> Optional[Dict[str, Any]]:
    """One result from the KB (remote JSON or kb_core) -> a clean dict with known keys only, or None.  Citation rebuilt from validated fields."""
    if not isinstance(raw, dict):
        return None
    year = _int(raw.get("year"), 1900, 2100)
    ps, pe = _int(raw.get("page_start"), 1, 100000), _int(raw.get("page_end"), 1, 100000)
    doc_id = _txt(raw.get("doc_id"), 64)
    edition = _txt(raw.get("edition"), 60)
    if not doc_id or not edition or year is None or ps is None:
        return None
    pe = pe if pe is not None and pe >= ps else ps
    kind = raw.get("kind") if raw.get("kind") in ("table_row", "prose", "table_note") else "prose"
    table_id = str(raw.get("table_id") or "")
    table_id = table_id if _TABLE_ID.match(table_id) else ""
    status = raw.get("status") if raw.get("status") in ("current", "superseded") else "superseded"     # unknown -> warn (fail safe)
    it: Dict[str, Any] = {"doc_id": doc_id, "edition": edition, "year": year, "status": status, "kind": kind, "table_id": table_id,
                          "organism_group": _txt(raw.get("organism_group"), 160), "drug_class": _txt(raw.get("drug_class"), 120),
                          "agent": _txt(raw.get("agent"), 120), "page_start": ps, "page_end": pe, "section": _txt(raw.get("section"), 120),
                          "disk_content": "", "zone": {}, "mic": {}, "comments": [], "snippet": ""}
    if kind == "table_row":
        it["disk_content"] = _val(raw.get("disk_content"))
        for k in ("zone", "mic"):
            src = raw.get(k) if isinstance(raw.get(k), dict) else {}
            it[k] = {c: _val(src.get(c)) for c in ("S", "I", "R")}
        for c in (raw.get("comments") or [])[:8] if isinstance(raw.get("comments"), list) else []:
            if isinstance(c, dict) and _int(c.get("ref"), 0, 999) is not None:
                it["comments"].append({"ref": c["ref"], "text": _txt(c.get("text"), COMMENT_MAX)})
        if not it["agent"]:
            return None
    else:
        it["snippet"] = _txt(raw.get("text") or raw.get("snippet"), SNIPPET_MAX)
        if not it["snippet"]:
            return None
    cn = _txt(raw.get("citation_name"), 60)
    name = cn if cn and re.fullmatch(r"[\w .\-]{2,60}", cn) else kb_core.citation_name(doc_id)
    it["citation_name"] = name
    it["citation"] = kb_core.make_citation({"citation_name": name, "edition": edition, "year": year}, table_id or None, ps, pe, it["section"] or None)
    return it


def _scrub(item: Dict[str, Any]) -> Tuple[Dict[str, Any], int]:
    """Short structured fields: injection RULES (the learned classifier misfires on short technical strings, see lit_search._scrub_item).
    Comments / prose: rules + classifier (sanitize_untrusted).  A flagged field becomes the scrubber placeholder.  Fails closed."""
    from app.guardrails.untrusted import PLACEHOLDER, is_injection, sanitize_untrusted
    dropped: List[str] = []
    try:
        out = dict(item)
        for k in ("agent", "organism_group", "drug_class", "section", "edition"):
            bad, _ = is_injection(item.get(k) or "", use_classifier=False)
            if bad:
                dropped.append(k)
                out[k] = PLACEHOLDER
        if item.get("snippet"):
            out["snippet"] = sanitize_untrusted({"snippet": item["snippet"]}, dropped)["snippet"]
        if item.get("comments"):
            texts = sanitize_untrusted({"c": [c["text"] for c in item["comments"]]}, dropped)["c"]
            out["comments"] = [{"ref": c["ref"], "text": t} for c, t in zip(item["comments"], texts)]
    except Exception as exc:  # noqa: BLE001
        logger.warning("guideline result scrubbing failed (%s); free text dropped", type(exc).__name__)
        return {**item, "snippet": "", "comments": [], "organism_group": "", "drug_class": "", "section": ""}, 1
    return out, len(dropped)


# ====================================================================================================================== transports
def _key(settings: Any) -> str:
    path = str(getattr(settings, "local_kb_key_file", "") or "").strip() or str(getattr(settings, "local_llm_api_key_file", "") or "").strip()
    if not path:
        return ""
    try:
        k = Path(path).read_text(encoding="utf-8").strip()
    except OSError as exc:
        logger.warning("LOCAL_KB_KEY_FILE is not readable (%s)", type(exc).__name__)
        return ""
    if not k or any(c.isspace() for c in k) or len(k) > 512:
        logger.warning("LOCAL_KB_KEY_FILE does not hold a single token")
        return ""
    return k


class _Unavailable(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _kb_url(settings: Any) -> str:
    raw = str(getattr(settings, "local_kb_url", "") or "").strip().rstrip("/")
    try:
        p = urlsplit(raw)
    except ValueError:
        raise _Unavailable("config") from None
    if p.scheme not in ("http", "https") or not p.hostname or p.username or p.password or p.query or p.fragment:
        raise _Unavailable("config")
    base = raw[:-3] if raw.endswith("/v1") else raw
    return base + "/v1/kb/search"


async def _remote(settings: Any, body: Dict[str, Any], timeout: float, transport: Any = None) -> Dict[str, Any]:
    import httpx
    url = _kb_url(settings)
    key = _key(settings)
    headers = {"Accept": "application/json", "User-Agent": "openelis-digital-mt-kb/1.0"}
    if key:
        headers["Authorization"] = "Bearer " + key
    hx = logging.getLogger("httpx")
    if hx.level < logging.WARNING:
        hx.setLevel(logging.WARNING)
    kw: Dict[str, Any] = {"timeout": httpx.Timeout(timeout, connect=min(CONNECT_TIMEOUT, timeout)), "follow_redirects": False, "trust_env": False}
    t = transport if transport is not None else _TRANSPORT_OVERRIDE
    if t is not None:
        kw["transport"] = t
    try:
        async with httpx.AsyncClient(**kw) as client:
            resp = await client.post(url, json=body, headers=headers)
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 - class name only (text may hold the URL)
        raise _Unavailable("timeout" if "timeout" in type(exc).__name__.lower() else "connection_error") from None
    st = resp.status_code
    if st != 200:
        raise _Unavailable({401: "auth", 403: "auth", 404: "route_disabled", 429: "busy", 504: "timeout"}.get(st, "http_%dxx" % (st // 100)))
    if len(resp.content) > MAX_RESPONSE_BYTES:
        raise _Unavailable("bad_response")
    try:
        data = json.loads(resp.content.decode("utf-8", "replace"))
    except ValueError:
        raise _Unavailable("bad_response") from None
    if not isinstance(data, dict) or data.get("status") not in ("ok", "empty") or not isinstance(data.get("results"), list):
        raise _Unavailable("bad_response")
    return data


def _local(settings: Any, body: Dict[str, Any]) -> Dict[str, Any]:
    path = str(getattr(settings, "local_kb_db_path", "") or "").strip()
    try:
        conn = kb_core.open_ro(path)
    except kb_core.KBError:
        raise _Unavailable("db_missing") from None
    try:
        embedder = reranker = None
        base = str(getattr(settings, "local_kb_embed_url", "") or "").strip()
        emodel = str(getattr(settings, "local_kb_embed_model", "") or "").strip()
        rmodel = str(getattr(settings, "local_kb_rerank_model", "") or "").strip()
        tmo = min(8.0, float(getattr(settings, "local_kb_timeout_seconds", 20.0) or 20.0))
        if base and emodel:
            embedder = kb_core.HttpEmbedder(base, emodel, _key(settings), timeout=tmo)
        if base and rmodel:
            reranker = kb_core.HttpReranker(base, rmodel, _key(settings), timeout=tmo)
        return kb_core.search(conn, body["query"], doc_id=body.get("doc_id"), edition=body.get("edition"), top_k=body["top_k"], embedder=embedder,
                              reranker=reranker, embed_model=emodel)
    finally:
        conn.close()


# ====================================================================================================================== run
def _opt(v: Any) -> Optional[str]:
    if not isinstance(v, str) or not v.strip():
        return None
    s = re.sub(r"[^\w .\-()]", "", v.strip())[:64]
    return s or None


async def run(settings: Any, args: Dict[str, Any], known_identifiers: Iterable[str] = (), transport: Any = None) -> KbOutcome:
    """Sanitise -> KB (remote / local) -> validate + scrub.  Never raises."""
    from app.llm.lit_search import sanitize_query
    t0 = time.monotonic()
    if not local_kb_enabled(settings):
        return KbOutcome(status="disabled")
    mode = str(getattr(settings, "local_kb_mode", "remote") or "remote").lower()
    check = sanitize_query((args or {}).get("query"), known_identifiers)
    if check.status == "rejected":
        return KbOutcome(status="rejected", check=check, mode=mode, reason=check.reason, latency_ms=int((time.monotonic() - t0) * 1000))
    try:
        k = int(getattr(settings, "local_kb_top_k", DEFAULT_K) or DEFAULT_K)
    except (TypeError, ValueError):
        k = DEFAULT_K
    body: Dict[str, Any] = {"query": check.query[:kb_core.MAX_QUERY_CHARS], "top_k": max(1, min(HARD_MAX_K, k))}
    for key in ("doc_id", "edition"):
        v = _opt((args or {}).get(key))
        if v:
            body[key] = v
    out = KbOutcome(status="unavailable", query=check.query, check=check, mode=mode)
    timeout = max(1.0, min(60.0, float(getattr(settings, "local_kb_timeout_seconds", 20.0) or 20.0)))
    try:
        if mode == "local":
            data = await asyncio.wait_for(asyncio.to_thread(_local, settings, body), timeout=timeout)
        else:
            data = await asyncio.wait_for(_remote(settings, body, timeout, transport), timeout=timeout + 1.0)
        overrides = kb_core.parse_overrides(getattr(settings, "local_kb_superseded", ""))
        items = []
        for raw in data.get("results") or []:
            it = normalise_item(raw)
            if it is None:
                continue
            if (it["doc_id"].casefold(), kb_core.normalize_edition(it["edition"])) in overrides:
                it["status"] = "superseded"
            it, dropped = _scrub(it)
            out.injection_dropped += dropped
            items.append(it)
        out.items = items[:HARD_MAX_K]
        eds = []
        for e in data.get("editions_used") or []:
            if isinstance(e, dict):
                cn = _txt(e.get("citation_name"), 60)
                ed = {"doc_id": _txt(e.get("doc_id"), 64), "edition": _txt(e.get("edition"), 60), "year": _int(e.get("year"), 1900, 2100),
                      "citation_name": cn if cn and re.fullmatch(r"[\w .\-]{2,60}", cn) else kb_core.citation_name(_txt(e.get("doc_id"), 64)),
                      "status": e.get("status") if e.get("status") in ("current", "superseded") else "superseded"}
                if (ed["doc_id"].casefold(), kb_core.normalize_edition(ed["edition"])) in overrides:
                    ed["status"] = "superseded"
                eds.append(ed)
        out.editions_used = eds[:6]
        out.superseded = bool(data.get("superseded")) or any(e["status"] == "superseded" for e in eds) or any(i["status"] == "superseded" for i in items)
        out.retrieval = data.get("retrieval") if isinstance(data.get("retrieval"), dict) else {}
        out.status = "ok" if items else "empty"
        out.reason = "" if items else str(data.get("reason") or "no_match")[:40]
    except _Unavailable as exc:
        out.status, out.reason = "unavailable", exc.code
    except asyncio.TimeoutError:
        out.status, out.reason = "unavailable", "timeout"
    except Exception as exc:  # noqa: BLE001
        logger.warning("guideline lookup failed (%s)", type(exc).__name__)
        out.status, out.reason = "unavailable", "error"
    if out.status == "unavailable":
        logger.warning("guideline knowledge base unavailable (%s)", out.reason)
    out.latency_ms = int((time.monotonic() - t0) * 1000)
    return out


# ====================================================================================================================== rendering
def disabled_message(zh: bool) -> str:
    return "本系統目前未開放本地指引查詢。" if zh else "Local guideline lookup is not available on this system."


def _editions_label(outcome: KbOutcome) -> List[Tuple[str, Any]]:
    eds = outcome.editions_used or [{"doc_id": i["doc_id"], "citation_name": i.get("citation_name"), "edition": i["edition"], "year": i["year"],
                                     "status": i["status"]} for i in outcome.items]
    seen, out = set(), []
    for e in eds:
        lab = f"{e.get('citation_name') or kb_core.citation_name(e.get('doc_id') or '')} {e.get('edition')}" + (f" ({e['year']})" if e.get("year") else "")
        if lab not in seen:
            seen.add(lab)
            out.append((lab, e.get("status")))
    return out


def _cell(v: str) -> str:
    return v if v else "–"


def render(outcome: KbOutcome, zh: bool) -> Tuple[str, str]:
    """(lead, card).  Lead = the only text that echoes the sanitised query; card = quoted KB data (checked as a data surface)."""
    q = outcome.query
    if outcome.status == "disabled":
        return disabled_message(zh), ""
    if outcome.status == "rejected":
        return (("這個本地指引查詢的關鍵字含有可識別個人的資訊（例如姓名、編號、日期或聯絡方式），所以沒有查詢。請只用一般用語（藥名、菌名）重新提問。"
                 if zh else
                 "I did not run that guideline lookup: the search words contained details that could identify a person (such as a name, an ID number, a date "
                 "or contact details). Please try again, naming just the antibiotic and the bacterium."), "")
    if outcome.status == "unavailable":
        return (("目前無法連線到本地指引資料庫，這次沒有查到任何內容；沒有查到來源時，我不會憑記憶提供折點或指引內容。請稍後再試。"
                 if zh else
                 "The local guideline knowledge base could not be reached just now, so nothing was looked up. Without a source I will not give breakpoints or "
                 "guideline content from memory. Please try again later."), "")
    if outcome.status == "empty" or not outcome.items:
        return ((f"以「{q}」查詢：{REFUSAL_ZH}" if zh else f"Search for “{q}”: {REFUSAL_EN}"), "")
    note = ""
    if outcome.check is not None and getattr(outcome.check, "status", "") == "sanitized":
        note = "（查詢前已移除可能識別個人的字詞。）" if zh else " (Possible personal details were removed from the search words.)"
    lead = f"以下是以「{q}」在本地參考文件中查到的內容。{note}" if zh else f"Results from the locally stored reference documents for “{q}”.{note}"
    labels = _editions_label(outcome)
    lines: List[str] = []
    if outcome.superseded:
        old = ", ".join(lab for lab, st in labels if st == "superseded") or ", ".join(lab for lab, _st in labels)
        lines.append(SUPERSEDED_WARNING_ZH.format(eds=old) + "\n" + SUPERSEDED_WARNING_EN.format(eds=old))
    src = "；".join(lab for lab, _st in labels) if zh else "; ".join(lab for lab, _st in labels)
    if zh:
        lines.append(f"來源：{src}（本地參考文件）．共 {len(outcome.items)} 筆。以下內容引自文件（僅為引用資料），請務必核對原文與本實驗室作業程序；並非針對特定病人的建議。")
    else:
        lines.append(f"Source: {src} (local reference documents) · {len(outcome.items)} result(s). The text below is quoted from the document; check the "
                     "full document and your laboratory's procedures. It is not advice for a specific patient.")
    hdr = (["紙錠含量", "抑菌圈 S (mm)", "I", "R", "MIC S (µg/mL)", "I", "R"] if zh else
           ["Disk content", "Zone S (mm)", "I", "R", "MIC S (µg/mL)", "I", "R"])
    for i, it in enumerate(outcome.items, start=1):
        block: List[str] = []
        if it["kind"] == "table_row":
            ctx = " · ".join(x for x in (it.get("organism_group"), it.get("drug_class")) if x)
            block.append(f"{i}. **{it['agent']}**" + (f" — {ctx}" if ctx else ""))
            z, m = it.get("zone") or {}, it.get("mic") or {}
            block.append("| " + " | ".join(hdr) + " |")
            block.append("|" + "---|" * len(hdr))
            block.append("| " + " | ".join(_cell(x) for x in (it.get("disk_content"), z.get("S"), z.get("I"), z.get("R"), m.get("S"), m.get("I"), m.get("R"))) + " |")
            for c in it.get("comments") or []:
                if c.get("text"):
                    block.append(f"{'註' if zh else 'Comment'} ({c['ref']}): “{c['text']}”")
        else:
            title = it.get("section") or (f"Table {it['table_id']}" if it.get("table_id") else "")
            block.append(f"{i}. " + (f"**{title}**" if title else ""))
            block.append(f"“{it.get('snippet')}”")
        block.append(("出處：" if zh else "Source: ") + it["citation"] + (("（已被取代的版本）" if zh else " (superseded edition)") if it["status"] == "superseded" else ""))
        lines.append("\n".join(block))
    return lead, "\n\n".join(lines)


# ====================================================================================================================== output-side citation check
_TABLE_CIT = re.compile(r"\bTable\s+(\d{1,2}[A-Z]?(?:-\d{1,2})?)\b[^\n]{0,40}?\b(?:pp?|pages?)\.?\s*(\d{1,4})(?:\s*[-–]\s*(\d{1,4}))?", re.I)
_DOC_HINT = r"(?:CLSI|EUCAST|M\s?100|M\s?45|M\s?02|M\s?07|M\s?60|指引|guideline)"
_EDITION_CIT = re.compile(_DOC_HINT + r"[^\n.;。]{0,30}?\b(\d{1,3})(?:st|nd|rd|th)\s*(?:ed\b\.?|edition)(?:\s*\(?\s*((?:19|20)\d{2})\s*\)?)?", re.I)
_SUPPLEMENT = re.compile(r"\bM\s?100-?S(\d{2})\b", re.I)


def _allowed_sets(citations: Iterable[str], items: Iterable[Dict[str, Any]] = ()) -> Tuple[set, set]:
    tables, editions = set(), set()
    for it in items or []:
        if isinstance(it, dict):
            if it.get("table_id") and isinstance(it.get("page_start"), int):
                for p in range(it["page_start"], (it.get("page_end") or it["page_start"]) + 1):
                    tables.add((str(it["table_id"]).upper(), p))
            if it.get("edition"):
                editions.add(kb_core.normalize_edition(it["edition"]))
    for c in citations or []:
        for m in _TABLE_CIT.finditer(str(c)):
            a = int(m.group(2))
            b = int(m.group(3)) if m.group(3) else a
            for p in range(a, min(b, a + 50) + 1):
                tables.add((m.group(1).upper(), p))
        for m in re.finditer(r"\b(\d{1,3})(?:st|nd|rd|th)\s*ed", str(c), re.I):
            editions.add(str(int(m.group(1))))
    return tables, editions


def strip_unverified_guideline_citations(text: str, citations: Iterable[str] = (), items: Iterable[Dict[str, Any]] = (), zh: bool = False) -> Tuple[str, int]:
    """Guideline table / page citations and document edition strings that no lookup returned (this turn or an earlier card of the conversation) are
    replaced by a marker.  Returns (text, number removed)."""
    if not text:
        return text, 0
    tables, editions = _allowed_sets(citations, items)
    marker = "［未經查證的指引出處已移除］" if zh else "[unverified guideline citation removed]"
    n = 0

    def _tab(m: "re.Match[str]") -> str:
        nonlocal n
        a = int(m.group(2))
        b = int(m.group(3)) if m.group(3) else a
        if all((m.group(1).upper(), p) in tables for p in range(a, min(b, a + 50) + 1)):
            return m.group(0)
        n += 1
        return marker

    def _ed(m: "re.Match[str]") -> str:
        nonlocal n
        if str(int(m.group(1))) in editions:
            return m.group(0)
        n += 1
        return marker

    out = _TABLE_CIT.sub(_tab, text)
    out = _EDITION_CIT.sub(_ed, out)
    out = _SUPPLEMENT.sub(_ed, out)
    return out, n


def history_citations(rows: Iterable[Any]) -> Tuple[List[str], List[Dict[str, Any]]]:
    """Citations / items of earlier answer cards in the conversation (structured_payload.guideline.items of stored assistant messages)."""
    cits: List[str] = []
    items: List[Dict[str, Any]] = []
    for r in rows or []:
        sp = getattr(r, "structured_payload", None) or {}
        g = sp.get("guideline") if isinstance(sp, dict) else None
        for it in (g or {}).get("items") or [] if isinstance(g, dict) else []:
            if isinstance(it, dict):
                items.append(it)
                if it.get("citation"):
                    cits.append(str(it["citation"]))
    return cits, items
