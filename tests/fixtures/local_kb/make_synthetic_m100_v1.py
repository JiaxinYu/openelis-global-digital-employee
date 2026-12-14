#!/usr/bin/env python3
"""make_synthetic_m100_v1.py - local-knowledge-1214: SYNTHETIC guideline PDFs shaped like an antimicrobial breakpoint document.

EVERYTHING HERE IS INVENTED.  It is NOT CLSI text, the agents ("Fakecillin", "Testomycin" ...) do not exist and every number is fake.  Every page carries
the banner "SYNTHETIC TEST GUIDELINE — NOT CLSI — FAKE VALUES".  The files exist only to test tools/guideline_kb/ingest_pdf_v1.py and the local KB tool.

  python3 make_synthetic_m100_v1.py --out-dir DIR [--engine builtin|reportlab]      writes both editions (refuses to overwrite)
  python3 make_synthetic_m100_v1.py --check FILE                                    stdlib text check of a builtin-engine PDF (page count, banner per page)

Shape mimicked (what the ingest must cope with):
  * Table 2A "Synthetic Enterobacterales-like group" spans TWO pages; the second page repeats the caption "(Continued)" and the column header lines;
    a row on page 2 references comment (1), which is printed on page 3 (footnote across pages).
  * Table 2B-1 "Synthetic Pseudomonas-like organism": drug-class sub-headings, a combination agent ("20/10 ug", "<=16/4"), an MIC-only row (dashes),
    an "SDD" category, a comment-reference continuation line.
  * Prose pages with numbered section headings.
Two editions with DIFFERENT values: "Synthetic 27th ed." (2017, meant to be ingested as superseded) and "Synthetic 30th ed." (2020, current).

Engines: "builtin" (default) = a tiny stdlib PDF writer (Courier, WinAnsiEncoding, uncompressed content streams, no dates -> byte-identical output on
every run, which is why the committed fixtures use it); "reportlab" = the same lines drawn with reportlab's canvas (invariant mode), if installed.
"""
import argparse
import os
import re
import sys

BANNER = "SYNTHETIC TEST GUIDELINE — NOT CLSI — FAKE VALUES"
DOC_TITLE = "Synthetic Guideline SG100: Performance Standards for Synthetic Susceptibility Testing (FAKE)"
PAGE_W, PAGE_H = 612, 792
HEADER_LINES = [
    "Test/Report   Antimicrobial          Disk         Zone Diameter Breakpoints, nearest whole mm      MIC Breakpoints, ug/mL",
    "Group         Agent                  Content      S          I          R                          S          I          R          Comments",
]

# edition -> values.  Row: (group, agent, disk, zS, zI, zR, mS, mI, mR, refs)
EDITIONS = {
    "27": {
        "edition": "Synthetic 27th ed.", "year": 2017, "file": "synthetic_m100_27ed_2017_v1.pdf",
        "t2a_p1": [("PENICILLINS", None),
                   ("A", "Fakecillin", "10 ug", ">=17", "14-16", "<=13", "<=8", "16", ">=32", "(1)"),
                   ("B", "Pretendacillin-fakebactam", "20/10 ug", ">=21", "18-20", "<=17", "<=8/4", "16/4", ">=32/4", ""),
                   ("CEPHEMS", None),
                   ("A", "Mockazolin", "30 ug", ">=23", "20-22", "<=19", "<=2", "4", ">=8", "(2)")],
        "t2a_p2": [("B", "Shamtriaxone", "30 ug", ">=23", "20-22", "<=19", "<=1", "2", ">=4", ""),
                   ("CARBAPENEMS", None),
                   ("B", "Testopenem", "10 ug", ">=23", "20-22", "<=19", "<=1", "2", ">=4", "(3)"),
                   ("AMINOGLYCOSIDES", None),
                   ("A", "Testomycin", "10 ug", ">=15", "13-14", "<=12", "<=4", "8", ">=16", "(1)")],
        "t2b": [("PENICILLINS", None),
                ("A", "Fakecillin", "100 ug", ">=21", "15-20", "<=14", "<=16", "32", ">=64", "(11)"),
                ("CEPHEMS", None),
                ("A", "Phantomime", "30 ug", ">=18", "15-17", "<=14", "<=8", "16", ">=32", ""),
                ("B", "Decoyfepime", "30 ug", ">=25", "19-24 SDD", "<=18", "<=2", "4-8 SDD", ">=16", "(12)"),
                ("POLYMYXINS", None),
                ("O", "Imaginomyxin", "-", "-", "-", "-", "<=2", "-", ">=4", "(13)")],
        "comments_2a": ["(1) Synthetic comment one: for the synthetic group only; this text is invented for testing and is not guidance.",
                        "    It continues on a second line to test comment continuation.",
                        "(2) Synthetic comment two: fake surrogate-agent note for Mockazolin.",
                        "(3) Synthetic comment three: fake note about Testopenem screening."],
        "comments_2b": ["(11) Synthetic comment eleven: fake dosage note for Fakecillin in the Pseudomonas-like organism.",
                        "(12) Synthetic comment twelve: SDD here means a fake dose-dependent category.",
                        "(13) Synthetic comment thirteen: MIC only, no disk test for Imaginomyxin."],
    },
    "30": {
        "edition": "Synthetic 30th ed.", "year": 2020, "file": "synthetic_m100_30ed_2020_v1.pdf",
        "t2a_p1": [("PENICILLINS", None),
                   ("A", "Fakecillin", "10 ug", ">=19", "15-18", "<=14", "<=4", "8", ">=16", "(1)"),
                   ("B", "Pretendacillin-fakebactam", "20/10 ug", ">=22", "19-21", "<=18", "<=4/4", "8/4", ">=16/4", ""),
                   ("CEPHEMS", None),
                   ("A", "Mockazolin", "30 ug", ">=24", "21-23", "<=20", "<=1", "2", ">=4", "(2)")],
        "t2a_p2": [("B", "Shamtriaxone", "30 ug", ">=24", "21-23", "<=20", "<=1", "2", ">=4", ""),
                   ("CARBAPENEMS", None),
                   ("B", "Testopenem", "10 ug", ">=24", "21-23", "<=20", "<=0.5", "1", ">=2", "(3)"),
                   ("AMINOGLYCOSIDES", None),
                   ("A", "Testomycin", "10 ug", ">=16", "14-15", "<=13", "<=2", "4", ">=8", "(1)")],
        "t2b": [("PENICILLINS", None),
                ("A", "Fakecillin", "100 ug", ">=22", "18-21", "<=17", "<=8", "16", ">=32", "(11)"),
                ("CEPHEMS", None),
                ("A", "Phantomime", "30 ug", ">=19", "16-18", "<=15", "<=4", "8", ">=16", ""),
                ("B", "Decoyfepime", "30 ug", ">=26", "20-25 SDD", "<=19", "<=1", "2-4 SDD", ">=8", "(12)"),
                ("POLYMYXINS", None),
                ("O", "Imaginomyxin", "-", "-", "-", "-", "<=1", "-", ">=2", "(13)")],
        "comments_2a": ["(1) Synthetic comment one (30th): revised fake note for the synthetic group; invented for testing, not guidance.",
                        "    It continues on a second line to test comment continuation.",
                        "(2) Synthetic comment two (30th): fake surrogate-agent note for Mockazolin.",
                        "(3) Synthetic comment three (30th): fake note about Testopenem screening."],
        "comments_2b": ["(11) Synthetic comment eleven (30th): fake dosage note for Fakecillin in the Pseudomonas-like organism.",
                        "(12) Synthetic comment twelve (30th): SDD here means a fake dose-dependent category.",
                        "(13) Synthetic comment thirteen (30th): MIC only, no disk test for Imaginomyxin."],
    },
}

PROSE_1 = ("This synthetic document exists only to exercise a document ingestion pipeline. None of its statements are true laboratory guidance. "
           "The tables imitate the layout of an antimicrobial interpretive document: one table per organism group, one row per agent, a disk "
           "content column, zone diameter categories and MIC categories, and numbered comments. All agent names are invented and all numbers are fake.")
PROSE_2 = ("Use the synthetic tables by locating the organism group, then the agent row. Categories S, I and R are fake labels in this file. "
           "A dash means that no synthetic value is given. Comments are referenced by number in parentheses and printed after the table, sometimes "
           "on the following page. Readers must never apply these values to any real specimen.")
PROSE_QC = ("Synthetic quality control: the imaginary control strain SYN-QC-1 is said to give fake zone ranges with Fakecillin. This paragraph only "
            "tests section-aware chunking of prose that is long enough to be split into more than one chunk with a small overlap between chunks. "
            "It repeats some filler sentences about invented procedures so that the chunker has enough text to work with. Invented procedure step one "
            "describes a fake incubation of a fake plate. Invented procedure step two describes reading a fake zone with a fake ruler. Invented "
            "procedure step three describes recording a fake result in a fake worksheet. None of this is real.")
PROSE_APPX = ("Appendix S (synthetic). Glossary of invented terms: Fakecillin is not a drug; Testomycin is not a drug; the Pseudomonas-like organism "
              "is not an organism. Edition note: this edition text is synthetic.")


def _wrap(text, width=105):
    out, line = [], ""
    for w in text.split():
        if len(line) + len(w) + 1 > width:
            out.append(line)
            line = w
        else:
            line = (line + " " + w).strip()
    if line:
        out.append(line)
    return out


def _row_line(r):
    if r[1] is None:
        return r[0]
    g, agent, disk, zs, zi, zr, ms, mi, mr, refs = r
    cells = [g.ljust(13), agent.ljust(26), disk.ljust(12), zs.ljust(10), zi.ljust(10), zr.ljust(26), ms.ljust(10), mi.ljust(10), mr.ljust(10), refs]
    return " ".join(cells).rstrip()


def pages_for(ed_key):
    """The text lines of every page (list of lists).  Line 0 of every page is the banner."""
    e = EDITIONS[ed_key]
    head = [BANNER, "%s  %s (%d)" % ("Synthetic Guideline SG100", e["edition"], e["year"])]
    pages = []
    p = head + ["", DOC_TITLE, "", "1 Introduction"] + _wrap(PROSE_1) + ["", "2 Scope"] + _wrap(PROSE_2)
    pages.append(p)
    p = head + ["", "Table 2A. Zone Diameter and MIC Breakpoints for Synthetic Enterobacterales-like group", ""] + HEADER_LINES
    p += [_row_line(r) for r in e["t2a_p1"]]
    pages.append(p)
    p = head + ["", "Table 2A. Synthetic Enterobacterales-like group (Continued)", ""] + HEADER_LINES
    p += [_row_line(r) for r in e["t2a_p2"]]
    p += ["", "Table 2A Comments"] + e["comments_2a"]
    pages.append(p)
    p = head + ["", "Table 2B-1. Zone Diameter and MIC Breakpoints for Synthetic Pseudomonas-like organism", ""] + HEADER_LINES
    rows = [_row_line(r) for r in e["t2b"]]
    # the Decoyfepime reference is printed on a continuation line (wrapped comment column)
    rows = [ln.replace("(12)", "").rstrip() if "Decoyfepime" in ln else ln for ln in rows]
    idx = next(i for i, ln in enumerate(rows) if "Decoyfepime" in ln)
    rows.insert(idx + 1, " " * 110 + "(12)")
    p += rows + ["", "Table 2B-1 Comments"] + e["comments_2b"]
    pages.append(p)
    p = head + ["", "3 Synthetic Quality Control"] + _wrap(PROSE_QC) + ["", "3.1 Synthetic Storage of Control Strains"] + _wrap(PROSE_QC[:400])
    pages.append(p)
    p = head + ["", "Appendix S. Synthetic Glossary"] + _wrap(PROSE_APPX)
    pages.append(p)
    n = len(pages)
    return [pg + ["", "SYNTHETIC — FAKE VALUES — page %d of %d" % (i + 1, n)] for i, pg in enumerate(pages)]


# ---------------------------------------------------------------------------------------------------------------------- builtin PDF writer (stdlib)
def _pdf_str(s):
    b = s.encode("cp1252", "replace")
    return b"(" + b.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)") + b")"


def write_pdf_builtin(path, pages, title):
    objs = []                                       # index i -> object number i+1

    def add(body):
        objs.append(body)
        return len(objs)

    font = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier /Encoding /WinAnsiEncoding /FirstChar 32 /LastChar 255 /Widths ["
               + b" ".join([b"600"] * 224) + b"] >>")      # explicit monospace widths: layout-mode extractors place every column exactly
    pages_num = len(objs) + 1 + 1                   # reserved below (catalog first, then pages)
    catalog = add(b"<< /Type /Catalog /Pages %d 0 R >>" % pages_num)
    pages_obj = add(b"")                            # placeholder
    kids = []
    for lines in pages:
        ops = [b"BT", b"/F1 7 Tf", b"9 TL", b"36 %d Td" % (PAGE_H - 40)]
        for ln in lines:
            ops.append(_pdf_str(ln) + b" Tj T*")
        ops.append(b"ET")
        stream = b"\n".join(ops)
        content = add(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
        page = add(b"<< /Type /Page /Parent %d 0 R /MediaBox [0 0 %d %d] /Resources << /Font << /F1 %d 0 R >> >> /Contents %d 0 R >>"
                   % (pages_obj, PAGE_W, PAGE_H, font, content))
        kids.append(page)
    objs[pages_obj - 1] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (b" ".join(b"%d 0 R" % k for k in kids), len(kids))
    info = add(b"<< /Title " + _pdf_str(title) + b" /Producer (make_synthetic_m100_v1 builtin) >>")
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for i, body in enumerate(objs):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % (i + 1) + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    for off in offsets:
        out += b"%010d 00000 n \n" % off
    out += b"trailer\n<< /Size %d /Root %d 0 R /Info %d 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, catalog, info, xref)
    _write_new(path, bytes(out))


def write_pdf_reportlab(path, pages, title):
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas
    tmp = path + ".tmp"
    c = canvas.Canvas(tmp, pagesize=letter, invariant=1)
    c.setTitle(title)
    for lines in pages:
        c.setFont("Courier", 7)
        y = PAGE_H - 40
        for ln in lines:
            c.drawString(36, y, ln)
            y -= 9
        c.showPage()
    c.save()
    with open(tmp, "rb") as f:
        data = f.read()
    os.unlink(tmp)
    _write_new(path, data)


def _write_new(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)   # never overwrite
    with os.fdopen(fd, "wb") as f:
        f.write(data)


# ---------------------------------------------------------------------------------------------------------------------- stdlib text check (builtin PDFs only)
def extract_pages_builtin(path):
    """Text lines per page of a PDF written by write_pdf_builtin (uncompressed '(...) Tj T*' streams).  Not a general PDF parser."""
    data = open(path, "rb").read()
    out = []
    for m in re.finditer(rb"stream\n(.*?)\nendstream", data, re.S):
        lines = []
        for sm in re.finditer(rb"\(((?:\\.|[^\\)])*)\) Tj", m.group(1), re.S):
            raw = re.sub(rb"\\(.)", rb"\1", sm.group(1))
            lines.append(raw.decode("cp1252", "replace"))
        out.append("\n".join(lines))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description="SYNTHETIC guideline PDFs (fake values, not CLSI)")
    ap.add_argument("--out-dir")
    ap.add_argument("--engine", choices=("builtin", "reportlab"), default="builtin")
    ap.add_argument("--check")
    a = ap.parse_args(argv)
    if a.check:
        pages = extract_pages_builtin(a.check)
        ok = bool(pages) and all("SYNTHETIC" in p for p in pages)
        print("pages=%d banner_on_every_page=%s" % (len(pages), ok))
        return 0 if ok else 1
    if not a.out_dir:
        ap.error("--out-dir is required")
    os.makedirs(a.out_dir, exist_ok=True)
    for key in ("27", "30"):
        e = EDITIONS[key]
        path = os.path.join(a.out_dir, e["file"])
        if os.path.exists(path):
            print("refusing to overwrite %s" % path, file=sys.stderr)
            return 2
        title = "%s - %s (%d)" % (BANNER, e["edition"], e["year"])
        (write_pdf_reportlab if a.engine == "reportlab" else write_pdf_builtin)(path, pages_for(key), title)
        print("wrote %s (%d pages)" % (path, len(pages_for(key))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
