#!/usr/bin/env python3
"""ingest_pdf_v1.py - local-knowledge-1214: build (or append to) the guideline knowledge base from ONE PDF.

Runs on the 32GB Mac (the licensed PDF never leaves it).  pypdf for text extraction, stdlib otherwise (Python >= 3.9).  The KB format, search and
citations live in services/digital-employee/app/llm/kb_core.py (loaded by path; override with --core or KB_CORE_PATH).

  ingest_pdf_v1.py --pdf ~/astai-local-kb/licensed/CLSI-M100-27ed-2017.pdf --doc-id CLSI-M100 --title "Performance Standards for Antimicrobial
                   Susceptibility Testing" --edition "27th ed." --year 2017 --status superseded --out ~/astai-local-kb/kb/guideline_kb_v1.sqlite
  ingest_pdf_v1.py ... --append --out <existing KB>          adds another doc / edition (editions coexist; same doc-id + edition is refused)
  options: --name "CLSI M100" (citation name; default doc-id with '-' -> ' '), --embed-url http://127.0.0.1:11711 --embed-model <id>
           [--embed-key-file F] (vectors; failure -> lexical-only KB with a warning), --dry-run (parse + counts, writes nothing)

PRIVACY OF THE LICENSED TEXT: this tool prints COUNTS and ids only (pages, tables, rows, comments, chunks) - never document text.

Parsing (designed for M100-like breakpoint tables; tuned on the SYNTHETIC fixture - the real document's layout is UNVERIFIED, check the counts):
  * text per page (pypdf extraction_mode="layout" when available, else plain);
  * boilerplate: a line (digits normalised) found on >= 50 % of the pages (and >= 3 pages) is a running header / footer and is dropped;
  * "Table 2A. ..." / "Table 2B-1. ..." captions open a table; a caption with the same id ("(Continued)") continues it on a later page;
    "... Breakpoints for <group>" gives the organism group;
  * column header lines (Test/Report Group, Antimicrobial Agent, Disk Content, Zone Diameter ..., MIC ..., S I R, Comments) are dropped on every page;
  * an UPPER-CASE line inside a table is a drug-class sub-heading;
  * a row = [group] agent  disk-content  zoneS zoneI zoneR  micS micI micR  [(n) ...]  (">= 17", "14-16", "<=8/4", "19-24 SDD", "-" accepted;
    an MIC-only row has a dash disk / dash zones); a line holding only "(n)" refs belongs to the row above;
  * "(n) text" lines are comment n of the table (continuation lines appended), resolved for every row that references (n) - also across pages;
  * every row becomes ONE chunk (structured JSON: agent, disk, zone S/I/R, MIC S/I/R, comments with text, table id, caption, organism group,
    drug class, page(s)); everything else becomes section-aware prose chunks of ~800 characters with 100 characters overlap and page numbers.
"""
import argparse
import importlib.util
import os
import re
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_CORE = os.path.normpath(os.path.join(HERE, "..", "..", "services", "digital-employee", "app", "llm", "kb_core.py"))

CHUNK_CHARS = 800
CHUNK_OVERLAP = 100
GROUP_CODES = frozenset({"A", "B", "C", "U", "O", "Inv.", "Inv"})

_CAPTION = re.compile(r"^Table\s+(\d{1,2}[A-Z]?(?:-\d{1,2})?)\.\s+(.{3,200})$")
_COMMENTS_HDR = re.compile(r"^(?:Table\s+\d{1,2}[A-Z]?(?:-\d{1,2})?\s+)?Comments?\s*:?$", re.I)
_HEADER = re.compile(r"^(?:Test\s*/\s*Report\b|Group\s+Agent\b|Antimicrobial\s+Agent\b|Disk\s+Content\b|Interpretive\s+Categories\b|S\s+I\s+R\b)"
                     r"|Breakpoints,\s|nearest\s+whole\s+mm|\(?\s*(?:µ|μ|u)g/mL\s*\)?\s*$", re.I)
_SECTION = re.compile(r"^(\d{1,2}(?:\.\d{1,2}){0,3})\s+([A-Z][A-Za-z0-9 ,;:()'/&\-]{2,90})$")
_APPENDIX = re.compile(r"^(Appendix\s+[A-Z0-9]{1,3})\.?\s+([A-Z][A-Za-z0-9 ,;:()'/&\-]{2,90})$")
_CLASS = re.compile(r"^[A-Z][A-Z ,/&()\-]{2,80}$")
_REF = re.compile(r"^\((\d{1,3})\),?$")
_REFS_ONLY = re.compile(r"^(?:\(\d{1,3}\)[,;\s]*)+$")
_COMMENT_DEF = re.compile(r"^\((\d{1,3})\)\s+(\S.{2,})$")
_VAL = re.compile(r"^(?:(?:[≥≤<>]=?)\d+(?:\.\d+)?(?:/\d+(?:\.\d+)?)?|\d+(?:\.\d+)?(?:/\d+(?:\.\d+)?)?(?:[-–]\d+(?:\.\d+)?(?:/\d+(?:\.\d+)?)?)?|[-–—])$")
_DASH = frozenset({"-", "–", "—"})
_UNIT = re.compile(r"^(?:µg|μg|ug|mcg|units?|U|IU)$", re.I)


def load_core(path=None):
    p = path or os.environ.get("KB_CORE_PATH") or DEFAULT_CORE
    spec = importlib.util.spec_from_file_location("kb_core", p)
    if spec is None or spec.loader is None or not os.path.isfile(p):
        raise SystemExit("kb_core.py not found (use --core PATH)")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ====================================================================================================================== extraction
def extract_pages(pdf_path):
    try:
        from pypdf import PdfReader
    except ImportError:
        raise SystemExit("pypdf is required (pip install pypdf)")
    reader = PdfReader(pdf_path)
    pages = []
    for page in reader.pages:
        txt = ""
        try:
            txt = page.extract_text(extraction_mode="layout") or ""
        except TypeError:                                   # older pypdf: no layout mode
            txt = page.extract_text() or ""
        except Exception:  # noqa: BLE001 - one bad page must not stop the ingest
            try:
                txt = page.extract_text() or ""
            except Exception:  # noqa: BLE001
                txt = ""
        pages.append(txt)
    return pages


def _norm_line(s):
    s = s.replace(" ", " ").replace("\t", " ")
    s = re.sub(r"([≥≤<>]=?)\s+(?=\d)", r"\1", s.strip())
    return re.sub(r"\s+", " ", s)


def strip_boilerplate(pages, stats):
    """-> list of (page_no, [lines]) without running headers / footers."""
    norm_pages = [[_norm_line(ln) for ln in (p or "").splitlines()] for p in pages]
    counts = {}
    for lines in norm_pages:
        for key in {re.sub(r"\d+", "#", ln) for ln in lines if ln}:
            counts[key] = counts.get(key, 0) + 1
    n = len(pages)
    boiler = {k for k, c in counts.items() if n >= 3 and c >= 3 and c >= 0.5 * n}
    out = []
    for i, lines in enumerate(norm_pages):
        keep = []
        for ln in lines:
            if ln and re.sub(r"\d+", "#", ln) in boiler:
                stats["boilerplate_lines_dropped"] += 1
                continue
            keep.append(ln)
        out.append((i + 1, keep))
    return out


# ====================================================================================================================== row parser
def parse_row(line):
    """A breakpoint row -> dict, or None.  ``line`` is already normalised (single spaces, '>= 17' -> '>=17')."""
    toks = line.split(" ")
    refs = []
    while toks and _REF.match(toks[-1]):
        refs.insert(0, int(_REF.match(toks[-1]).group(1)))
        toks.pop()
    # values from the end (an "SDD" token belongs to the value before it)
    vals = []
    i = len(toks) - 1
    while i >= 0:
        t = toks[i]
        if t.upper() == "SDD" and i > 0 and _VAL.match(toks[i - 1]):
            vals.insert(0, toks[i - 1] + " SDD")
            i -= 2
            continue
        if _VAL.match(t):
            vals.insert(0, t)
            i -= 1
            continue
        break
    head = toks[:i + 1]
    disk = ""
    if len(head) >= 2 and _UNIT.match(head[-1]) and re.match(r"^\d+(?:\.\d+)?(?:/\d+(?:\.\d+)?)?$", head[-2]):
        disk = head[-2] + " " + head[-1]
        head = head[:-2]
        if len(vals) != 6:
            return None
    elif len(vals) == 7 and vals[0] in _DASH:
        disk = "-"
        vals = vals[1:]
    elif len(vals) == 3:
        disk = "-"
        vals = ["-", "-", "-"] + vals
    else:
        return None
    if not head:
        return None
    group = ""
    if head[0] in GROUP_CODES and len(head) >= 2:
        group = head[0]
        head = head[1:]
    agent = " ".join(head)
    if not re.match(r"^[A-Za-z]", agent) or len(head) > 6 or len(agent) < 3 or _CLASS.match(agent) and agent.isupper():
        return None
    return {"test_group": group, "agent": agent, "disk_content": disk, "zone": {"S": vals[0], "I": vals[1], "R": vals[2]},
            "mic": {"S": vals[3], "I": vals[4], "R": vals[5]}, "refs": refs}


# ====================================================================================================================== document parser
def _new_stats():
    return {k: 0 for k in ("pages", "lines", "tables", "table_rows", "rows_with_refs", "unresolved_refs", "comments", "header_lines_dropped",
                           "boilerplate_lines_dropped", "prose_chunks", "table_notes", "unparsed_table_lines", "sections")}


def _organism(caption):
    c = re.sub(r"\s*\((?:Continued|cont\.?)\)\s*$", "", caption, flags=re.I).strip()
    m = re.search(r"\bBreakpoints\s+for\s+(.+)$", c, re.I)
    return (m.group(1) if m else c).strip().rstrip(".")


def parse_document(pages, stats=None):
    """pages: list of page texts.  -> (chunks, stats).  Chunk dicts are kb_core.add_chunk input."""
    stats = stats or _new_stats()
    stats["pages"] = len(pages)
    chunks = []
    tables = {}                                     # id -> table dict (kept to resolve comments when the table ends)
    cur = None                                      # current table
    section = {"title": "", "lines": []}           # prose buffer: list of (page, line)

    def flush_prose():
        if section["lines"]:
            chunks.extend(_prose_chunks(section["title"], section["lines"]))
            stats["sections"] += 1
        section["lines"] = []

    def close_table():
        nonlocal cur
        if cur is not None:
            _finish_table(cur, chunks, stats)
            cur = None

    for page_no, lines in strip_boilerplate(pages, stats):
        for ln in lines:
            if not ln:
                continue
            stats["lines"] += 1
            m = _CAPTION.match(ln)
            if m:
                tid, cap = m.group(1), m.group(2).strip()
                if cur is not None and cur["id"] == tid:
                    cur["pages"].add(page_no)
                    cur["mode"] = "rows"
                    continue
                close_table()
                flush_prose()
                if tid in tables and not tables[tid]["closed"]:
                    cur = tables[tid]
                else:
                    cur = {"id": tid, "caption": re.sub(r"\s*\((?:Continued|cont\.?)\)\s*$", "", cap, flags=re.I).strip(), "organism": _organism(cap),
                           "rows": [], "comments": {}, "class": "", "last_row": None, "last_comment": None, "pages": {page_no}, "mode": "rows",
                           "notes": [], "closed": False}
                    tables[tid] = cur
                    stats["tables"] += 1
                continue
            if cur is not None:
                if _HEADER.search(ln):
                    stats["header_lines_dropped"] += 1
                    continue
                if _COMMENTS_HDR.match(ln):
                    cur["mode"] = "comments"
                    cur["last_comment"] = None
                    continue
                row = parse_row(ln) if cur["mode"] == "rows" else None
                if row is not None:
                    row.update({"drug_class": cur["class"], "page": page_no})
                    cur["rows"].append(row)
                    cur["pages"].add(page_no)
                    cur["last_row"], cur["last_comment"] = row, None
                    continue
                if _REFS_ONLY.match(ln) and cur["last_row"] is not None and cur["mode"] == "rows":
                    cur["last_row"]["refs"] += [int(x) for x in re.findall(r"\((\d{1,3})\)", ln)]
                    continue
                cm = _COMMENT_DEF.match(ln)
                if cm:
                    cur["comments"][int(cm.group(1))] = {"text": cm.group(2).strip(), "page": page_no}
                    cur["last_comment"] = int(cm.group(1))
                    stats["comments"] += 1
                    continue
                if _SECTION.match(ln) or _APPENDIX.match(ln):
                    close_table()
                    section["title"] = ln
                    continue
                if cur["mode"] == "rows" and _CLASS.match(ln) and ln.isupper():
                    cur["class"] = ln.strip()
                    cur["last_row"] = None
                    continue
                if cur["last_comment"] is not None:
                    c = cur["comments"][cur["last_comment"]]
                    c["text"] = (c["text"] + " " + ln).strip()
                    continue
                cur["notes"].append((page_no, ln))
                stats["unparsed_table_lines"] += 1
                continue
            # ---- prose
            if _SECTION.match(ln) or _APPENDIX.match(ln):
                flush_prose()
                section["title"] = ln
                continue
            section["lines"].append((page_no, ln))
    close_table()
    flush_prose()
    return chunks, stats


def _finish_table(t, chunks, stats):
    if t["closed"]:
        return
    t["closed"] = True
    pages = sorted(t["pages"])
    for r in t["rows"]:
        comments = []
        for n in r["refs"]:
            c = t["comments"].get(n)
            if c is None:
                stats["unresolved_refs"] += 1
            comments.append({"ref": n, "text": c["text"] if c else "", "page": c["page"] if c else None})
        if r["refs"]:
            stats["rows_with_refs"] += 1
        ps = min([r["page"]] + [c["page"] for c in comments if c.get("page")])
        pe = max([r["page"]] + [c["page"] for c in comments if c.get("page")])
        data = {"test_group": r["test_group"], "agent": r["agent"], "disk_content": r["disk_content"], "zone": r["zone"], "mic": r["mic"],
                "comments": comments, "table_id": t["id"], "table_caption": t["caption"], "organism_group": t["organism"], "drug_class": r["drug_class"],
                "row_page": r["page"], "table_pages": pages}
        z, m = r["zone"], r["mic"]
        text = ("Table %s %s. %s. %s. Disk content %s. Zone diameter (mm) S %s, I %s, R %s. MIC (ug/mL) S %s, I %s, R %s." % (
            t["id"], t["organism"], r["drug_class"] or "-", r["agent"], r["disk_content"], z["S"], z["I"], z["R"], m["S"], m["I"], m["R"]))
        if comments:
            text += " Comments: " + " ".join("(%d) %s" % (c["ref"], c["text"]) for c in comments)
        chunks.append({"kind": "table_row", "table_id": t["id"], "table_caption": t["caption"], "organism_group": t["organism"], "drug_class": r["drug_class"],
                       "agent": r["agent"], "section": None, "page_start": ps, "page_end": pe, "text": text, "data": data})
        stats["table_rows"] += 1
    if t["notes"]:
        for ch in _prose_chunks("Table %s notes" % t["id"], t["notes"]):
            ch.update({"kind": "table_note", "table_id": t["id"], "table_caption": t["caption"], "organism_group": t["organism"]})
            chunks.append(ch)
            stats["table_notes"] += 1


def _prose_chunks(title, lines):
    """Section-aware ~800-character chunks with 100 characters overlap; page_start / page_end from the characters each chunk covers."""
    text, owner = "", []
    for page, ln in lines:
        add = (" " if text else "") + ln
        text += add
        owner += [page] * len(add)
    out = []
    start = 0
    n = len(text)
    while start < n:
        end = min(n, start + CHUNK_CHARS)
        if end < n:
            sp = text.rfind(" ", start + CHUNK_CHARS // 2, end)
            end = sp if sp > start else end
        piece = text[start:end].strip()
        if piece:
            body = (title + ". " if title else "") + piece
            out.append({"kind": "prose", "section": title or None, "page_start": owner[start], "page_end": owner[max(start, end - 1)], "text": body,
                        "data": {"section": title}})
        if end >= n:
            break
        nxt = end - CHUNK_OVERLAP
        sp = text.find(" ", nxt)
        start = sp + 1 if 0 <= sp < end else max(start + 1, nxt)
    return out


# ====================================================================================================================== build
def _read_key(path):
    if not path:
        return ""
    with open(os.path.expanduser(path), "r", encoding="utf-8") as f:
        k = f.read().strip()
    if not k or any(c.isspace() for c in k):
        raise SystemExit("embed key file does not hold a single token")
    return k


def build(args, core, pages):
    chunks, stats = parse_document(pages)
    print("parsed: " + " ".join("%s=%d" % (k, v) for k, v in sorted(stats.items())), file=sys.stderr)
    if args.dry_run:
        print("dry-run: chunks=%d (nothing written)" % len(chunks))
        return 0
    if not chunks:
        print("STOP: no text could be extracted (scanned PDF without a text layer?)", file=sys.stderr)
        return 2
    out = os.path.expanduser(args.out)
    if args.append:
        conn = core.open_rw(out, create=False)
        tmp = None
    else:
        if os.path.exists(out):
            print("STOP: %s exists; refusing to overwrite (new versioned path, or --append)" % os.path.basename(out), file=sys.stderr)
            return 2
        fd, tmp = tempfile.mkstemp(prefix=".kb-build.", suffix=".sqlite", dir=os.path.dirname(os.path.abspath(out)))
        os.close(fd)
        os.unlink(tmp)
        conn = core.open_rw(tmp, create=True)
    try:
        doc_key = core.add_document(conn, args.doc_id, args.title, args.edition, args.year, args.status, os.path.basename(args.pdf), len(pages), name=args.name)
        ids = [core.add_chunk(conn, doc_key, ch) for ch in chunks]
        n_vec = 0
        if args.embed_url and args.embed_model:
            emb = core.HttpEmbedder(args.embed_url, args.embed_model, _read_key(args.embed_key_file), timeout=60.0)
            try:
                for i in range(0, len(ids), 16):
                    vecs = emb([ch["text"][:2000] for ch in chunks[i:i + 16]])
                    core.store_embeddings(conn, ids[i:i + 16], vecs, args.embed_model)
                    n_vec += len(vecs)
                    print("embedded %d/%d" % (n_vec, len(ids)), file=sys.stderr)
            except core.EmbeddingUnavailable as e:
                conn.execute("DELETE FROM embeddings WHERE chunk_id IN (SELECT id FROM chunks WHERE doc_key = ?)", (doc_key,))
                n_vec = 0
                print("WARNING: embeddings unavailable (%s): this edition is searchable lexically only" % e.code, file=sys.stderr)
        stats["embeddings"] = n_vec
        conn.execute("UPDATE docs SET stats_json = ? WHERE doc_key = ?", (__import__("json").dumps(stats, sort_keys=True), doc_key))
        core.set_meta(conn, "updated_at", core._utc())
        conn.commit()
        conn.execute("ANALYZE")
        conn.commit()
        conn.close()
        if tmp:
            os.replace(tmp, out)
            os.chmod(out, 0o600)
    except BaseException:
        conn.rollback()
        conn.close()
        if tmp and os.path.exists(tmp):
            os.unlink(tmp)
        raise
    print("ok: doc=%s edition=%s year=%d status=%s pages=%d chunks=%d table_rows=%d embeddings=%d -> %s" % (
        args.doc_id, core.normalize_edition(args.edition), args.year, args.status, len(pages), len(chunks), stats["table_rows"], n_vec, os.path.basename(out)))
    return 0


def main(argv=None, pages=None):
    ap = argparse.ArgumentParser(description="local-knowledge-1214: ingest one guideline PDF into the KB (prints counts only, never document text)")
    ap.add_argument("--pdf", required=True)
    ap.add_argument("--doc-id", required=True)
    ap.add_argument("--title", required=True)
    ap.add_argument("--edition", required=True, help='MANDATORY, e.g. "27th ed."')
    ap.add_argument("--year", required=True, type=int, help="MANDATORY publication year")
    ap.add_argument("--status", choices=("current", "superseded"), default="current")
    ap.add_argument("--name", default=None, help='citation name (default: doc-id with "-" -> " ")')
    ap.add_argument("--out", required=False)
    ap.add_argument("--append", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--embed-url", default="")
    ap.add_argument("--embed-model", default="")
    ap.add_argument("--embed-key-file", default="")
    ap.add_argument("--core", default=None)
    a = ap.parse_args(argv)
    if not a.dry_run and not a.out:
        ap.error("--out is required (unless --dry-run)")
    if not str(a.edition).strip():
        ap.error("--edition must not be empty")
    if not 1900 <= a.year <= 2100:
        ap.error("--year must be 1900-2100")
    core = load_core(a.core)
    try:
        if pages is None:
            if not os.path.isfile(os.path.expanduser(a.pdf)):
                print("STOP: PDF not found", file=sys.stderr)
                return 2
            pages = extract_pages(os.path.expanduser(a.pdf))
        return build(a, core, pages)
    except core.KBError as e:
        print("STOP: %s" % e, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
