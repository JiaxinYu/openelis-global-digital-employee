#!/usr/bin/env python3
"""Write a tiny, ENTIRELY INVENTED RF2 Snapshot release for tests (local-knowledge 1214).

Nothing here comes from a real SNOMED CT release: every concept / description / relationship identifier is invented (the
check digits are computed with the Verhoeff algorithm so the identifiers are well-formed), every term is an obviously fake
"Synthetic ..." / 「合成...」 label, and the extension namespace is an invented number.  Only a handful of well-known RF2
*metadata* constants (description types, acceptability, IS-A type, core module, en-US language refset) are reused so the
files have the shape a real release has.

Usage (stdlib only, Python >= 3.9):

    python3 tools/snomed/make_synthetic_rf2_v1.py --out tests/fixtures/snomed/synthetic_rf2_v1
    python3 tools/snomed/make_synthetic_rf2_v1.py --out /tmp/two --split      # International-like + TW-extension-like folders

Output is deterministic (no timestamps, sorted rows, uuid5 refset member ids).  Tab separated, CRLF line endings, UTF-8,
real RF2 header rows.  An existing release folder is never overwritten (exit code 2).
"""
from __future__ import annotations

import argparse
import sys
import uuid
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

# ---------------------------------------------------------------------------------------------------------------- Verhoeff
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
_INV = (0, 4, 3, 2, 1, 5, 6, 7, 8, 9)


def verhoeff_digit(digits: str) -> str:
    c = 0
    for i, ch in enumerate(reversed(digits)):
        c = _D[c][_P[(i + 1) % 8][int(ch)]]
    return str(_INV[c])


def make_sctid(item: int, partition: str, namespace: Optional[str] = None) -> str:
    """item identifier [+ 7-digit namespace] + 2-digit partition + Verhoeff check digit."""
    body = f"{item}{namespace or ''}{partition}"
    return body + verhoeff_digit(body)


def corrupt(sctid: str) -> str:
    """Same identifier with a WRONG check digit (used to prove the ingest skips and counts it)."""
    return sctid[:-1] + str((int(sctid[-1]) + 1) % 10)


# ---------------------------------------------------------------------------------------------------------------- metadata constants (RF2 metadata only)
CORE_MODULE = "900000000000207008"
FSN = "900000000000003001"
SYNONYM = "900000000000013009"
DEFINITION = "900000000000550004"
PREFERRED = "900000000000548007"
ACCEPTABLE = "900000000000549004"
EN_US_REFSET = "900000000000509007"
IS_A = "116680003"
PRIMITIVE = "900000000000074008"
INFERRED = "900000000000011006"
EXISTENTIAL = "900000000000451002"
CASE_INSENSITIVE = "900000000000448009"
INITIAL_INSENSITIVE = "900000000000020002"

NAMESPACE = "9990017"           # INVENTED 7-digit extension namespace (not taken from any registry)
_UUID_NS = uuid.UUID("6f1d5c0e-1214-4a3b-9c55-5e17e7a1c0de")   # invented uuid5 namespace for refset member ids

H_CONCEPT = ["id", "effectiveTime", "active", "moduleId", "definitionStatusId"]
H_DESC = ["id", "effectiveTime", "active", "moduleId", "conceptId", "languageCode", "typeId", "term", "caseSignificanceId"]
H_REL = ["id", "effectiveTime", "active", "moduleId", "sourceId", "destinationId", "relationshipGroup", "typeId",
         "characteristicTypeId", "modifierId"]
H_LANG = ["id", "effectiveTime", "active", "moduleId", "refsetId", "referencedComponentId", "acceptabilityId"]

INT_TIME = "20260131"
OLD_TIME = "20250731"
TW_TIME = "20260901"


# ---------------------------------------------------------------------------------------------------------------- the invented content
# key -> (format, item, fsn, en preferred synonym, [en acceptable synonyms], zh-TW preferred, [zh acceptable], parents, active)
#   format "S" = short format (partition 00, core module), "L" = long format (namespace, partition 10, TW module)
_CONCEPTS: List[Tuple[str, str, int, str, str, List[str], str, List[str], List[str], bool]] = [
    ("root", "S", 9910001, "Synthetic terminology root (metadata)", "Synthetic terminology root", [], "合成術語根節點", [], [], True),
    ("org", "S", 9910002, "Synthetic organism (organism)", "Synthetic organism", [], "合成生物", [], ["root"], True),
    ("bact", "S", 9910003, "Synthetic bacterium group (organism)", "Synthetic bacterium group", [], "合成細菌群", [], ["org"], True),
    ("alpha", "S", 9910004, "Synthetic organism alpha (organism)", "Synthetic organism alpha", ["Syn-alpha organism"], "合成菌甲",
     ["甲型合成菌"], ["bact"], True),
    ("alpha1", "S", 9910005, "Synthetic organism alpha variant one (organism)", "Synthetic organism alpha variant one", [],
     "合成菌甲第一型", [], ["alpha"], True),
    ("alpha1x", "S", 9910006, "Synthetic organism alpha variant one strain X (organism)", "Synthetic organism alpha strain X", [],
     "合成菌甲第一型X株", [], ["alpha1"], True),
    ("beta_org", "S", 9910007, "Synthetic organism beta (organism)", "Synthetic organism beta", [], "合成菌乙", [], ["bact"], True),
    ("gamma", "S", 9910008, "Synthetic organism gamma (organism)", "Synthetic organism gamma", [], "合成菌丙", [], ["bact"], True),
    ("finding", "S", 9910009, "Synthetic clinical finding (finding)", "Synthetic clinical finding", [], "合成臨床發現", [], ["root"], True),
    ("fbeta", "S", 9910010, "Synthetic finding beta (finding)", "Synthetic finding beta", ["Syn beta finding"], "合成發現乙", [],
     ["finding"], True),
    ("disorder", "S", 9910011, "Synthetic disorder (disorder)", "Synthetic disorder", [], "合成疾患", [], ["finding"], True),
    ("inf_alpha", "S", 9910012, "Synthetic infection by organism alpha (disorder)", "Synthetic organism alpha infection", [],
     "合成菌甲感染", [], ["disorder"], True),
    ("lung", "S", 9910013, "Synthetic lung disorder (disorder)", "Synthetic lung disorder", [], "合成肺部疾患", [], ["disorder"], True),
    ("lung_alpha", "S", 9910014, "Synthetic lung infection by organism alpha (disorder)", "Synthetic organism alpha lung infection", [],
     "合成菌甲肺部感染", [], ["inf_alpha", "lung"], True),                                   # multi-parent
    ("specimen", "S", 9910015, "Synthetic specimen (specimen)", "Synthetic specimen", [], "合成檢體", [], ["root"], True),
    ("sputum", "S", 9910016, "Synthetic sputum specimen (specimen)", "Synthetic sputum specimen", [], "合成痰液檢體", [], ["specimen"], True),
    ("blood", "S", 9910017, "Synthetic blood specimen (specimen)", "Synthetic blood specimen", [], "合成血液檢體", [], ["specimen"], True),
    ("proc", "S", 9910018, "Synthetic procedure (procedure)", "Synthetic procedure", [], "合成處置", [], ["root"], True),
    ("culture", "S", 9910019, "Synthetic culture procedure (procedure)", "Synthetic culture", [], "合成培養", [], ["proc"], True),
    ("subst", "S", 9910020, "Synthetic substance (substance)", "Synthetic substance", [], "合成物質", [], ["root"], True),
    ("delta", "S", 9910021, "Synthetic substance delta (substance)", "Synthetic substance delta", [], "合成物質丁", [], ["subst"], True),
    ("cafe", "S", 9910022, "Synthetic café-au-lait finding (finding)", "Synthetic café-au-lait patch", [], "合成咖啡斑", [], ["finding"], True),
    ("attr", "S", 9910023, "Synthetic causative agent attribute (attribute)", "Synthetic causative agent", [], "合成致病原屬性", [], ["root"], True),
    ("retired", "S", 9910024, "Synthetic retired organism (organism)", "Synthetic retired organism", [], "合成停用菌", [], ["bact"], False),
    # TW extension (long format, invented namespace)
    ("tw_module", "L", 1001, "Synthetic Taiwan extension module (core metadata concept)", "Synthetic Taiwan extension module", [],
     "合成臺灣延伸模組", [], ["root"], True),
    ("tw_refset", "L", 1002, "Synthetic Taiwan Chinese language reference set (foundation metadata concept)",
     "Synthetic Taiwan Chinese language reference set", [], "合成臺灣中文語言參考集", [], ["root"], True),
    ("epsilon", "L", 1003, "Synthetic Taiwan local organism epsilon (organism)", "Synthetic organism epsilon", [], "合成菌戊",
     ["戊型合成菌"], ["bact"], True),
    ("zeta", "L", 1004, "Synthetic Taiwan local finding zeta (finding)", "Synthetic finding zeta", [], "合成發現己", [], ["fbeta"], True),
    ("eta", "L", 1005, "Synthetic Taiwan sputum specimen eta (specimen)", "Synthetic sputum specimen eta", [], "合成檢體庚", [],
     ["sputum"], True),
    ("tw_retired", "L", 1006, "Synthetic Taiwan retired finding theta (finding)", "Synthetic finding theta", [], "合成發現辛", [],
     ["finding"], False),
]

_DEFINITIONS = {"alpha": "A wholly invented organism used only for software tests; it does not exist.",
                "lung_alpha": "Invented test disorder with two invented parents."}


class _Ids:
    def __init__(self) -> None:
        self._n = {"01": 9920000, "02": 9930000, "11": 2000, "12": 3000}

    def next(self, kind: str, long_format: bool) -> str:
        part = ("1" if long_format else "0") + kind
        self._n[part] += 1
        return make_sctid(self._n[part], part, NAMESPACE if long_format else None)


def build_rows() -> Dict[str, List[List[str]]]:
    """All rows of the release as {file key: rows}; each row also carries a trailing 'tw' / 'int' tag used for --split."""
    cid: Dict[str, str] = {}
    for key, fmt, item, *_ in _CONCEPTS:
        cid[key] = make_sctid(item, "10", NAMESPACE) if fmt == "L" else make_sctid(item, "00")
    tw_module, tw_refset = cid["tw_module"], cid["tw_refset"]
    ids = _Ids()
    out: Dict[str, List[List[str]]] = {k: [] for k in ("concept", "desc_en", "desc_zh", "textdef", "rel", "lang_en", "lang_zh")}

    def uid(*parts: str) -> str:
        return str(uuid.uuid5(_UUID_NS, "|".join(parts)))

    for key, fmt, _item, fsn, pref_en, acc_en, pref_zh, acc_zh, parents, active in _CONCEPTS:
        lf = fmt == "L"
        tag = "tw" if lf else "int"
        mod = tw_module if lf else CORE_MODULE
        t = TW_TIME if lf else INT_TIME
        out["concept"].append([cid[key], t, "1" if active else "0", mod, PRIMITIVE, tag])
        en = [(FSN, fsn, PREFERRED, "1")] + [(SYNONYM, pref_en, PREFERRED, "1")] + [(SYNONYM, a, ACCEPTABLE, "1") for a in acc_en]
        for typ, term, acc, act in en:
            did = ids.next("1", lf)
            case = INITIAL_INSENSITIVE if term.startswith("Syn-") else CASE_INSENSITIVE
            out["desc_en"].append([did, t, act, mod, cid[key], "en", typ, term, case, tag])
            out["lang_en"].append([uid("en", did), t, "1", mod, EN_US_REFSET, did, acc, tag])
        # zh-TW descriptions are always TW-extension content (module + time), also for International concepts
        zh = [(pref_zh, PREFERRED)] + [(a, ACCEPTABLE) for a in acc_zh]
        for term, acc in zh:
            did = ids.next("1", True)
            out["desc_zh"].append([did, TW_TIME, "1", tw_module, cid[key], "zh", SYNONYM, term, CASE_INSENSITIVE, "tw"])
            out["lang_zh"].append([uid("zh", did), TW_TIME, "1", tw_module, tw_refset, did, acc, "tw"])
        for p in parents:
            rid = ids.next("2", lf)
            out["rel"].append([rid, t, "1" if active else "0", mod, cid[key], cid[p], "0", IS_A, INFERRED, EXISTENTIAL, tag])
        if key in _DEFINITIONS:
            did = ids.next("1", lf)
            out["textdef"].append([did, t, "1", mod, cid[key], "en", DEFINITION, _DEFINITIONS[key], CASE_INSENSITIVE, tag])

    # --- inactive content -------------------------------------------------------------------------------------------
    d_old = ids.next("1", False)                       # retired English synonym of organism alpha (inactive description)
    out["desc_en"].append([d_old, OLD_TIME, "0", CORE_MODULE, cid["alpha"], "en", SYNONYM, "Synthetic organism alpha old name",
                           CASE_INSENSITIVE, "int"])
    out["lang_en"].append([uid("en", d_old), OLD_TIME, "0", CORE_MODULE, EN_US_REFSET, d_old, ACCEPTABLE, "int"])
    d_inact_ref = ids.next("1", True)                  # active zh synonym whose language refset row is inactive (no acceptability)
    out["desc_zh"].append([d_inact_ref, TW_TIME, "1", tw_module, cid["gamma"], "zh", SYNONYM, "丙型合成菌", CASE_INSENSITIVE, "tw"])
    out["lang_zh"].append([uid("zh", d_inact_ref), TW_TIME, "0", tw_module, tw_refset, d_inact_ref, ACCEPTABLE, "tw"])
    r_old = ids.next("2", False)                       # organism beta used to sit directly under "Synthetic organism" (inactive IS-A)
    out["rel"].append([r_old, OLD_TIME, "0", CORE_MODULE, cid["beta_org"], cid["org"], "0", IS_A, INFERRED, EXISTENTIAL, "int"])
    r_attr = ids.next("2", False)                      # an attribute relationship (not IS-A): infection -> causative agent -> alpha
    out["rel"].append([r_attr, INT_TIME, "1", CORE_MODULE, cid["inf_alpha"], cid["alpha"], "1", cid["attr"], INFERRED, EXISTENTIAL, "int"])

    # --- rows with a BAD Verhoeff check digit (must be counted and skipped) --------------------------------------------
    out["concept"].append([corrupt(make_sctid(9910099, "00")), INT_TIME, "1", CORE_MODULE, PRIMITIVE, "int"])
    out["desc_en"].append([corrupt(ids.next("1", False)), INT_TIME, "1", CORE_MODULE, cid["gamma"], "en", SYNONYM,
                           "Synthetic bad checksum synonym", CASE_INSENSITIVE, "int"])
    for k in out:
        out[k].sort(key=lambda r: (r[0]))
    return out


# ---------------------------------------------------------------------------------------------------------------- writing
def _write(path: Path, header: Sequence[str], rows: Sequence[Sequence[str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write("\t".join(header) + "\r\n")
        for r in rows:
            fh.write("\t".join(r) + "\r\n")


def write_release(root: Path, name: str, tag: str, eff: str, rows: Dict[str, List[List[str]]], select: Optional[str]) -> Path:
    rel = root / name
    if rel.exists():
        raise FileExistsError(str(rel))

    def pick(k: str) -> List[List[str]]:
        return [r[:-1] for r in rows[k] if select is None or r[-1] == select]
    term = rel / "Snapshot" / "Terminology"
    lang = rel / "Snapshot" / "Refset" / "Language"
    _write(term / f"sct2_Concept_Snapshot_{tag}_{eff}.txt", H_CONCEPT, pick("concept"))
    _write(term / f"sct2_Description_Snapshot-en_{tag}_{eff}.txt", H_DESC, pick("desc_en"))
    if pick("desc_zh"):
        _write(term / f"sct2_Description_Snapshot-zh-TW_{tag}_{eff}.txt", H_DESC, pick("desc_zh"))
    if pick("textdef"):
        _write(term / f"sct2_TextDefinition_Snapshot-en_{tag}_{eff}.txt", H_DESC, pick("textdef"))
    _write(term / f"sct2_Relationship_Snapshot_{tag}_{eff}.txt", H_REL, pick("rel"))
    _write(term / f"sct2_StatedRelationship_Snapshot_{tag}_{eff}.txt", H_REL, [])          # present in real releases; must be ignored
    _write(lang / f"der2_cRefset_LanguageSnapshot-en_{tag}_{eff}.txt", H_LANG, pick("lang_en"))
    if pick("lang_zh"):
        _write(lang / f"der2_cRefset_LanguageSnapshot-zh-TW_{tag}_{eff}.txt", H_LANG, pick("lang_zh"))
    return rel


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Write a tiny invented RF2 Snapshot release (test fixture).")
    ap.add_argument("--out", required=True, help="parent folder; the release folder is created inside it")
    ap.add_argument("--split", action="store_true", help="write an International-like and a TW-extension-like folder instead of one")
    a = ap.parse_args(argv)
    out = Path(a.out)
    rows = build_rows()
    try:
        if a.split:
            names = ["SnomedCT_SyntheticInternational_PRODUCTION_20260131T120000Z", "SnomedCT_SyntheticTWExtension_PRODUCTION_20260901T120000Z"]
            for n in names:
                if (out / n).exists():
                    raise FileExistsError(str(out / n))
            write_release(out, names[0], "INT", INT_TIME, rows, "int")
            write_release(out, names[1], "TW", TW_TIME, rows, "tw")
        else:
            write_release(out, "SnomedCT_SyntheticTW_PRODUCTION_20260901T120000Z", "TW", TW_TIME, rows, None)
    except FileExistsError as exc:
        print(f"refusing to overwrite existing release folder: {exc}", file=sys.stderr)
        return 2
    print(f"wrote synthetic RF2 release under {out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
