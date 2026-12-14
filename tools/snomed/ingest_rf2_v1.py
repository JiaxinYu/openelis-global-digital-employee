#!/usr/bin/env python3
"""Build the read-only SNOMED CT lookup database (SQLite) from one or more RF2 *Snapshot* releases (local-knowledge 1214).

Operator doc: docs/digital-employee/snomed_rf2_ingest_1214_v1.md.  Stdlib only, Python >= 3.9.

    python3 tools/snomed/ingest_rf2_v1.py --rf2 /data/snomed/rf2/SnomedCT_InternationalRF2_... \\
                                          --rf2 /data/snomed/rf2/SnomedCT_..._TW_... \\
                                          --out /data/snomed/snomed_tw_20260901_v1.sqlite
    python3 tools/snomed/ingest_rf2_v1.py --rf2 FOLDER --dry-run          # scan + counts only, writes nothing
    python3 tools/snomed/ingest_rf2_v1.py --rf2 FOLDER --out X --limit 1000   # smoke run: first N rows of every file

What it reads (searched recursively for directories named ``Snapshot`` under every --rf2 folder):
  Snapshot/Terminology/sct2_Concept_Snapshot*_*.txt
  Snapshot/Terminology/sct2_Description_Snapshot*-*_*.txt          (every language file)
  Snapshot/Terminology/sct2_TextDefinition_Snapshot*-*_*.txt       (optional)
  Snapshot/Terminology/sct2_Relationship_Snapshot*_*.txt           (inferred; StatedRelationship / ConcreteValues are ignored)
  Snapshot/Refset/Language/der2_cRefset_LanguageSnapshot*-*_*.txt

Semantics: every row is staged (active AND inactive) keyed by its id; when the same id appears in more than one folder the row
with the later effectiveTime wins (an extension can inactivate an International row).  Afterwards only ACTIVE rows are kept:
active concepts; active descriptions of active concepts; active IS-A relationships (typeId 116680003) between active concepts;
active language refset members (acceptability per refset -> description.preferred_in JSON {refsetId: "P"|"A"}).
Every SCTID read is checked (digits, length 6..18, no leading zero, Verhoeff check digit, partition matching the file);
a row with a bad identifier is skipped and counted (warning on stderr).

Output tables (schema_version 1):
  concept(id TEXT PK, effective_time, module_id, definition_status, semantic_tag)
  description(id INTEGER PK = SCTID, concept_id TEXT, term, lang 'en'|'zh-TW'|..., type 'fsn'|'synonym'|'definition',
              case_sig, effective_time, module_id, preferred_in JSON, is_preferred_any INT, is_acceptable_any INT)
  isa(child TEXT, parent TEXT)                  -- direct IS-A only; ancestors via a recursive CTE (no closure table:
                                                --  keeps the file small and the build simple; depth-capped queries are fast)
  meta(key TEXT PK, value TEXT)                 -- release folder names (basename only), effective times, module ids, counts ...
  term_fts      FTS5 (unicode61 remove_diacritics 2) over fsn + synonym terms (external content = description, rowid = id)
  term_fts_tri  FTS5 (trigram) over the same terms, for zh-TW substring search (>= 3 characters; shorter -> LIKE fallback)

The DB is built into a temporary file next to --out and renamed at the end; an existing --out is never overwritten.
Progress goes to stderr; the final summary (JSON) goes to stdout.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Tuple

SCHEMA_VERSION = "1"
BATCH = 5000
PROGRESS_EVERY = 200_000

FSN = "900000000000003001"
SYNONYM = "900000000000013009"
PREFERRED = "900000000000548007"
ACCEPTABLE = "900000000000549004"
IS_A = "116680003"

H_CONCEPT = ["id", "effectiveTime", "active", "moduleId", "definitionStatusId"]
H_DESC = ["id", "effectiveTime", "active", "moduleId", "conceptId", "languageCode", "typeId", "term", "caseSignificanceId"]
H_REL = ["id", "effectiveTime", "active", "moduleId", "sourceId", "destinationId", "relationshipGroup", "typeId",
         "characteristicTypeId", "modifierId"]
H_LANG = ["id", "effectiveTime", "active", "moduleId", "refsetId", "referencedComponentId", "acceptabilityId"]

# ---------------------------------------------------------------------------------------------------------------- SCTID checks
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


def verhoeff_ok(digits: str) -> bool:
    c = 0
    for i, ch in enumerate(reversed(digits)):
        c = _D[c][_P[i % 8][ord(ch) - 48]]
    return c == 0


def sctid_ok(s: str, partitions: Sequence[str] = ("00", "01", "02", "10", "11", "12")) -> bool:
    return bool(_SCTID_SHAPE.match(s)) and s[-3:-1] in partitions and verhoeff_ok(s)


CONCEPT_PART = ("00", "10")
DESC_PART = ("01", "11")
REL_PART = ("02", "12")


def _semantic_tag(fsn: str) -> str:
    m = re.search(r"\(([^()]{1,60})\)\s*$", fsn or "")
    return m.group(1).strip().lower() if m else ""


# ---------------------------------------------------------------------------------------------------------------- discovery
class IngestError(Exception):
    pass


def _lang_tag(name: str) -> str:
    m = re.search(r"Snapshot-([A-Za-z]{2,3}(?:-[A-Za-z0-9]{1,8})*)_", name)
    return m.group(1) if m else ""


def find_snapshot_dirs(folder: Path) -> List[Path]:
    out: List[Path] = []
    for dirpath, dirnames, _files in os.walk(folder):
        dirnames.sort()
        if os.path.basename(dirpath) == "Snapshot":
            out.append(Path(dirpath))
            dirnames[:] = []
    return out


def discover(folders: Sequence[Path]) -> List[Dict[str, Any]]:
    """[{release, snapshot, concept: [...], description: [...], textdef: [...], relationship: [...], language: [...]}] per Snapshot dir."""
    out = []
    for f in folders:
        if not f.is_dir():
            raise IngestError(f"not a folder: {f.name}")
        snaps = find_snapshot_dirs(f)
        if not snaps:
            raise IngestError(f"no Snapshot directory under {f.name}")
        for s in snaps:
            term, lang = s / "Terminology", s / "Refset" / "Language"
            rec = {
                "release": s.parent.name, "snapshot": s,
                "concept": sorted(term.glob("sct2_Concept_Snapshot*_*.txt")),
                "description": sorted(term.glob("sct2_Description_Snapshot*-*_*.txt")),
                "textdef": sorted(term.glob("sct2_TextDefinition_Snapshot*-*_*.txt")),
                "relationship": sorted(term.glob("sct2_Relationship_Snapshot*_*.txt")),
                "language": sorted(lang.glob("der2_cRefset_LanguageSnapshot*-*_*.txt")),
            }
            if not (rec["concept"] or rec["description"] or rec["relationship"]):
                raise IngestError(f"no RF2 terminology files under {s.parent.name}/Snapshot")
            out.append(rec)
    return out


# ---------------------------------------------------------------------------------------------------------------- streaming reader
class FileStats:
    def __init__(self, name: str) -> None:
        self.name = name
        self.read = 0
        self.active = 0
        self.inactive = 0
        self.invalid_id = 0
        self.malformed = 0
        self.max_effective_time = ""

    def as_dict(self) -> Dict[str, Any]:
        return {"file": self.name, "rows": self.read, "active": self.active, "inactive": self.inactive,
                "invalid_id": self.invalid_id, "malformed": self.malformed, "max_effective_time": self.max_effective_time}


def iter_rows(path: Path, header: Sequence[str], stats: FileStats, limit: Optional[int], progress: Callable[[str], None]) -> Iterator[List[str]]:
    """Yield data rows (list of columns) one at a time.  Never holds the file in memory."""
    with open(path, "r", encoding="utf-8-sig", newline="") as fh:
        first = fh.readline().rstrip("\r\n").split("\t")
        if first != list(header):
            raise IngestError(f"unexpected header in {path.name}")
        n = len(header)
        for line in fh:
            if limit is not None and stats.read >= limit:
                break
            line = line.rstrip("\r\n")
            if not line:
                continue
            stats.read += 1
            if stats.read % PROGRESS_EVERY == 0:
                progress(f"  {path.name}: {stats.read:,} rows")
            cols = line.split("\t")
            if len(cols) != n or not re.fullmatch(r"\d{8}", cols[1]) or cols[2] not in ("0", "1"):
                stats.malformed += 1
                continue
            if cols[1] > stats.max_effective_time:
                stats.max_effective_time = cols[1]
            yield cols


# ---------------------------------------------------------------------------------------------------------------- schema
STAGING = """
CREATE TABLE stg_concept(id TEXT PRIMARY KEY, effective_time TEXT, active INT, module_id TEXT, definition_status TEXT);
CREATE TABLE stg_description(id INTEGER PRIMARY KEY, effective_time TEXT, active INT, module_id TEXT, concept_id TEXT, lang TEXT,
                             type TEXT, term TEXT, case_sig TEXT);
CREATE TABLE stg_isa(id INTEGER PRIMARY KEY, effective_time TEXT, active INT, child TEXT, parent TEXT);
CREATE TABLE stg_lang(id TEXT PRIMARY KEY, effective_time TEXT, active INT, refset_id TEXT, description_id INTEGER, acc TEXT);
"""
FINAL = """
CREATE TABLE concept(id TEXT PRIMARY KEY, effective_time TEXT NOT NULL, module_id TEXT NOT NULL, definition_status TEXT NOT NULL,
                     semantic_tag TEXT NOT NULL DEFAULT '');
CREATE TABLE description(id INTEGER PRIMARY KEY, concept_id TEXT NOT NULL, term TEXT NOT NULL, lang TEXT NOT NULL, type TEXT NOT NULL,
                         case_sig TEXT NOT NULL, effective_time TEXT NOT NULL, module_id TEXT NOT NULL,
                         preferred_in TEXT NOT NULL DEFAULT '{}', is_preferred_any INTEGER NOT NULL DEFAULT 0,
                         is_acceptable_any INTEGER NOT NULL DEFAULT 0);
CREATE TABLE isa(child TEXT NOT NULL, parent TEXT NOT NULL, PRIMARY KEY(child, parent)) WITHOUT ROWID;
CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
INDEXES = """
CREATE INDEX ix_description_concept ON description(concept_id, type, lang);
CREATE INDEX ix_description_lang ON description(lang, type);
CREATE INDEX ix_isa_parent ON isa(parent, child);
CREATE INDEX ix_concept_tag ON concept(semantic_tag);
"""

_UPSERT = {
    "concept": ("INSERT INTO stg_concept VALUES(?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET effective_time=excluded.effective_time, "
                "active=excluded.active, module_id=excluded.module_id, definition_status=excluded.definition_status "
                "WHERE excluded.effective_time >= stg_concept.effective_time"),
    "description": ("INSERT INTO stg_description VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET effective_time=excluded.effective_time, "
                    "active=excluded.active, module_id=excluded.module_id, concept_id=excluded.concept_id, lang=excluded.lang, "
                    "type=excluded.type, term=excluded.term, case_sig=excluded.case_sig "
                    "WHERE excluded.effective_time >= stg_description.effective_time"),
    "isa": ("INSERT INTO stg_isa VALUES(?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET effective_time=excluded.effective_time, "
            "active=excluded.active, child=excluded.child, parent=excluded.parent WHERE excluded.effective_time >= stg_isa.effective_time"),
    "lang": ("INSERT INTO stg_lang VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET effective_time=excluded.effective_time, "
             "active=excluded.active, refset_id=excluded.refset_id, description_id=excluded.description_id, acc=excluded.acc "
             "WHERE excluded.effective_time >= stg_lang.effective_time"),
}


def fts5_available(con: sqlite3.Connection, tokenize: str) -> bool:
    try:
        con.execute(f"CREATE VIRTUAL TABLE temp._probe USING fts5(x, tokenize='{tokenize}')")
        con.execute("DROP TABLE temp._probe")
        return True
    except sqlite3.OperationalError:
        return False


# ---------------------------------------------------------------------------------------------------------------- row converters
def _desc_lang(code: str, file_tag: str) -> str:
    code = (code or "").strip()
    if file_tag and file_tag.lower().startswith(code.lower()):
        return file_tag
    return code


def _rows_concept(rows: Iterator[List[str]], st: FileStats) -> Iterator[Tuple]:
    for c in rows:
        if not (sctid_ok(c[0], CONCEPT_PART) and sctid_ok(c[3], CONCEPT_PART) and sctid_ok(c[4], CONCEPT_PART)):
            st.invalid_id += 1
            continue
        act = int(c[2])
        st.active += act
        st.inactive += 1 - act
        yield (c[0], c[1], act, c[3], c[4])


def _rows_description(rows: Iterator[List[str]], st: FileStats, file_tag: str, definition: bool) -> Iterator[Tuple]:
    for c in rows:
        if not (sctid_ok(c[0], DESC_PART) and sctid_ok(c[3], CONCEPT_PART) and sctid_ok(c[4], CONCEPT_PART) and sctid_ok(c[6], CONCEPT_PART)):
            st.invalid_id += 1
            continue
        typ = "definition" if definition else ("fsn" if c[6] == FSN else "synonym" if c[6] == SYNONYM else "")
        if not typ or not c[7].strip():
            st.malformed += 1
            continue
        act = int(c[2])
        st.active += act
        st.inactive += 1 - act
        yield (int(c[0]), c[1], act, c[3], c[4], _desc_lang(c[5], file_tag), typ, c[7].strip(), c[8])


def _rows_relationship(rows: Iterator[List[str]], st: FileStats) -> Iterator[Tuple]:
    for c in rows:
        if not (sctid_ok(c[0], REL_PART) and sctid_ok(c[4], CONCEPT_PART) and sctid_ok(c[5], CONCEPT_PART) and sctid_ok(c[7], CONCEPT_PART)):
            st.invalid_id += 1
            continue
        act = int(c[2])
        st.active += act
        st.inactive += 1 - act
        if c[7] == IS_A:
            yield (int(c[0]), c[1], act, c[4], c[5])


def _rows_language(rows: Iterator[List[str]], st: FileStats) -> Iterator[Tuple]:
    for c in rows:
        if not (sctid_ok(c[4], CONCEPT_PART) and sctid_ok(c[5], DESC_PART) and sctid_ok(c[6], CONCEPT_PART)):
            st.invalid_id += 1
            continue
        act = int(c[2])
        st.active += act
        st.inactive += 1 - act
        acc = "P" if c[6] == PREFERRED else "A" if c[6] == ACCEPTABLE else ""
        if acc:
            yield (c[0], c[1], act, c[4], int(c[5]), acc)


def _batched(it: Iterator[Tuple], n: int = BATCH) -> Iterator[List[Tuple]]:
    buf: List[Tuple] = []
    for x in it:
        buf.append(x)
        if len(buf) >= n:
            yield buf
            buf = []
    if buf:
        yield buf


# ---------------------------------------------------------------------------------------------------------------- build
def _progress_fn(quiet: bool) -> Callable[[str], None]:
    def _p(msg: str) -> None:
        if not quiet:
            print(msg, file=sys.stderr, flush=True)
    return _p


def _file_plan(releases: List[Dict[str, Any]]) -> List[Tuple[str, Path, str]]:
    plan = []
    for r in releases:
        plan += [("concept", p, r["release"]) for p in r["concept"]]
        plan += [("description", p, r["release"]) for p in r["description"]]
        plan += [("textdef", p, r["release"]) for p in r["textdef"]]
        plan += [("relationship", p, r["release"]) for p in r["relationship"]]
        plan += [("language", p, r["release"]) for p in r["language"]]
    return plan


_HEADERS = {"concept": H_CONCEPT, "description": H_DESC, "textdef": H_DESC, "relationship": H_REL, "language": H_LANG}


def _convert(kind: str, path: Path, rows: Iterator[List[str]], st: FileStats) -> Tuple[str, Iterator[Tuple]]:
    if kind == "concept":
        return "concept", _rows_concept(rows, st)
    if kind in ("description", "textdef"):
        return "description", _rows_description(rows, st, _lang_tag(path.name), kind == "textdef")
    if kind == "relationship":
        return "isa", _rows_relationship(rows, st)
    return "lang", _rows_language(rows, st)


def scan(folders: Sequence[Path], limit: Optional[int] = None, quiet: bool = False) -> Dict[str, Any]:
    """--dry-run: read + validate every file, count rows; writes nothing."""
    progress = _progress_fn(quiet)
    releases = discover(folders)
    files = []
    for kind, path, rel in _file_plan(releases):
        st = FileStats(f"{rel}/{path.name}")
        progress(f"scanning {st.name}")
        _tbl, it = _convert(kind, path, iter_rows(path, _HEADERS[kind], st, limit, progress), st)
        for _ in it:
            pass
        files.append({"kind": kind, **st.as_dict()})
    invalid = sum(f["invalid_id"] for f in files)
    if invalid:
        progress(f"WARNING: {invalid} row(s) with an invalid SCTID were skipped")
    return {"dry_run": True, "releases": [r["release"] for r in releases], "files": files, "invalid_id_rows": invalid}


def build(folders: Sequence[Path], out: Path, limit: Optional[int] = None, quiet: bool = False) -> Dict[str, Any]:
    out = Path(out)
    if out.exists():
        raise IngestError(f"refusing to overwrite existing file: {out.name}")
    if not out.parent.is_dir():
        raise IngestError("output folder does not exist")
    progress = _progress_fn(quiet)
    releases = discover(folders)
    tmp = out.with_name(f".{out.name}.tmp-{os.getpid()}")
    if tmp.exists():
        tmp.unlink()
    t0 = time.monotonic()
    con = sqlite3.connect(str(tmp), isolation_level=None)
    try:
        con.execute("PRAGMA journal_mode=OFF")
        con.execute("PRAGMA synchronous=OFF")
        con.execute("PRAGMA temp_store=FILE")
        con.execute("PRAGMA cache_size=-65536")
        con.executescript(STAGING + FINAL)
        files = []
        for kind, path, rel in _file_plan(releases):
            st = FileStats(f"{rel}/{path.name}")
            progress(f"loading {st.name}")
            tbl, it = _convert(kind, path, iter_rows(path, _HEADERS[kind], st, limit, progress), st)
            con.execute("BEGIN")
            for chunk in _batched(it):
                con.executemany(_UPSERT[tbl], chunk)
            con.execute("COMMIT")
            files.append({"kind": kind, **st.as_dict()})
        invalid = sum(f["invalid_id"] for f in files)
        if invalid:
            progress(f"WARNING: {invalid} row(s) with an invalid SCTID were skipped")

        progress("keeping active rows only")
        con.execute("BEGIN")
        con.execute("INSERT INTO concept(id, effective_time, module_id, definition_status) "
                    "SELECT id, effective_time, module_id, definition_status FROM stg_concept WHERE active=1")
        con.execute("INSERT INTO description(id, concept_id, term, lang, type, case_sig, effective_time, module_id) "
                    "SELECT d.id, d.concept_id, d.term, d.lang, d.type, d.case_sig, d.effective_time, d.module_id FROM stg_description d "
                    "WHERE d.active=1 AND d.concept_id IN (SELECT id FROM concept)")
        con.execute("INSERT OR IGNORE INTO isa(child, parent) SELECT child, parent FROM stg_isa "
                    "WHERE active=1 AND child IN (SELECT id FROM concept) AND parent IN (SELECT id FROM concept)")
        con.execute("COMMIT")

        progress("language reference sets -> acceptability")
        con.execute("BEGIN")
        cur = con.execute("SELECT l.description_id, l.refset_id, l.acc FROM stg_lang l WHERE l.active=1 "
                          "AND l.description_id IN (SELECT id FROM description) ORDER BY l.description_id, l.refset_id")
        upd = con.cursor()
        batch: List[Tuple] = []
        cur_id: Optional[int] = None
        accs: Dict[str, str] = {}

        def _flush_one() -> None:
            if cur_id is not None:
                batch.append((json.dumps(accs, sort_keys=True, separators=(",", ":")), int("P" in accs.values()), int(bool(accs)), cur_id))
        for did, refset, acc in cur:
            if did != cur_id:
                _flush_one()
                cur_id, accs = did, {}
                if len(batch) >= BATCH:
                    upd.executemany("UPDATE description SET preferred_in=?, is_preferred_any=?, is_acceptable_any=? WHERE id=?", batch)
                    batch = []
            accs[refset] = acc
        _flush_one()
        if batch:
            upd.executemany("UPDATE description SET preferred_in=?, is_preferred_any=?, is_acceptable_any=? WHERE id=?", batch)
        con.execute("COMMIT")

        progress("semantic tags")
        con.execute("BEGIN")
        cur = con.execute("SELECT concept_id, term FROM description WHERE type='fsn' ORDER BY concept_id, (lang LIKE 'en%') DESC, is_preferred_any DESC, id")
        batch, last = [], None
        for cid, term in cur:
            if cid == last:
                continue
            last = cid
            batch.append((_semantic_tag(term), cid))
            if len(batch) >= BATCH:
                upd.executemany("UPDATE concept SET semantic_tag=? WHERE id=?", batch)
                batch = []
        if batch:
            upd.executemany("UPDATE concept SET semantic_tag=? WHERE id=?", batch)
        con.execute("COMMIT")

        progress("dropping staging tables, building indexes")
        stats_counts = {
            "concepts_inactive_skipped": con.execute("SELECT count(*) FROM stg_concept WHERE active=0").fetchone()[0],
            "descriptions_inactive_skipped": con.execute("SELECT count(*) FROM stg_description WHERE active=0").fetchone()[0],
            "isa_inactive_skipped": con.execute("SELECT count(*) FROM stg_isa WHERE active=0").fetchone()[0],
            "language_inactive_skipped": con.execute("SELECT count(*) FROM stg_lang WHERE active=0").fetchone()[0],
        }
        con.executescript("DROP TABLE stg_concept; DROP TABLE stg_description; DROP TABLE stg_isa; DROP TABLE stg_lang;")
        con.executescript(INDEXES)

        progress("full-text indexes")
        con.execute("CREATE VIRTUAL TABLE term_fts USING fts5(term, content='description', content_rowid='id', "
                    "tokenize='unicode61 remove_diacritics 2')")
        con.execute("INSERT INTO term_fts(rowid, term) SELECT id, term FROM description WHERE type IN ('fsn','synonym')")
        trigram = fts5_available(con, "trigram")
        if trigram:
            con.execute("CREATE VIRTUAL TABLE term_fts_tri USING fts5(term, content='description', content_rowid='id', tokenize='trigram')")
            con.execute("INSERT INTO term_fts_tri(rowid, term) SELECT id, term FROM description WHERE type IN ('fsn','synonym')")
        else:
            progress("WARNING: this SQLite has no trigram tokenizer; zh-TW search will use the LIKE fallback only")

        def one(sql: str) -> int:
            return int(con.execute(sql).fetchone()[0])
        counts = {
            "concepts": one("SELECT count(*) FROM concept"),
            "descriptions": one("SELECT count(*) FROM description WHERE type!='definition'"),
            "fsn": one("SELECT count(*) FROM description WHERE type='fsn'"),
            "synonyms": one("SELECT count(*) FROM description WHERE type='synonym'"),
            "definitions": one("SELECT count(*) FROM description WHERE type='definition'"),
            "isa": one("SELECT count(*) FROM isa"),
            "invalid_id_rows": invalid,
            "malformed_rows": sum(f["malformed"] for f in files),
            **stats_counts,
        }
        langs = [r[0] for r in con.execute("SELECT DISTINCT lang FROM description ORDER BY lang")]
        modules = [r[0] for r in con.execute("SELECT DISTINCT module_id FROM concept ORDER BY module_id")]
        eff = sorted({f["max_effective_time"] for f in files if f["max_effective_time"]})
        file_times = sorted({m.group(1) for r in releases for k in ("concept", "description", "relationship")
                             for p in r[k] for m in [re.search(r"_(\d{8})\.txt$", p.name)] if m})
        meta = {
            "schema_version": SCHEMA_VERSION,
            "release_names": json.dumps([r["release"] for r in releases], ensure_ascii=False),
            "source_folders": json.dumps([Path(f).name for f in folders], ensure_ascii=False),
            "effective_time": (eff[-1] if eff else ""),
            "effective_times": json.dumps(eff),
            "file_effective_times": json.dumps(file_times),
            "module_ids": json.dumps(modules),
            "languages": json.dumps(langs),
            "build_time_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "counts": json.dumps(counts, sort_keys=True),
            "fts_trigram": "1" if trigram else "0",
            "ancestors": "recursive_cte",
            "limit": str(limit) if limit is not None else "",
        }
        con.executemany("INSERT INTO meta(key, value) VALUES(?, ?)", sorted(meta.items()))
        progress("ANALYZE + VACUUM")
        con.execute("ANALYZE")
        con.execute("PRAGMA journal_mode=DELETE")
        con.execute("VACUUM")
        con.close()
        con = None
        if out.exists():                                 # raced with another writer: never overwrite
            raise IngestError(f"refusing to overwrite existing file: {out.name}")
        os.replace(tmp, out)
    except BaseException:
        if con is not None:
            try:
                con.close()
            except Exception:  # noqa: BLE001
                pass
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    took = round(time.monotonic() - t0, 2)
    progress(f"done in {took}s -> {out.name}")
    return {"dry_run": False, "out": out.name, "releases": [r["release"] for r in releases], "counts": counts, "files": files, "seconds": took}


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Build the read-only SNOMED CT lookup SQLite from RF2 Snapshot folders.")
    ap.add_argument("--rf2", action="append", required=True, help="RF2 release folder (repeat: International + national extension)")
    ap.add_argument("--out", help="output .sqlite (must not exist)")
    ap.add_argument("--dry-run", action="store_true", help="scan and count only; write nothing")
    ap.add_argument("--limit", type=int, default=None, help="smoke test: stop after N rows per file")
    ap.add_argument("--quiet", action="store_true", help="no progress on stderr")
    a = ap.parse_args(argv)
    if a.limit is not None and a.limit < 1:
        ap.error("--limit must be >= 1")
    folders = [Path(f) for f in a.rf2]
    try:
        if a.dry_run:
            res = scan(folders, a.limit, a.quiet)
        else:
            if not a.out:
                ap.error("--out is required unless --dry-run")
            res = build(folders, Path(a.out), a.limit, a.quiet)
    except IngestError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(res, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
