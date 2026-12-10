"""T33-IMP-01: the rule review can read the micro / AST data that is really in OpenELIS (instead of only the synthetic fixture).

* Reads ONLY the lab-unit-scoped ``de_scope.micro_*`` views (migration 006) through ``scoped_connection`` (the logged-in user's scope, read-only, fail-closed): a single-unit user
  reviews that unit's isolates, an admin / all-scope login the whole site.  The views expose no patient / person column.
* Organism / antibiotic names are mapped to the WHONET-style keys the rules use (``whonet_code`` when the catalogue has one, else the display name).  Breakpoints still come from the
  configured synthetic breakpoint table (``CDSS_FIXTURE_DIR/breakpoints_synthetic.json``): OpenELIS holds no breakpoint standard for this data.
* The result is aggregated by the caller: no per-isolate / per-person identifier leaves this module.
"""
from __future__ import annotations

import logging
import re
from typing import Dict, Iterator, List, Optional, Tuple

from sqlalchemy import Engine, text

from app.clinical.ast_rules import IsolateInput, ReadingInput
from app.core.auth import AgentUserContext
from app.core.config import Settings
from app.db.scoped import scoped_connection

logger = logging.getLogger(__name__)

MAX_ISOLATES = 20000

_ORG = {   # display-name stem -> organism_key used by ast_rules / the synthetic breakpoint table
    "escherichia coli": "ecoli", "klebsiella pneumoniae": "kpn", "enterobacter cloacae": "ecl", "proteus mirabilis": "pmi", "morganella morganii": "mmo",
    "pseudomonas aeruginosa": "pae", "acinetobacter baumannii": "aba", "staphylococcus aureus": "sau", "enterococcus faecalis": "efa", "enterococcus faecium": "efm",
    "staphylococcus epidermidis": "cons", "coagulase-negative": "cons", "streptococcus agalactiae": "sag", "stenotrophomonas maltophilia": "sma",
    "candida albicans": "cal", "candida glabrata": "cgl", "providencia": "prv", "proteus vulgaris": "pro",
}
_ABX = {
    "amikacin": "AMK", "amoxicillin/clavulanate": "AMC", "ampicillin": "AMP", "ampicillin/sulbactam": "SAM", "aztreonam": "ATM", "cefazolin": "CFZ", "cefepime": "FEP",
    "cefiderocol": "FDC", "cefoxitin": "FOX", "cefoxitin screen": "FOX", "ceftazidime": "CAZ", "ceftazidime/avibactam": "CZA", "ceftolozane/tazobactam": "C/T", "ceftriaxone": "CRO",
    "cefotaxime": "CTX", "cefuroxime": "CXM", "ciprofloxacin": "CIP", "clindamycin": "CLI", "colistin": "CST", "daptomycin": "DAP", "doxycycline": "DOX", "ertapenem": "ETP",
    "erythromycin": "ERY", "fosfomycin": "FOS", "gentamicin": "GEN", "gentamicin high-level": "GEH", "imipenem": "IPM", "levofloxacin": "LVX", "linezolid": "LNZ", "meropenem": "MEM",
    "doripenem": "DOR", "minocycline": "MNO", "nitrofurantoin": "NIT", "oxacillin": "OXA", "penicillin": "PEN", "piperacillin/tazobactam": "TZP", "streptomycin": "STR",
    "teicoplanin": "TEC", "tmp/smx": "SXT", "trimethoprim/sulfamethoxazole": "SXT", "tetracycline": "TCY", "tobramycin": "TOB", "vancomycin": "VAN",
}
_SIR = {"SUSCEPTIBLE": "S", "INTERMEDIATE": "I", "RESISTANT": "R", "S": "S", "I": "I", "R": "R"}
_PHENO = re.compile(r"/\s*(.+)$")


def organism_key(name: Optional[str], whonet: Optional[str]) -> str:
    if whonet and whonet.strip().lower() in set(_ORG.values()):
        return whonet.strip().lower()
    n = (name or "").strip().lower()
    for stem, key in _ORG.items():
        if n.startswith(stem):
            return key
    return re.sub(r"[^a-z0-9]+", "_", n)[:30] or "unknown"


def antibiotic_code(name: Optional[str], whonet: Optional[str]) -> str:
    if whonet and whonet.strip():
        return whonet.strip().upper()
    return _ABX.get((name or "").strip().lower(), re.sub(r"[^A-Za-z0-9]+", "", (name or "").upper())[:8] or "UNK")


_ISOLATE_SQL = "SELECT isolate_id, organism_name, organism_whonet, reported_organism_text FROM de_scope.micro_isolate LIMIT :n"
_READING_SQL = ("SELECT isolate_id, antibiotic_name, antibiotic_whonet, method, raw_text, units, interpretation, override_interpretation, instrument_interpretation "
                "FROM de_scope.micro_ast_reading ORDER BY isolate_id, entry_sequence NULLS LAST LIMIT :n")
_FLAG_SQL = "SELECT isolate_id, analyzer_expert_flags FROM de_scope.micro_ast_run WHERE analyzer_expert_flags IS NOT NULL LIMIT :n"


def _mic_text(raw_text: Optional[str]) -> Optional[str]:
    """'>=8 ug/mL' -> '>=8' (the rules parse an operator + number)."""
    if raw_text is None:
        return None
    m = re.match(r"\s*([<>]=?|=)?\s*([0-9]+(?:\.[0-9]+)?)", str(raw_text))
    return f"{m.group(1) or ''}{m.group(2)}" if m else str(raw_text)


class OEMicroDataset:
    """The isolates visible to ONE user (scope enforced by the database views); aggregate use only."""

    def __init__(self, inputs: List[IsolateInput]) -> None:
        self.inputs = inputs

    def __len__(self) -> int:
        return len(self.inputs)

    def iter_inputs(self) -> Iterator[IsolateInput]:
        return iter(self.inputs)


def load_oe_dataset(engine: Optional[Engine], user_ctx: AgentUserContext, settings: Settings) -> Optional[OEMicroDataset]:
    """None = OpenELIS data cannot be read here (no PostgreSQL engine / views missing / query failed): the caller falls back to the fixture or reports unavailability."""
    if engine is None or engine.dialect.name != "postgresql":
        return None
    try:
        with scoped_connection(engine, user_ctx, settings, 10000) as conn:
            iso_rows = conn.execute(text(_ISOLATE_SQL), {"n": MAX_ISOLATES}).fetchall()
            rd_rows = conn.execute(text(_READING_SQL), {"n": MAX_ISOLATES * 40}).fetchall() if iso_rows else []
            fl_rows = conn.execute(text(_FLAG_SQL), {"n": MAX_ISOLATES * 4}).fetchall() if iso_rows else []
    except Exception as exc:  # noqa: BLE001  views missing (migration 006 not applied) / timeout / permission -> caller decides
        logger.warning("OE micro data read failed (%s)", type(exc).__name__)
        return None
    readings: Dict[str, List[ReadingInput]] = {}
    for iid, abx, abx_w, method, raw, _units, interp, override, instr in rd_rows:
        m = (method or "MIC").upper()
        readings.setdefault(iid, []).append(ReadingInput(
            antibiotic_code=antibiotic_code(abx, abx_w), method=m if m in ("MIC", "DISK", "SCREEN") else "MIC", raw_text=_mic_text(raw),
            instrument_sir=_SIR.get(str(instr or "").upper()), override_sir=_SIR.get(str(override or "").upper()), reported_sir=_SIR.get(str(interp or "").upper())))
    flags: Dict[str, List[str]] = {}
    for iid, f in fl_rows:
        flags.setdefault(iid, []).extend(x.strip() for x in re.split(r"[;,|]", str(f)) if x.strip())
    out: List[IsolateInput] = []
    for iid, name, whonet, reported in iso_rows:
        key = organism_key(name, whonet)
        pheno = _PHENO.search(reported or "")
        out.append(IsolateInput(
            isolate_id=str(iid), organism_key=key, organism_name=name or "", is_yeast=key in ("cal", "cgl") or "candida" in (name or "").lower(),
            readings=readings.get(iid, []), analyzer_flags=flags.get(iid, []), report_flags=[pheno.group(1).strip()] if pheno else [], confirm_tests=[]))
    return OEMicroDataset(out)
