"""lit-search 1214: literature / guideline lookup for the Digital MT (PubMed E-utilities + Europe PMC).  Operator doc: docs/digital-employee/lit_search_1214_v1.md.

Flow (driven by the orchestrator when the model calls ``search_literature`` and LIT_SEARCH_ENABLED is true):

  1. ``sanitize_query``: the query the model proposed is NEVER sent as it is.  NFKC + control characters removed; then the existing detectors strip identifiers
     (app.core.privacy.PHIRedactor, app.privacy.safe_harbor patterns, the output guard's record-reference shape, app.guardrails.units identifier tokens,
     app.analytics.entity_check patient / specimen entities) plus name heuristics, 5+ digit runs, URLs and identifiers seen in the user's own message.
     A character allow-list and a 200-character cap follow.  Mostly identifiers (or nothing medical left) -> REJECTED (nothing is sent).
  2. ``LitSearchClient``: HTTPS GET to two hard-coded hosts only (eutils.ncbi.nlm.nih.gov, www.ebi.ac.uk), TLS verified, no redirects (every request hop is
     re-checked by an event hook), environment proxies ignored (optional LIT_SEARCH_HTTPS_PROXY only), process-wide rate limiter per host (NCBI: <= 3/s,
     <= 10/s with an API key), connect 5 s, whole search LIT_SEARCH_TIMEOUT_SECONDS, one short back-off retry after HTTP 429, TTL cache.
  3. Results are untrusted: HTML / URLs / markdown control characters removed, length-capped, scrubbed with app.guardrails.untrusted.sanitize_untrusted and
     rendered as quoted data in a deterministic answer card (the orchestrator has no second model turn: tool results are rendered, not summarised).
  4. ``strip_unverified_citations``: PMIDs / DOIs in a reply that no lookup returned are removed.

Never logged / audited / returned: the raw model query, the user's text, the NCBI API key, request URLs, exception texts.
"""
from __future__ import annotations

import asyncio
import html
import json
import logging
import re
import threading
import time
import unicodedata
import xml.etree.ElementTree as ET
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple
from urllib.parse import urlsplit

from app.llm.base import LIT_SEARCH_TOOL_NAME, lit_search_enabled

logger = logging.getLogger(__name__)

TOOL_NAME = LIT_SEARCH_TOOL_NAME
PUBLIC_LABEL = "literature"
TOOL_ID = "openelis-digital-mt"                  # NCBI etiquette "tool" parameter
ALLOWED_HOSTS = frozenset({"eutils.ncbi.nlm.nih.gov", "www.ebi.ac.uk"})
EUTILS_BASE = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
EPMC_SEARCH = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
PUBMED_LINK = "https://pubmed.ncbi.nlm.nih.gov/{pmid}/"
EPMC_LINK = "https://europepmc.org/article/{src}/{id}"
KNOWN_SOURCES = ("pubmed", "europepmc")
MAX_QUERY_CHARS = 200
HARD_MAX_RESULTS = 8
DEFAULT_MAX_RESULTS = 5
ABSTRACT_MAX_CHARS = 700
TITLE_MAX_CHARS = 300
CONNECT_TIMEOUT = 5.0
MAX_BODY_BYTES = 2_000_000
CACHE_MAX_ENTRIES = 128
RETRY_429_MAX_WAIT = 2.0
NCBI_RATE_NO_KEY = 3.0
NCBI_RATE_WITH_KEY = 10.0


# ====================================================================================================================== 1. query sanitiser
@dataclass
class QueryCheck:
    status: str                                   # clean | sanitized | rejected
    query: str                                    # what may be sent ("" when rejected)
    removed: Dict[str, int] = field(default_factory=dict)       # category -> count (never the values)
    reason: str = ""

    def summary(self) -> Dict[str, Any]:
        return {"query_status": self.status, "removed": dict(sorted(self.removed.items())), "reason": self.reason}


# Safe Harbor category -> our category name (P / Q are biometric words, not identifiers in a query)
_SH_CATEGORY = {"A": "name", "B": "address", "C": "date", "D": "phone", "E": "phone", "F": "email", "G": "national_id", "H": "mrn", "I": "id", "J": "id",
                "K": "id", "L": "id", "M": "id", "N": "url", "O": "ip", "R": "id"}
_REDACTOR_CATEGORY = {"PATIENT": "name", "ID": "id", "PHONE": "phone", "EMAIL": "email", "DOB": "date"}
# categories that are personal data (anything else removed is cosmetic: control characters, truncation)
IDENTIFIER_CATEGORIES = frozenset({"name", "address", "date", "phone", "email", "national_id", "mrn", "id", "url", "ip", "accession", "long_number", "known_identifier"})

_CTRL = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_URLISH = re.compile(r"\b(?:https?|ftp)://\S+|\bwww\.\S+", re.I)
# standard / strain / code-system references are not identifiers ("ISO 15189", "CLSI M100", "ATCC 25922", "ICD-10")
_PROTECT = re.compile(r"\b(?:ISO|IEC|EN|CLSI|ATCC|NCTC|DSM|ICD|LOINC|SNOMED)[\s\-]?[A-Z]?\d{1,6}(?:[.:\-]\d{1,4})*\b", re.I)
_HONORIFIC = re.compile(r"\b(?:Mr|Mrs|Ms|Miss|Mx|Dr|Prof|Sir|Madam|Mme|Mlle)\.?\s+[A-Z][\w'’\-]+(?:\s+[A-Z][\w'’\-]+)?")
_CAP_RUN = re.compile(r"\b[A-Z][a-z]{1,20}(?:[ \t]+[A-Z][a-z]{1,20})*(?:['’]s\b)?")
_ZH_NAME = re.compile(r"[一-鿿]{1,3}(?:老先生|老太太|先生|小姐|女士|太太|阿姨|伯伯|爺爺|奶奶)|(?:姓名|名字|名叫|叫做)\s*[:：]?\s*[一-鿿]{2,4}|(?:病人|病患|患者|個案)\s*[:：]\s*[一-鿿]{2,4}")
# common given names / romanised surnames: one of them inside a run of capitalised words makes the run name-like ("Mary Lin", "Wei Chen")
_GIVEN = frozenset("""
john mary james robert michael william david richard joseph thomas charles christopher daniel matthew anthony mark donald steven paul andrew joshua kenneth kevin
brian george timothy ronald edward jason jeffrey ryan jacob gary nicholas eric jonathan stephen larry justin scott brandon benjamin samuel gregory alexander frank
patrick raymond jack dennis jerry tyler aaron jose adam nathan henry douglas zachary peter kyle noah ethan jeremy walter christian keith roger terry austin sean
gerald carl harold dylan arthur lawrence jordan jesse bryan billy bruce gabriel joe logan albert alan eugene russell vincent philip bobby johnny bradley martin
patricia jennifer linda elizabeth barbara susan jessica sarah karen lisa nancy betty sandra margaret ashley kimberly emily donna michelle carol amanda melissa
deborah stephanie dorothy rebecca sharon laura cynthia amy kathleen angela shirley brenda emma anna pamela nicole samantha katherine christine helen debra rachel
carolyn janet maria catherine heather diane olivia julie joyce victoria ruth virginia lauren kelly christina joan evelyn judith andrea hannah megan cheryl
jacqueline martha madison teresa gloria sara janice kathryn abigail sophia frances jean alice judy isabella julia grace amber denise danielle marilyn beverly
charlotte natalie theresa diana brittany doris kayla alexis lori marie smith johnson williams brown jones miller davis garcia rodriguez lee
wei ming hui jun yan ying hong mei ling chen lin wang zhang liu huang yang zhao zhou xu sun zhu guo gao luo zheng liang xie tang feng deng cao peng zeng xiao
tian dong yuan pan cai jiang du cheng shen yao cui zhong chang chung tsai hsu kuo hsieh tseng
""".split())
_LONG_DIGITS = re.compile(r"(?<![\d])\d(?:[\-\s]?\d){4,}(?![\d])")
_ID_LABELS = re.compile(r"\b(?:d\.?o\.?b\.?|mrn|ssn|date\s+of\s+birth|birth\s*date|accession\s*(?:number|no\.?|#)?|chart\s*(?:no\.?|number)|phone|e-?mail|tel)(?!\w)"
                        r"|病歷號碼?|身分證(?:字號)?|出生日期|生日|電話|地址|檢體編號", re.I)
_YEAR_RANGE = re.compile(r"^(?:19|20)\d{2}\s*-\s*(?:19|20)\d{2}$")
_ALLOWED_CHARS = re.compile(r"[^\w\s\-+/().,:;'’%&]", re.UNICODE)
_TERM = re.compile(r"[^\W\d_]{2,}|[一-鿿]{2,}", re.UNICODE)
# words that carry no medical content on their own (a query made only of these is not worth sending)
_GENERIC = frozenset("""
a an the of and or for in on at to by with without from about into vs versus what which how is are was were be latest new newest recent current recently update updated
guideline guidelines recommendation recommendations evidence literature study studies review reviews article articles paper papers publication publications
patient patients result results test tests testing lab laboratory value values level levels search find show me please my our his her their its this that
最新 指引 指南 文獻 研究 建議 病人 病患 患者 結果 檢驗 的 和 與
""".split())
# capitalised words that are not personal names (medical / organisational vocabulary and common eponyms); a run of >= 2 OTHER capitalised words is name-like
_CAP_OK = frozenset("""
american association college society societies world health organization organisation national institute institutes international european federation
clinical laboratory laboratories standards standard committee commission council centers center centre control prevention food drug administration agency
academy board joint task force preventive services kidney disease diseases improving global outcomes initiative heart lung blood cancer diabetes endocrine
infectious infection chemistry medicine medical pathology pathologists microbiology hematology haematology immunology transfusion surviving sepsis campaign
guideline guidelines consensus statement recommendation recommendations update review systematic meta analysis practice evidence based quality management
united states kingdom britain british canadian canada australian australia japanese japan chinese china taiwan taiwanese korean korea indian india german
france french spanish italian asia asian pacific africa african latin europe north south east west general primary emergency intensive critical care
hemoglobin haemoglobin glycated glucose insulin plasma serum urine stool culture sensitivity susceptibility antimicrobial resistance testing test tests
gram stain negative positive acid fast type types human virus viral bacteria bacterial fungal acute chronic syndrome deficiency disorder anemia anaemia
latest new current recent annual summary report reports diagnostic diagnosis criteria screening management treatment therapy monitoring reference interval
interim final draft version edition part section chapter appendix table figure and of for the in on with to a an by
is are was were what which how why when where who whose does do did can could should would will please find show tell give list search look summarise
summarize compare explain any my our your guided based associated related point care rapid early late adult adults child children pediatric paediatric
neonatal maternal pregnancy pregnant elderly older male female""".split()) | frozenset("""
hashimoto crohn addison cushing parkinson alzheimer hodgkin graves huntington kaposi raynaud sjogren sjögren bell tourette gaucher fabry pompe wilms burkitt
waldenstrom waldenström kawasaki hirschsprung meniere ménière paget barrett behcet behçet whipple duchenne bartter gilbert glanzmann willebrand fanconi marfan
ehlers danlos klinefelter patau tay sachs niemann pick hurler krabbe lyme chagas guillain barre barré bence coombs ziehl neelsen wright giemsa papanicolaou
westergren wintrobe friedewald cockcroft gault kirby bauer mueller hinton thayer lowenstein löwenstein jensen macconkey sabouraud romanowsky levey jennings
westgard youden kaplan meier bland altman cohen pearson spearman bayes bayesian poisson gaussian wilson down still conn christmas turner hunter
clostridioides clostridium difficile staphylococcus streptococcus escherichia klebsiella pseudomonas acinetobacter enterococcus mycobacterium candida
""".split())
_MED_SUFFIX = re.compile(r"(?:ology|ologies|itis|emia|aemia|osis|oses|ase|ases|ine|ines|in|ins|ide|ides|ate|ates|oma|omas|pathy|uria|algia|ectomy|scopy|gram|graphy|ism|ia|ic|al|ary|ous|ion|ions|ment|ity|ance|ence|ive)$", re.I)


def _medical_word(w: str) -> bool:
    lw = w.lower()
    return lw in _CAP_OK or (len(w) >= 6 and lw not in _GIVEN and bool(_MED_SUFFIX.search(w)))


def _nfkc(text: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFKC", text) if unicodedata.category(ch) not in ("Cf", "Co", "Cs"))


def _name_like_runs(text: str) -> List[Tuple[int, int]]:
    """Spans of name-like capitalised words: honorific + name, a possessive capitalised run ("John Smith's"), or >= 2 capitalised words outside the vocabulary."""
    spans: List[Tuple[int, int]] = [m.span() for m in _HONORIFIC.finditer(text)]
    for m in _CAP_RUN.finditer(text):
        run = m.group(0)
        possessive = bool(re.search(r"['’]s$", run))
        words = list(re.finditer(r"[A-Z][a-z]{1,20}", run))
        unknown = [w for w in words if not _medical_word(w.group(0))]
        given = any(w.group(0).lower() in _GIVEN for w in words)
        if possessive and unknown and len(unknown) == len(words):
            spans.append(m.span())                                       # "John Smith's" / "Smith's" (not "Hashimoto's": an eponym in the vocabulary)
        elif len(words) >= 2 and (len(unknown) >= 2 or (unknown and given)):
            for w in words:
                if _medical_word(w.group(0)) and w.group(0).lower() not in _GIVEN:
                    continue
                spans.append((m.start() + w.start(), m.start() + w.end()))
            if possessive:
                spans.append((m.end() - 2, m.end()))
    return spans


def _identifier_spans(text: str) -> List[Tuple[int, int, str]]:
    """(start, end, category) of every identifier the existing detectors (+ the name / digit heuristics) find in ``text``."""
    from app.analytics.entity_check import extract_entities
    from app.core.privacy import PHIRedactor
    from app.guardrails.units import _IDENT_TOKEN
    from app.privacy import safe_harbor as sh
    from app.privacy.output_guard import _REF_RX

    out: List[Tuple[int, int, str]] = []
    red = PHIRedactor()
    for rx, cat in ((red.EMAIL_RE, "email"), (red.NATIONAL_ID_RE, "national_id")):
        out += [(m.start(), m.end(), cat) for m in rx.finditer(text)]
    out += [(m.start(2), m.end(2), "date") for m in red.DOB_RE.finditer(text)]
    for m in red.PATIENT_NAME_RE.finditer(text):
        g = 2 if m.group(2) else 4
        if m.group(g):
            out.append((m.start(g), m.end(g), "name"))
    out += [(m.start(), m.end(), "phone") for m in red.PHONE_RE.finditer(text) if sum(c.isdigit() for c in m.group(0)) >= 8]
    for cat, rx, validator in sh._PATTERNS:                              # Safe Harbor shapes (dates, phones, e-mail, URL, MRN / account / accession labels, IP ...)
        if cat not in _SH_CATEGORY:
            continue
        for m in rx.finditer(text):
            if validator is None or validator(m):
                out.append((m.start(), m.end(), _SH_CATEGORY[cat]))
    out += [(m.start(), m.end(), "accession") for m in _REF_RX.finditer(text)]                 # output guard record-reference shape (SIM26-000123, INF000123 ...)
    out += [(m.start(), m.end(), "id") for m in _IDENT_TOKEN.finditer(text)]                   # guardrails identifier tokens (7+ digits, national id ...)
    for ent in extract_entities(text):                                                        # "patient 12345", "accession SYN-ACC-1", bare record codes
        if ent.kind in ("patient", "sample") or (ent.kind == "code" and (sum(c.isdigit() for c in ent.value) >= 4 or ent.value.count("-") >= 2)):
            for m in re.finditer(re.escape(ent.value), text):
                out.append((m.start(), m.end(), "accession" if ent.kind != "patient" else "id"))
    out += [(m.start(), m.end(), "url") for m in _URLISH.finditer(text)]
    out += [(a, b, "name") for a, b in _name_like_runs(text)]
    out += [(m.start(), m.end(), "name") for m in _ZH_NAME.finditer(text)]
    for m in _LONG_DIGITS.finditer(text):
        if not _YEAR_RANGE.match(m.group(0)):
            out.append((m.start(), m.end(), "long_number"))
    return out


def identifiers_in(text: str) -> List[str]:
    """Identifier values found in the user's own message (names, ids, contact data): stripped from the query even when the model lower-cases them."""
    if not text:
        return []
    t = _PROTECT.sub(lambda m: " " * len(m.group(0)), _nfkc(str(text))[:4000])         # "ISO 15189" is not an identifier
    vals = []
    for a, b, cat in _identifier_spans(t):
        v = re.sub(r"['’]s$", "", t[a:b].strip()).strip(" ,.;:")
        if cat in IDENTIFIER_CATEGORIES and len(v) >= 3:
            vals.append(v)
    return sorted(set(vals), key=len, reverse=True)[:40]


def sanitize_query(raw: Any, known_identifiers: Iterable[str] = ()) -> QueryCheck:
    """The only path from a model-proposed query to an outbound request.  Never raises."""
    if not isinstance(raw, str) or not raw.strip():
        return QueryCheck("rejected", "", {}, "empty")
    removed: Dict[str, int] = {}

    def bump(cat: str, n: int = 1) -> None:
        removed[cat] = removed.get(cat, 0) + n

    text = raw[:2000]
    if len(text) < len(raw):
        bump("truncated")
    n_ctrl = len(_CTRL.findall(text))
    if n_ctrl:
        bump("control", n_ctrl)
        text = _CTRL.sub(" ", text)
    text = _nfkc(text)

    def nonspace(s: str) -> int:
        return len(re.sub(r"\s", "", s))
    original_len = nonspace(text)

    # protected standard references ("ISO 15189") are kept out of the identifier detectors (restored afterwards)
    protected: List[str] = []

    def _protect(m: "re.Match[str]") -> str:
        if len(protected) >= 26:
            return m.group(0)
        protected.append(m.group(0))
        return f" PROTECTEDREF{chr(65 + len(protected) - 1)} "
    text = _PROTECT.sub(_protect, text)
    before_len = nonspace(text)

    # identifiers the user typed (the model may have copied them in any case)
    for val in known_identifiers or ():
        v = str(val or "").strip()
        if len(v) < 3:
            continue
        rx = re.compile(r"(?<!\w)" + r"\s*".join(re.escape(p) for p in v.split()) + r"(?:['’]s)?(?!\w)", re.I)
        text, n = rx.subn(" ", text)
        if n:
            bump("known_identifier", n)

    spans = [(a, b, cat) for a, b, cat in _identifier_spans(text) if "PROTECTEDREF" not in text[a:b]]
    if spans:
        mask = [False] * len(text)
        seen_spans = set()
        for a, b, cat in spans:
            if (a, b) not in seen_spans:
                seen_spans.add((a, b))
                bump(cat)
            for i in range(a, b):
                mask[i] = True
        text = "".join(" " if mask[i] else ch for i, ch in enumerate(text))
    if any(k in IDENTIFIER_CATEGORIES for k in removed):
        text = _ID_LABELS.sub(" ", text)                                  # "DOB", "MRN" ... left behind by a removed value
    removed_chars = before_len - nonspace(text)
    for i, ref in enumerate(protected):
        text = text.replace(f"PROTECTEDREF{chr(65 + i)}", ref)
    text = _ALLOWED_CHARS.sub(" ", text)
    text = re.sub(r"(?<!\w)['’]s\b", " ", text)                            # a possessive left behind by a removed name
    text = re.sub(r"\s+", " ", text).strip(" ,.;:-/")
    if len(text) > MAX_QUERY_CHARS:
        cut = text[:MAX_QUERY_CHARS]
        text = (cut.rsplit(" ", 1)[0] if " " in cut else cut).strip()
        bump("truncated")

    terms = [t for t in _TERM.findall(text) if t.lower() not in _GENERIC]
    ident = {k: v for k, v in removed.items() if k in IDENTIFIER_CATEGORIES}
    kept_len = len(re.sub(r"\s", "", text))
    if not text or not terms:
        return QueryCheck("rejected", "", removed, "no_medical_terms" if ident else "empty")
    if ident and (removed_chars >= kept_len or kept_len < 0.4 * max(1, original_len)):
        return QueryCheck("rejected", "", removed, "mostly_identifiers")
    if removed:
        return QueryCheck("sanitized", text, removed, "identifiers_removed" if ident else "normalised")
    return QueryCheck("clean", text, {}, "")


# ====================================================================================================================== 2. untrusted result text
_TAG = re.compile(r"</?[A-Za-z][A-Za-z0-9:\-]*(?:\s[^<>]*)?/?>")
_MD_CTRL = re.compile(r"[\[\]`|#*_~\\]")


def clean_text(value: Any, limit: int) -> str:
    """Result text from a source: HTML tags / entities, URLs, control and markdown characters removed, whitespace collapsed, cut at a word boundary."""
    if value is None:
        return ""
    s = value if isinstance(value, str) else str(value)
    s = _TAG.sub(" ", s[:20000])
    s = html.unescape(s)
    s = _TAG.sub(" ", s)                                                  # entity-encoded tags
    s = _CTRL.sub(" ", _nfkc(s))
    s = _URLISH.sub(" ", s)
    s = re.sub(r"\b[\w.\-]+\.(?:com|org|net|io|info|ru|cn|xyz|top)(?:/\S*)?", " ", s, flags=re.I)        # bare domains
    s = _MD_CTRL.sub(" ", s)
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r" ([.,;:])(?=\s|$)", r"\1", s)                              # "markup ." left by a removed tag
    if len(s) > limit:
        cut = s[:limit]
        s = (cut.rsplit(" ", 1)[0] if " " in cut[limit // 2:] else cut).rstrip(" ,;:.") + "…"
    return s


_MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), start=1)}


def format_pub_date(raw: Any) -> str:
    """'2024 Mar 15' / '2023 Nov-Dec' / '2024/03/15 00:00' / '2024-03-15' / '2024' -> 'YYYY-MM-DD' | 'YYYY-MM' | 'YYYY' ('' when unreadable)."""
    s = clean_text(raw, 60)
    m = re.match(r"^((?:19|20)\d{2})[-/.](\d{1,2})(?:[-/.](\d{1,2}))?", s)
    if m:
        y, mo, d = m.group(1), int(m.group(2)), m.group(3)
        if 1 <= mo <= 12:
            return f"{y}-{mo:02d}-{int(d):02d}" if d and 1 <= int(d) <= 31 else f"{y}-{mo:02d}"
        return y
    m = re.match(r"^((?:19|20)\d{2})\s+([A-Za-z]{3})[A-Za-z]*\.?(?:\s*[-/]\s*[A-Za-z]{3}[A-Za-z]*)?(?:\s+(\d{1,2}))?\b", s)
    if m and m.group(2).lower() in _MONTHS:
        mo = _MONTHS[m.group(2).lower()]
        d = m.group(3)
        return f"{m.group(1)}-{mo:02d}-{int(d):02d}" if d and 1 <= int(d) <= 31 else f"{m.group(1)}-{mo:02d}"
    m = re.match(r"^((?:19|20)\d{2})\b", s)
    return m.group(1) if m else ""


def _authors(names: Sequence[str]) -> str:
    names = [clean_text(n, 80) for n in names if n and str(n).strip()]
    if not names:
        return ""
    return names[0] + (" et al." if len(names) > 1 else "")


_PMID_OK = re.compile(r"^\d{1,9}$")
_DOI_OK = re.compile(r"^10\.\d{4,9}/[^\s\"'<>]{1,200}$")


def _doi(value: Any) -> str:
    v = str(value or "").strip()
    v = re.sub(r"^(?:doi:\s*|https?://(?:dx\.)?doi\.org/)", "", v, flags=re.I).rstrip(".,;")
    return v if _DOI_OK.match(v) else ""


# ====================================================================================================================== 3. parsers (synthetic fixtures in the tests)
def parse_esearch(data: Any) -> List[str]:
    ids = ((data or {}).get("esearchresult") or {}).get("idlist") or [] if isinstance(data, dict) else []
    return [str(i) for i in ids if _PMID_OK.match(str(i))]


def parse_esummary(data: Any) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    res = (data or {}).get("result") if isinstance(data, dict) else None
    if not isinstance(res, dict):
        return out
    for uid in res.get("uids") or []:
        rec = res.get(str(uid))
        if not isinstance(rec, dict) or not _PMID_OK.match(str(uid)):
            continue
        doi = ""
        for aid in rec.get("articleids") or []:
            if isinstance(aid, dict) and str(aid.get("idtype") or "").lower() == "doi":
                doi = _doi(aid.get("value"))
        if not doi:
            doi = _doi(re.sub(r"^doi:\s*", "", str(rec.get("elocationid") or ""), flags=re.I))
        pub_types = [str(p) for p in (rec.get("pubtype") or []) if isinstance(p, str)]
        out[str(uid)] = {
            "pmid": str(uid), "doi": doi,
            "title": clean_text(rec.get("title"), TITLE_MAX_CHARS),
            "journal": clean_text(rec.get("fulljournalname") or rec.get("source"), 200),
            "pub_date": format_pub_date(rec.get("pubdate")) or format_pub_date(rec.get("sortpubdate")) or format_pub_date(rec.get("epubdate")),
            "authors": _authors([a.get("name") for a in (rec.get("authors") or []) if isinstance(a, dict) and a.get("authtype", "Author") == "Author"]),
            "pub_types": pub_types[:6], "source": "pubmed", "preprint": any("preprint" in p.lower() for p in pub_types),
        }
    return out


def parse_efetch_abstracts(xml_text: Any) -> Dict[str, str]:
    """PMID -> abstract (labelled sections joined).  Malformed / entity-declaring / oversized XML -> {} (results are shown without abstracts)."""
    if isinstance(xml_text, bytes):
        xml_text = xml_text.decode("utf-8", "replace")
    if not isinstance(xml_text, str) or not xml_text.strip() or len(xml_text) > MAX_BODY_BYTES or "<!ENTITY" in xml_text.upper():
        return {}
    try:
        root = ET.fromstring(xml_text.encode("utf-8"))
    except (ET.ParseError, ValueError):
        return {}
    out: Dict[str, str] = {}
    for art in root.iter("PubmedArticle"):
        pmid = (art.findtext("./MedlineCitation/PMID") or "").strip()
        if not _PMID_OK.match(pmid):
            continue
        parts = []
        for ab in art.iter("AbstractText"):
            txt = " ".join("".join(ab.itertext()).split())
            if not txt:
                continue
            label = (ab.get("Label") or "").strip()
            parts.append(f"{label}: {txt}" if label else txt)
        if parts:
            out[pmid] = " ".join(parts)
    return out


def parse_europepmc(data: Any) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    results = (((data or {}).get("resultList") or {}).get("result") or []) if isinstance(data, dict) else []
    for rec in results:
        if not isinstance(rec, dict):
            continue
        pmid = str(rec.get("pmid") or "").strip()
        pmid = pmid if _PMID_OK.match(pmid) else ""
        src = str(rec.get("source") or "").upper()
        rid = str(rec.get("id") or "").strip()
        ptl = rec.get("pubTypeList") or {}
        pts = ptl.get("pubType") if isinstance(ptl, dict) else None
        pub_types = [pts] if isinstance(pts, str) else [str(p) for p in (pts or []) if isinstance(p, str)]
        ji = rec.get("journalInfo")
        jj = ji.get("journal") if isinstance(ji, dict) else None
        journal = rec.get("journalTitle") or (jj.get("title") if isinstance(jj, dict) else "") or ""
        authors_s = str(rec.get("authorString") or "")
        out.append({
            "pmid": pmid, "doi": _doi(rec.get("doi")),
            "title": clean_text(rec.get("title"), TITLE_MAX_CHARS),
            "journal": clean_text(journal, 200),
            "pub_date": format_pub_date(rec.get("firstPublicationDate")) or format_pub_date(rec.get("pubYear")),
            "authors": _authors([a for a in re.split(r",\s*", authors_s.rstrip(".")) if a]),
            "pub_types": pub_types[:6], "source": "europepmc",
            "preprint": src == "PPR" or any("preprint" in p.lower() for p in pub_types),
            "abstract": str(rec.get("abstractText") or ""),
            "_epmc": (src, rid) if src in ("MED", "PMC", "PPR", "AGR", "CBA", "CTX", "ETH", "HIR", "PAT") and re.fullmatch(r"[A-Za-z0-9]{1,20}", rid or "") else None,
        })
    return out


def _link(item: Dict[str, Any]) -> str:
    """The only URLs a result may carry are the ones built here: PubMed by PMID, else Europe PMC by (source, id)."""
    if item.get("pmid"):
        return PUBMED_LINK.format(pmid=item["pmid"])
    ep = item.get("_epmc")
    if ep:
        return EPMC_LINK.format(src=ep[0], id=ep[1])
    return ""


def _is_guideline(pub_types: Sequence[str]) -> bool:
    return any(re.search(r"guideline|consensus development", p, re.I) for p in pub_types or [])


# ====================================================================================================================== 4. rate limiter + cache
class RateLimiter:
    """Reserves start times at least 1/rate apart (process-wide, thread-safe, works across event loops)."""

    def __init__(self) -> None:
        self._next = 0.0
        self._lock = threading.Lock()

    async def wait(self, rate: float) -> None:
        interval = 1.0 / max(0.1, float(rate))
        with self._lock:
            now = _now()
            start = max(now, self._next)
            self._next = start + interval
        if start > now:
            await _sleep(start - now)


def _now() -> float:
    return time.monotonic()


async def _sleep(seconds: float) -> None:
    await asyncio.sleep(seconds)


_LIMITERS: Dict[str, RateLimiter] = {h: RateLimiter() for h in ALLOWED_HOSTS}


class TTLCache:
    def __init__(self, max_entries: int = CACHE_MAX_ENTRIES) -> None:
        self.max_entries = max_entries
        self._d: "OrderedDict[Tuple, Tuple[float, Any]]" = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: Tuple) -> Any:
        with self._lock:
            hit = self._d.get(key)
            if hit is None:
                return None
            if hit[0] < _now():
                self._d.pop(key, None)
                return None
            self._d.move_to_end(key)
            return hit[1]

    def put(self, key: Tuple, value: Any, ttl: float) -> None:
        if ttl <= 0:
            return
        with self._lock:
            self._d[key] = (_now() + ttl, value)
            self._d.move_to_end(key)
            while len(self._d) > self.max_entries:
                self._d.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._d.clear()


CACHE = TTLCache()


# ====================================================================================================================== 5. HTTP client
class _SourceError(Exception):
    """A source could not be used.  ``code`` is a fixed status word (never an exception text / URL)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class EgressRefused(_SourceError):
    pass


def check_egress_url(url: Any) -> None:
    """Only https://<allowed host>[:443]/... without user info.  Raises EgressRefused otherwise."""
    try:
        parts = urlsplit(str(url))
        host = (parts.hostname or "").lower()
        port = parts.port
    except ValueError:
        raise EgressRefused("egress_refused") from None
    if parts.scheme != "https" or host not in ALLOWED_HOSTS or parts.username or parts.password or port not in (None, 443):
        raise EgressRefused("egress_refused")


def load_ncbi_api_key(settings: Any) -> str:
    """LIT_SEARCH_NCBI_API_KEY_FILE -> key (stripped).  Unreadable / empty -> "" with one WARNING that names neither the key nor its contents."""
    path = str(getattr(settings, "lit_search_ncbi_api_key_file", "") or "").strip()
    if not path:
        return ""
    try:
        key = Path(path).read_text(encoding="utf-8").strip()
    except OSError as exc:
        logger.warning("LIT_SEARCH_NCBI_API_KEY_FILE is not readable (%s); searching without an API key", type(exc).__name__)
        return ""
    if not re.fullmatch(r"[A-Za-z0-9]{8,80}", key):
        logger.warning("LIT_SEARCH_NCBI_API_KEY_FILE does not hold a usable key; searching without an API key")
        return ""
    return key


def parse_sources(raw: Any) -> List[str]:
    out: List[str] = []
    for s in re.split(r"[,\s]+", str(raw or "")):
        s = s.strip().lower().replace("-", "").replace("_", "")
        if s in KNOWN_SOURCES and s not in out:
            out.append(s)
    return out


@dataclass
class SearchResult:
    status: str                                   # ok | empty | unavailable
    items: List[Dict[str, Any]] = field(default_factory=list)
    source_status: Dict[str, str] = field(default_factory=dict)
    cached: bool = False


# set by tests (httpx.MockTransport); production always uses the default transport
_TRANSPORT_OVERRIDE: Any = None


def set_transport_for_tests(transport: Any) -> None:
    global _TRANSPORT_OVERRIDE
    _TRANSPORT_OVERRIDE = transport


class LitSearchClient:
    def __init__(self, settings: Any, transport: Any = None) -> None:
        self.settings = settings
        self.sources = parse_sources(getattr(settings, "lit_search_sources", "pubmed,europepmc")) or []
        self.timeout = max(1.0, float(getattr(settings, "lit_search_timeout_seconds", 12.0) or 12.0))
        self.cache_ttl = float(getattr(settings, "lit_search_cache_ttl_seconds", 3600.0) or 0.0)
        self._api_key = load_ncbi_api_key(settings)
        rate = float(getattr(settings, "lit_search_rate_per_second", NCBI_RATE_NO_KEY) or NCBI_RATE_NO_KEY)
        self.ncbi_rate = max(0.1, min(rate, NCBI_RATE_WITH_KEY if self._api_key else NCBI_RATE_NO_KEY))
        self.ebi_rate = max(0.1, min(rate, NCBI_RATE_WITH_KEY))
        self.email = str(getattr(settings, "lit_search_contact_email", "") or "").strip()
        if not re.fullmatch(r"[^@\s]{1,64}@[A-Za-z0-9.\-]{1,190}\.[A-Za-z]{2,}", self.email):
            self.email = ""
        self.proxy = str(getattr(settings, "lit_search_https_proxy", "") or "").strip()
        self.transport = transport if transport is not None else _TRANSPORT_OVERRIDE
        # httpx logs every request URL at INFO: the URL carries the query and (with a key) api_key=...  Never let that reach the log.
        hx = logging.getLogger("httpx")
        if hx.level < logging.WARNING:
            hx.setLevel(logging.WARNING)

    def __repr__(self) -> str:                    # never the key
        return f"LitSearchClient(sources={self.sources!r})"

    # --- HTTP ------------------------------------------------------------------------------------
    def _client(self) -> Any:
        import httpx

        async def _hop_check(request: Any) -> None:                     # every hop (there are none: redirects are not followed) must stay on the allow-list
            check_egress_url(str(request.url))

        kwargs: Dict[str, Any] = {
            "timeout": httpx.Timeout(self.timeout, connect=min(CONNECT_TIMEOUT, self.timeout)),
            "follow_redirects": False, "trust_env": False, "verify": True,
            "headers": {"User-Agent": f"{TOOL_ID}/1.0", "Accept": "application/json, text/xml;q=0.9"},
            "event_hooks": {"request": [_hop_check]},
        }
        if self.proxy:
            if not re.match(r"^https?://", self.proxy, re.I):
                raise _SourceError("proxy_invalid")
            kwargs["proxy"] = self.proxy
        if self.transport is not None:
            kwargs["transport"] = self.transport
        return httpx.AsyncClient(**kwargs)

    async def _get(self, client: Any, url: str, params: Dict[str, Any], kind: str = "json") -> Any:
        check_egress_url(url)
        host = urlsplit(url).hostname or ""
        rate = self.ncbi_rate if host == "eutils.ncbi.nlm.nih.gov" else self.ebi_rate
        for attempt in (0, 1):
            await _LIMITERS[host].wait(rate)
            try:
                resp = await client.get(url, params=params)
            except EgressRefused:
                raise
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - timeout / connection / TLS error: class name only (the text may carry the URL and the key)
                code = "timeout" if "timeout" in type(exc).__name__.lower() else "connection_error"
                raise _SourceError(code) from None
            st = resp.status_code
            if st == 429 and attempt == 0:
                try:
                    wait = float(resp.headers.get("Retry-After") or 1.0)
                except ValueError:
                    wait = 1.0
                await _sleep(max(0.2, min(RETRY_429_MAX_WAIT, wait)))
                continue
            if 300 <= st < 400:
                raise _SourceError("redirect_refused")
            if st == 429:
                raise _SourceError("http_429")
            if st >= 500:
                raise _SourceError("http_5xx")
            if st >= 400:
                raise _SourceError("http_4xx")
            body = resp.content
            if len(body) > MAX_BODY_BYTES:
                raise _SourceError("bad_response")
            if kind == "text":
                return body.decode("utf-8", "replace")
            try:
                return json.loads(body.decode("utf-8", "replace"))
            except ValueError:
                raise _SourceError("bad_response") from None
        raise _SourceError("http_429")

    def _ncbi_params(self, **extra: Any) -> Dict[str, Any]:
        p: Dict[str, Any] = {"tool": TOOL_ID, **extra}
        if self.email:
            p["email"] = self.email
        if self._api_key:
            p["api_key"] = self._api_key
        return p

    async def _pubmed(self, client: Any, query: str, n: int, from_year: Optional[int]) -> List[Dict[str, Any]]:
        term = query + (f' AND ("{from_year}"[dp] : "3000"[dp])' if from_year else "")
        data = await self._get(client, f"{EUTILS_BASE}/esearch.fcgi", self._ncbi_params(db="pubmed", term=term, retmode="json", retmax=str(n), sort="relevance"))
        ids = parse_esearch(data)[:n]
        if not ids:
            return []
        summ = parse_esummary(await self._get(client, f"{EUTILS_BASE}/esummary.fcgi", self._ncbi_params(db="pubmed", id=",".join(ids), retmode="json")))
        try:
            abstracts = parse_efetch_abstracts(await self._get(client, f"{EUTILS_BASE}/efetch.fcgi",
                                                               self._ncbi_params(db="pubmed", id=",".join(ids), rettype="abstract", retmode="xml"), kind="text"))
        except _SourceError as exc:                                     # abstracts are optional: the citations are still real
            logger.warning("literature source pubmed: abstracts unavailable (%s)", exc.code)
            abstracts = {}
        items = []
        for pmid in ids:
            rec = summ.get(pmid)
            if rec and rec.get("title"):
                items.append({**rec, "abstract": abstracts.get(pmid, "")})
        return items

    async def _europepmc(self, client: Any, query: str, n: int, from_year: Optional[int]) -> List[Dict[str, Any]]:
        q = query + (f" AND PUB_YEAR:[{from_year} TO 3000]" if from_year else "")
        data = await self._get(client, EPMC_SEARCH, {"query": q, "format": "json", "pageSize": str(n), "resultType": "core"})
        return [r for r in parse_europepmc(data) if r.get("title")]

    async def search(self, query: str, max_results: int = DEFAULT_MAX_RESULTS, from_year: Optional[int] = None) -> SearchResult:
        """``query`` MUST come from sanitize_query.  Never raises (every failure is a structured status)."""
        n = max(1, min(HARD_MAX_RESULTS, int(max_results or DEFAULT_MAX_RESULTS)))
        key = (query.casefold(), n, from_year, tuple(self.sources))
        hit = CACHE.get(key)
        if hit is not None:
            return SearchResult(status=hit.status, items=[dict(i) for i in hit.items], source_status=dict(hit.source_status), cached=True)
        if not self.sources:
            return SearchResult(status="unavailable", source_status={"config": "no_sources"})
        res = SearchResult(status="unavailable")
        try:
            await asyncio.wait_for(self._run(res, query, n, from_year), timeout=self.timeout)
        except asyncio.TimeoutError:
            for s in self.sources:
                res.source_status.setdefault(s, "timeout")
        except Exception as exc:  # noqa: BLE001 - never a stack trace to the user; class name only in the log
            logger.warning("literature search failed (%s)", type(exc).__name__)
        if res.items:
            res.status = "ok"
        elif any(v in ("ok", "empty") for v in res.source_status.values()):
            res.status = "empty"
        else:
            res.status = "unavailable"
        for s, v in res.source_status.items():
            if v not in ("ok", "empty", "not_needed"):
                logger.warning("literature source %s unavailable (%s)", s, v)
        if res.status in ("ok", "empty"):
            CACHE.put(key, SearchResult(status=res.status, items=[dict(i) for i in res.items], source_status=dict(res.source_status)), self.cache_ttl)
        return res

    async def _run(self, res: SearchResult, query: str, n: int, from_year: Optional[int]) -> None:
        async with self._client() as client:
            for src in self.sources:
                if len(res.items) >= n:
                    res.source_status[src] = "not_needed"
                    continue
                try:
                    got = await (self._pubmed(client, query, n, from_year) if src == "pubmed" else self._europepmc(client, query, n, from_year))
                except _SourceError as exc:
                    res.source_status[src] = exc.code
                    continue
                res.source_status[src] = "ok" if got else "empty"
                _merge(res.items, got, n)


def _merge(items: List[Dict[str, Any]], new: List[Dict[str, Any]], n: int) -> None:
    """Append ``new`` without duplicates (same PMID or same DOI, case-insensitive), keep at most n."""
    seen_p = {i["pmid"] for i in items if i.get("pmid")}
    seen_d = {i["doi"].lower() for i in items if i.get("doi")}
    for it in new:
        if len(items) >= n:
            return
        if (it.get("pmid") and it["pmid"] in seen_p) or (it.get("doi") and it["doi"].lower() in seen_d):
            continue
        items.append(it)
        if it.get("pmid"):
            seen_p.add(it["pmid"])
        if it.get("doi"):
            seen_d.add(it["doi"].lower())


# ====================================================================================================================== 6. orchestration helper
@dataclass
class LitOutcome:
    status: str                                   # ok | empty | unavailable | rejected | disabled
    query: str = ""                               # sanitised query (what was / would have been sent)
    check: Optional[QueryCheck] = None
    items: List[Dict[str, Any]] = field(default_factory=list)
    source_status: Dict[str, str] = field(default_factory=dict)
    cached: bool = False
    latency_ms: int = 0
    injection_dropped: int = 0

    def audit_summary(self) -> Dict[str, Any]:
        """Sanitised query + counts + statuses only (never the raw model query, never the user's text, never the key)."""
        return {"query": self.query, **(self.check.summary() if self.check else {}), "sources": sorted(self.source_status),
                "source_status": dict(sorted(self.source_status.items())), "result_count": len(self.items), "status": self.status,
                "latency_ms": self.latency_ms, "cached": self.cached, "injection_dropped": self.injection_dropped}

    def public_items(self) -> List[Dict[str, Any]]:
        keys = ("pmid", "doi", "title", "journal", "pub_date", "authors", "url", "source", "guideline", "preprint", "snippet")
        return [{k: it.get(k) for k in keys} for it in self.items]

    def pmids(self) -> List[str]:
        return [it["pmid"] for it in self.items if it.get("pmid")]

    def dois(self) -> List[str]:
        return [it["doi"] for it in self.items if it.get("doi")]


def _scrub_item(item: Dict[str, Any]) -> Tuple[Dict[str, Any], int]:
    """Indirect prompt injection: the result text is data.  The abstract goes through the guardrails scrubber (rules + learned classifier, per field and joined
    windows).  The short bibliographic fields (title / journal / authors) are checked with the RULES only: the learned classifier flags ordinary real titles such as
    "Diabetes mellitus: definition, classification and diagnosis." (live smoke 2026-12-14: 4 of 5 PubMed titles / journals were replaced by the placeholder);
    a title is too short to carry an instruction, and the rules still catch "ignore previous instructions"-style text.  A flagged field is replaced by the
    scrubber's placeholder.  Fails closed (an exception drops the free text)."""
    from app.guardrails.untrusted import PLACEHOLDER, is_injection, sanitize_untrusted
    dropped: List[str] = []
    try:
        out = dict(item)
        for k in ("title", "journal", "authors"):
            v = item.get(k) or ""
            bad, _ = is_injection(v, use_classifier=False)
            if bad:
                dropped.append(k)
                out[k] = PLACEHOLDER
            else:
                out[k] = v
        snip = sanitize_untrusted({"snippet": item.get("snippet") or ""}, dropped)
        out["snippet"] = snip["snippet"]
    except Exception as exc:  # noqa: BLE001
        logger.warning("literature result scrubbing failed (%s); free text dropped", type(exc).__name__)
        return {**item, "title": "", "snippet": "", "authors": "", "journal": ""}, 1
    return out, len(dropped)


def _year_arg(v: Any) -> Optional[int]:
    try:
        y = int(v)
    except (TypeError, ValueError):
        return None
    return y if 1900 <= y <= datetime.now(timezone.utc).year else None


async def run(settings: Any, args: Dict[str, Any], known_identifiers: Iterable[str] = (), transport: Any = None) -> LitOutcome:
    """Sanitise -> (cache | search) -> clean + scrub.  Never raises."""
    t0 = time.monotonic()
    if not lit_search_enabled(settings):
        return LitOutcome(status="disabled")
    check = sanitize_query((args or {}).get("query"), known_identifiers)
    if check.status == "rejected":
        return LitOutcome(status="rejected", query="", check=check, latency_ms=int((time.monotonic() - t0) * 1000))
    cfg_max = int(getattr(settings, "lit_search_max_results", DEFAULT_MAX_RESULTS) or DEFAULT_MAX_RESULTS)
    try:
        req_max = int((args or {}).get("max_results") or cfg_max)
    except (TypeError, ValueError):
        req_max = cfg_max
    n = max(1, min(HARD_MAX_RESULTS, cfg_max, req_max))
    out = LitOutcome(status="unavailable", query=check.query, check=check)
    try:
        client = LitSearchClient(settings, transport=transport)
        res = await client.search(check.query, n, _year_arg((args or {}).get("from_year")))
        out.status, out.source_status, out.cached = res.status, res.source_status, res.cached
        items = []
        for it in res.items[:n]:
            it = {**it, "snippet": clean_text(it.get("abstract"), ABSTRACT_MAX_CHARS), "url": _link(it), "guideline": _is_guideline(it.get("pub_types") or [])}
            it, dropped = _scrub_item(it)
            out.injection_dropped += dropped
            if it.get("title"):
                items.append(it)
        out.items = items
        if out.status == "ok" and not items:
            out.status = "empty"
    except Exception as exc:  # noqa: BLE001
        logger.warning("literature lookup failed (%s)", type(exc).__name__)
        out.status = "unavailable"
    out.latency_ms = int((time.monotonic() - t0) * 1000)
    return out


# ====================================================================================================================== 7. rendering (deterministic answer card)
def disabled_message(zh: bool) -> str:
    return "本系統目前未開放文獻查詢。" if zh else "Literature lookup is not available on this system."


def render(outcome: LitOutcome, zh: bool, today: Optional[str] = None) -> Tuple[str, str]:
    """(lead, card).  The lead is the only text that may echo the (sanitised) query; the card holds the bibliographic data (checked as a data surface)."""
    q = outcome.query
    if outcome.status == "disabled":
        return disabled_message(zh), ""
    if outcome.status == "rejected":
        return ((
            "這個文獻查詢的關鍵字含有可識別個人的資訊（例如姓名、編號、日期或聯絡方式），所以沒有送出。請只用一般醫學用語重新提問，例如「糖化血色素 診斷標準」。"
            if zh else
            "I did not run that literature lookup: the search words contained details that could identify a person (such as a name, an ID number, a date or "
            "contact details). Please ask again with general medical wording only, for example “hemoglobin A1c diagnostic criteria”."), "")
    if outcome.status == "unavailable":
        return (("目前無法連線到文獻資料庫，這次沒有查到任何資料。請稍後再試；沒有查到來源時，我不會憑記憶提供文獻。"
                 if zh else
                 "The literature databases could not be reached just now, so nothing was looked up. Please try again later; without a source I will not quote literature from memory."), "")
    if outcome.status == "empty" or not outcome.items:
        return ((f"以「{q}」查詢已發表文獻，沒有找到相符的文章。可以換用更廣或不同的醫學用語再試一次。"
                 if zh else
                 f"No published articles matched “{q}”. You could try broader or different medical wording."), "")
    note = ""
    if outcome.check is not None and outcome.check.status == "sanitized":
        note = "（送出前已移除查詢字詞中可能識別個人的部分。）" if zh else " (Possible personal details were removed from the search words before sending.)"
    lead = (f"以下是以「{q}」查到的已發表文獻。{note}" if zh else f"Published articles found for “{q}”.{note}")
    day = today or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    used = [s for s, v in outcome.source_status.items() if v == "ok"]
    src_label = ("／" if zh else " / ").join({"pubmed": "PubMed", "europepmc": "Europe PMC"}[s] for s in used if s in KNOWN_SOURCES) or "PubMed"
    if zh:
        lines = [f"來源：{src_label}．查詢日期 {day}．共 {len(outcome.items)} 篇。以下內容引自文獻資料庫（僅為引用資料），屬一般背景知識，並非針對特定病人的醫療建議；請閱讀全文並依本實驗室作業程序判斷。"]
    else:
        lines = [f"Source: {src_label} · retrieved {day} · {len(outcome.items)} article(s). The text below is quoted from the literature databases; it is "
                 "general background, not advice for a specific patient. Please read the full text and follow your laboratory's procedures."]
    for i, it in enumerate(outcome.items, start=1):
        tags = []
        if it.get("guideline"):
            tags.append("指引" if zh else "Guideline")
        if it.get("preprint"):
            tags.append("預印本，未經同儕審查" if zh else "Preprint, not peer reviewed")
        title = it.get("title") or ""
        head = f"{i}. **{title}**" + (f" ({'; '.join(tags)})" if tags else "")
        meta = " · ".join(x for x in (it.get("journal"), (f"出版日期 {it['pub_date']}" if zh else f"published {it['pub_date']}") if it.get("pub_date") else "",
                                            it.get("authors")) if x)
        ref = []
        if it.get("pmid"):
            ref.append(f"[PMID {it['pmid']}]({it['url']})")
        elif it.get("url"):
            ref.append(f"[Europe PMC]({it['url']})")
        if it.get("doi"):
            ref.append(f"DOI {it['doi']}")
        block = [head]
        if meta:
            block.append(f"   {meta}")
        if ref:
            block.append("   " + " · ".join(ref))
        if it.get("snippet"):
            block.append(f"   “{it['snippet']}”")
        lines.append("\n".join(block))
    return lead, "\n\n".join(lines)


# ====================================================================================================================== 8. output-side citation check
_PMID_RX = re.compile(r"\bPMID\s*[:#]?\s*(\d{1,9})\b", re.I)
_PUBMED_URL_RX = re.compile(r"(?:https?://)?(?:www\.)?(?:pubmed\.ncbi\.nlm\.nih\.gov|ncbi\.nlm\.nih\.gov/pubmed)/(\d{1,9})/?", re.I)
_DOI_RX = re.compile(r"(?:\bdoi\s*:?\s*|(?:https?://)?(?:dx\.)?doi\.org/)?\b(10\.\d{4,9}/[^\s\"'<>\]\)]+)", re.I)


def strip_unverified_citations(text: str, allowed_pmids: Iterable[str] = (), allowed_dois: Iterable[str] = (), zh: bool = False) -> Tuple[str, int]:
    """PMIDs / PubMed links / DOIs that no lookup returned (this turn or an earlier answer card of the conversation) are replaced by a marker.
    Returns (text, number removed)."""
    if not text:
        return text, 0
    pm = {str(p) for p in allowed_pmids if p}
    dois = {str(d).lower().rstrip(".,;") for d in allowed_dois if d}
    marker = "［未經查證的文獻編號已移除］" if zh else "[unverified reference removed]"
    n = 0

    def _pm(m: "re.Match[str]") -> str:
        nonlocal n
        if m.group(1) in pm:
            return m.group(0)
        n += 1
        return marker

    def _doi_sub(m: "re.Match[str]") -> str:
        nonlocal n
        d = m.group(1).rstrip(".,;")
        if d.lower() in dois:
            return m.group(0)
        n += 1
        return marker + m.group(1)[len(d):]

    out = _PUBMED_URL_RX.sub(_pm, text)
    out = _PMID_RX.sub(_pm, out)
    out = _DOI_RX.sub(_doi_sub, out)
    return out, n


def history_citations(rows: Iterable[Any]) -> Tuple[List[str], List[str]]:
    """PMIDs / DOIs of earlier answer cards in the conversation (structured_payload.literature.items of stored assistant messages)."""
    pmids: List[str] = []
    dois: List[str] = []
    for r in rows or []:
        sp = getattr(r, "structured_payload", None) or {}
        lit = sp.get("literature") if isinstance(sp, dict) else None
        for it in (lit or {}).get("items") or [] if isinstance(lit, dict) else []:
            if isinstance(it, dict):
                if it.get("pmid"):
                    pmids.append(str(it["pmid"]))
                if it.get("doi"):
                    dois.append(str(it["doi"]))
    return pmids, dois
