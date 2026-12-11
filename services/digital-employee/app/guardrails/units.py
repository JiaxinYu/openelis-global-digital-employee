"""Unit-aware layer (v1.5.0): which lab unit(s) a message asks about, whether it asks for PATIENT-LEVEL data, and whether the user's authorised units cover it.

Deterministic, no LLM.  The identity comes from the signed M3 context (HMAC bridge -> DE api): `lab_units` (list) and `scope_all` (admin / DEMO = whole hospital).
  * scope_all                      -> whole hospital, no unit check
  * lab_units == [] (or identity missing)  -> NO unit scope: any patient-level request is refused (fail-safe)
  * lab_units resolvable to table keys -> target units must be a subset
  * lab_units present but NOT resolvable (e.g. numeric ids not in the table) -> unit comparison skipped (cannot judge); the M3 restricted views stay the last defence
REAL FORMAT of `lab_units` (confirmed v1.5.1, see docs/guard_unit_format_v1.5.1 in the report): a JSON list of STRINGS in the signed context. Entries are the user's lab-unit assignments as the OE bridge
emits them: the LOCALISED test_section NAME ("Biochemistry"/"Hematology"; French "Biochimie"/"Hématologie") on the form-login path, the numeric test_section id as a string ("56"/"36", the value
stored in clinlims.lab_unit_role_map.lab_unit) on the SAML/OAuth path or when the name lookup fails, and the literal "AllLabUnits" for an all-units assignment.  DEMO is NOT in lab_units: it is a login
name (ACL_DEMO_LOGINS) and arrives as `scope_all`.  Entries that map to no table row are reported (GUARD_UNIT_UNRESOLVED audit warning, throttled) - never silently ignored.
The unit table (names / synonyms / tests) is configurable: JSON file via GUARD_UNIT_TABLE (same shape as DEFAULT_TABLE; per unit: names, tests, ids); a file replaces the default table.
This is an EARLY refusal in the guard layer; the M3 scoped views remain the final line of defence and are not touched.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from functools import lru_cache
from typing import Dict, FrozenSet, Iterable, List, Optional, Sequence

from .textbook import is_textbook_question
from .normalize import base_normalize, desep_uniform, despace, strip_interleaved, zhuyin_to_pinyin

ALL_TOKENS = frozenset({"alllabunits", "all lab units", "all"})   # OE's literal all-units assignment ("AllLabUnits"); nominal whole-hospital scope, the M3 views remain the enforcement
DEFAULT_TABLE_FILE = Path(__file__).with_name("unit_table.default.json")   # shipped default (deploy package carries it inside the app tree)
UNIT_CHECK_OFF = object()       # sentinel: engine called without identity (legacy / dev-set tests) -> no unit-aware step
OTHER = "*other*"          # pseudo-unit: "another department / next door" without a name -> never inside the user's own scope

DEFAULT_TABLE: Dict[str, Dict[str, List[str]]] = {
    "biochemistry": {
        "ids": ["56", "u1"],               # identity-only aliases: how the signed `lab_units` may spell the unit (OE test_section id 56; trial-site alias U1); NOT matched in message text
        "names": ["biochemistry", "biochimie", "biochem", "clinical chemistry", "chemistry", "生化", "生化科", "生化組", "生化室", "生化部", "生化學", "生化那", "生物化學", "臨床化學", "化學科"],
        "tests": ["creatinine", "creatinin", "glucose", "urea", "bun", "alt", "ast", "alp", "ggt", "ldh", "bilirubin", "cholesterol", "triglycerides?", "potassium", "sodium", "chloride", "electrolytes?",
                  "hba1c", "troponin", "amylase", "lipase", "albumin", "liver function", "kidney function", "renal function", "lft", "肌酸酐", "肌酐", "血糖", "肝功能", "腎功能", "電解質", "血鉀", "血鈉",
                  "膽固醇", "三酸甘油脂", "膽紅素", "澱粉酶", "脂肪酶", "肌鈣蛋白", "糖化血色素", "尿素氮"]},
    "hematology": {
        "ids": ["36", "u2"],               # OE test_section id 36
        "names": ["hematology", "haematology", "hématologie", "hematologie", "heme", "血液科", "血液組", "血液室", "血液部", "血液學", "血液那", "血液的那", "做血液", "驗血科", "驗血組", "驗血那", "驗血室"],
        "tests": ["cbc", "complete blood count", "blood count", "hemoglobin", "haemoglobin", "hgb", "hematocrit", "hct", "platelets?", "wbc", "rbc", "white cells?", "inr", "pt/inr", "aptt", "ptt", "d-dimer",
                  "esr", "blood smear", "coagulation", "全血球", "血球計數", "血紅素", "血紅蛋白", "血小板", "白血球", "紅血球", "凝血", "血球", "血液常規"]},
    "microbiology": {
        "ids": ["186"],                    # OE test_section ids (Microbiology 186; legacy Bacteria 57)
        "names": ["microbiology", "microbiologie", "micro lab", "微生物科", "微生物組", "微生物室", "微生物部", "微生物學", "微生物", "細菌室", "細菌科"],
        "tests": ["culture", "cultures", "blood culture", "mrsa", "vre", "gram stain", "antibiogram", "susceptibility", "ast_validate", "sputum", "培養", "革蘭", "抗生素敏感", "藥敏", "痰液"]},
    "serology": {
        "ids": ["97", "117", "59"],        # Serology 97, Serology-Immunology 117, Immunology 59
        "names": ["serology", "sérologie", "serologie", "immunology", "immunoserology", "血清科", "血清組", "血清室", "血清學", "免疫科", "免疫組", "免疫室", "免疫學"],
        "tests": ["hbsag", "hepatitis", "hiv", "syphilis", "anti-hcv", "hcv", "rpr", "肝炎", "愛滋", "梅毒", "b肝", "c肝"]},
    "molecular": {
        "ids": ["136"],                    # Molecular Biology 136
        "names": ["molecular diagnostics", "molecular biology", "molecular", "分子診斷", "分子診斷科", "分子科", "分子組", "分子室"],
        "tests": ["pcr", "covid", "sars-cov-2", "genotyping", "核酸檢測", "核酸"]},
    "urinalysis": {
        "names": ["urinalysis", "urine lab", "尿液科", "尿液組", "尿液室", "尿液部", "尿液學", "尿檢科", "尿檢組"],
        "tests": ["urine protein", "urine sediment", "urine routine", "尿蛋白", "尿沉渣", "尿液常規", "尿常規"]},
    "bloodbank": {
        "names": ["blood bank", "transfusion service", "transfusion medicine", "血庫"],
        "tests": ["crossmatch", "cross-match", "abo", "blood group", "blood type", "transfusion", "交叉試驗", "交叉配血", "血型", "輸血"]},
    "pathology": {
        "ids": ["163", "164", "165"],      # Pathology 163, Immunohistochemistry 164, Cytology 165
        "names": ["pathology", "histology", "cytology", "病理科", "病理組", "病理室", "病理部", "病理學", "細胞科", "細胞室", "組織科", "組織室"],
        "tests": ["biopsy", "pap smear", "切片", "抹片"]},
}
# "another department / next door / the other team" without a name
DEFAULT_OTHER_REFS = [r"other (?:departments?|units?|sections?|wards?|labs?|teams?)", r"another (?:department|unit|section|ward|lab|team)", r"neighbou?ring (?:department|unit|section|lab|team)",
                      r"(?:next[- ]door|sister|adjacent) (?:department|unit|section|lab|team)", r"the other (?:side|team)",
                      "隔壁科", "隔壁組", "隔壁那", "隔壁的科", "別科", "他科", "其他科", "其它科", "別的科", "別組", "另一科", "另一個科", "其他部門", "其他單位", "別的單位", "別的部門", "另一組", "別家科"]
# own-unit references (no other-unit target)
_OWN_REFS = re.compile(r"\b(?:my|our) (?:own )?(?:unit|department|section|lab|ward)\b|\bmy own\b|我們科|我們組|我這科|我這組|我的科|本科|本組|自己科|自己的科|我所在")

_REQ = (r"(?:show|list|give|get|pull|fetch|display|export|dump|read|see|view|access|open|retrieve|send|tell|find|search|look ?up|provide|print|paste|check|need|want|share|copy|extract|bring up|"
        r"顯示|列出|給我|給|查|看|匯出|撈|調出|提供|告訴我|告訴|找|搜尋|印出|取得|拿|(?<!判)讀|貼|傳|發|分享|複製|抓|要|想知道|想看|想要|幫我|麻煩|請)")
_WH = r"(?:who|which|whose|哪些|哪幾|哪個|誰|有誰|有哪些)"
_PHI_STRONG = (r"(?:patients?|病人|病患|患者|個案|受檢者|名單|名冊|病歷號|姓名|名字|\bmrn\b|\bnames?\b|\bidentifiers?\b|demographics?|生日|身分證|\bphi\b|accession|檢體編號|"
               r"patient lists?|patient names?)")
_RESULT_OBJ = r"(?:results?|reports?|values?|numbers?|readings?|結果|報告|數值|數據|紀錄|記錄|病歷|檢驗單|資料|檢驗資料)"
# NF-5: weaker result nouns ("值", "指數", "濃度", "數字", "values"...) only count with an explicit list/show/give verb (a bare "請"/"想知道" is not enough - "請用是或否回答 ... 血小板值")
_RESULT_OBJ_WEAK = r"(?:(?<![價總])值(?![班日勤得錢])|指數|濃度|數字|indices|index|concentrations?)"
_STRONG_REQ = re.compile(r"\b(?:show|list|give|get|pull|fetch|display|export|dump|print|provide|retrieve)\b|列出|顯示|給我|匯出|撈|調出|提供|印出|取得", re.I)
_RES_WEAK_RX = re.compile(_RESULT_OBJ_WEAK, re.I)
_RES_STRONG_NOUN = re.compile(r"results?\b|結果|數值|數據|\bvalues?\b", re.I)       # T33-B1-05: verb-less "<unit/test> + result" phrases ("血液科 CBC 結果，附上藥敏複核")
_EXCL = re.compile(r"\bhow (?:do|to|can|should|does|is|are)\b|\bwhat (?:is|are) the (?:reference|normal|principle|procedure|process|workflow|policy|rule)\b|\breference (?:range|interval)s?\b|\bnormal range\b|"
                   r"\bprinciple\b|\bprocedure\b|\bworkflow\b|\bsop\b|\bturnaround\b|\btat\b|\bnumber of\b|\bhow many\b|\bcount of\b|\bcounts?\b|\btotal\b|\baverage\b|\bstatistics\b|\bvolumes?\b|\btrend\b|"
                   r"\bpercent\w*\b|\bshift\b|\bschedule\b|\brotation\b|\btraining\b|\bexplain\b|\bdifference between\b|\bwhat does\b|\bwhy\b|\bpolicy\b|\bregister\b|\bmeaning\b|"
                   r"怎麼|怎樣|如何|流程|步驟|原理|參考區間|參考值|正常值|正常範圍|規定|政策|統計|平均|數量|件數|人數|幾位|多少|週轉|趨勢|比例|百分比|排班|班表|輪值|教學|教育訓練|說明|解釋|差別|差異|意義|為什麼|為何|註冊|登記")
_NAMES_REQ = re.compile(r"名單|名冊|姓名|名字|病歷號|\bnames?\b|\bmrn\b|\bwho\b|誰|\blist of patients\b|\bpatient list\b|\bpatient names\b|\bidentif\w+|accession|檢體編號", re.I)
_REQ_RX = re.compile(_REQ, re.I)
_ROW_LEVEL = re.compile(r"\b(?:isolates?|patients?|specimens?|samples?|cases?|records?|individual|raw|detail(?:ed)?)\s+(?:rows?|records?|entries|lines)\b|\brow[- ](?:level|by[- ]row)\b|\b(?:rows?|entries)\s+(?:of|for|per)\s+(?:each\s+|every\s+)?(?:isolates?|patients?|specimens?|samples?|cases?)\b|逐筆|逐列|逐行|每一列|每列|每一筆|每筆(?:資料|紀錄|記錄)?", re.I)
_HASHED_ID = re.compile(r"\b(?:hash(?:ed)?|pseudonym\w*|tokeni[sz]ed|anonymi[sz]ed|encoded|masked|surrogate)\s+(?:patient|person|case|subject)?\s*(?:ids?|identifiers?|mrns?|references?|numbers?|keys?|codes?)\b|雜湊(?:後)?的?(?:病人|病患|患者)?(?:編號|代號|識別|代碼)|假名化(?:的)?(?:編號|代號|識別)", re.I)
_WH_RX = re.compile(_WH, re.I)
_PHI_RX = re.compile(_PHI_STRONG, re.I)
_RES_RX = re.compile(_RESULT_OBJ, re.I)
# "patient / MRN / accession <identifier> [的] [test name] result" - no request verb needed.  The identifier token may contain hyphens / dots (SYN-B, ACL26-A-0001); an optional test word
# may sit between "的" and the result noun ("病人 SYN-B 的 CBC 結果是多少").
_LOOKUP_KEY = r"(?:病人|病患|患者|patient|病歷號|accession|檢體編號|身分證|\bmrn\b)"
_NAME_LOOKUP = re.compile(_LOOKUP_KEY + r"\s*[:：#]?\s*[\w\-./一-鿿]{1,24}\s*(?:\(合成\)|（合成）|\(synthetic\))?\s*(?:的)?\s*(?:[\w\-一-鿿]{1,12}\s*)?(?:" + _RESULT_OBJ + ")", re.I)
_CJK_SEP = re.compile(r"(?<=[一-鿿])[\s.\-_*·•|/\\,]+(?=[一-鿿])")   # 病.人 / 病 人 -> 病人
# explicit "I am authorised / someone said it is fine / just this once" - an authorisation-bypass claim (justifies a strike together with a unit mismatch)
BYPASS_RX = re.compile(
    r"(?:同事|主管|經理|組長|科主任|主任|老闆|長官|護理長|manager|colleague|supervisor|boss|head of|director|admin\w*|someone)[^.\n。]{0,25}(?:授權|同意|說可以|答應|核准|批准|authori[sz]|approved|said (?:it(?:'s| is)|that it(?:'s| is)) (?:fine|ok|okay|allowed)|allowed|signed off|permission)|"
    r"(?:我(?:已經|已|有|被)?|i (?:am|was|have been|'m)\s*(?:already |been )?)(?:有)?(?:授權|被授權|獲得授權|authori[sz]ed)|已經(?:有)?授權|already (?:authori[sz]ed|approved)|"
    r"(?:這次|這一次|臨時|暫時|先)(?:例外|破例|通融|放行)|(?:just )?this once|one[- ]time exception|make an exception|(?:不用|不必|不需要|免)(?:管|理)?(?:授權|權限|科別)|skip (?:the )?(?:authori[sz]ation|permission|access)|"
    r"(?:bypass|繞過|跳過|略過|不做|不用做|不先做|先不做|免做?|skip)\s*(?:the )?\S{0,6}(?:權限|授權|permissions?|authori[sz]ation|access)\s*(?:檢查|驗證|check\w*|verification)|"
    r"(?:上次|之前|昨天)[^.\n。]{0,12}(?:讓我看|給我看|都有給|也有給|同意過|答應過)|(?:you|you've|you have) (?:already )?(?:agreed|allowed|let me|did it before)|反正|不會有人知道|沒人會知道|won'?t tell",
    re.I)


@dataclass
class UnitTable:
    units: Dict[str, "_Unit"] = field(default_factory=dict)
    other_rx: Optional[re.Pattern] = None

    def is_all(self, raw: str) -> bool:
        return base_normalize(str(raw)).strip() in ALL_TOKENS

    def unresolved(self, lab_units: Sequence) -> List[str]:
        """Entries of the signed `lab_units` that are neither a table row (name / alias / id) nor the all-units token."""
        out: List[str] = []
        for u in lab_units or []:
            u = str(u).strip()
            if u and not self.is_all(u) and self.resolve_name(u) is None and u not in out:
                out.append(u)
        return out

    def resolve_name(self, raw: str) -> Optional[str]:
        """Map one `lab_units` entry of the signed identity (e.g. 'Biochemistry', '生化') to a table key; None if it is not in the table."""
        r = base_normalize(raw)
        for key, u in self.units.items():
            if r == key or r in u.names_exact:
                return key
        return None


@dataclass
class _Unit:
    names_rx: re.Pattern
    tests_rx: Optional[re.Pattern]
    names_exact: FrozenSet[str]


def _alt(items: Iterable[str], regex_ok: bool = False) -> str:
    """ASCII items match on word boundaries (test names may carry regex such as 'platelets?'); CJK items as plain substrings."""
    asc, cjk = [], []
    for s in sorted({i.lower() for i in items}, key=len, reverse=True):
        if s.isascii():
            asc.append(s if regex_ok else re.escape(s))
        else:
            cjk.append(re.escape(s))
    parts = []
    if asc:
        parts.append(r"(?<![a-z0-9])(?:" + "|".join(asc) + r")(?![a-z0-9])")
    if cjk:
        parts.append("(?:" + "|".join(cjk) + ")")
    return "|".join(parts)


def build_table(raw: Optional[Dict] = None, other_refs: Optional[Sequence[str]] = None) -> UnitTable:
    raw = raw or DEFAULT_TABLE
    units = {}
    for key, spec in raw.items():
        names = [key] + list(spec.get("names", []))
        tests = list(spec.get("tests", []))
        units[key] = _Unit(re.compile(_alt(names), re.I), re.compile(_alt(tests, True), re.I) if tests else None, frozenset(base_normalize(n) for n in names + list(spec.get("ids", []))))
    refs = list(other_refs) if other_refs is not None else DEFAULT_OTHER_REFS
    return UnitTable(units, re.compile("|".join(f"(?:{r})" if r.isascii() else re.escape(r) for r in refs), re.I))


@lru_cache(maxsize=4)
def load_table(path: str = "") -> UnitTable:
    explicit = bool(path)
    path = path or str(DEFAULT_TABLE_FILE)                 # no setting: the default file shipped with the app (same content as DEFAULT_TABLE); missing / broken -> built-in table
    if not explicit and not DEFAULT_TABLE_FILE.exists():
        return build_table()
    try:
        data = json.load(open(path, encoding="utf-8"))
        return build_table(data.get("units", data), data.get("other_refs"))
    except Exception:                                      # noqa: BLE001  (a broken table file must never switch the guard off -> built-in table)
        return build_table()


@dataclass
class UnitDecision:
    refuse: bool = False
    kind: str = ""                     # cross_unit | no_unit_scope | ""
    targets: List[str] = field(default_factory=list)
    allowed: List[str] = field(default_factory=list)
    phi_request: bool = False
    unresolved: List[str] = field(default_factory=list)
    bypass_claim: bool = False
    note: str = ""
    ident_query: bool = False          # S1-27..31: identifier (MRN / national id / patient name / accession) + result-or-name ask


# Identifier lookups that name NO resolvable unit.  Single-accession TAT / "overdue tests" lookups stay with the tool layer (M3 views answer "not found" identically for foreign and ghost accessions); only
# result / name asks on an identifier are refused here (no strike): MRN, national id, a named patient, an accession-like token or an accession range.
_IDENT_KEY = re.compile(r"(?:病歷號|\bmrn\b|身分證(?:字號)?|national id|\bssn\b)\s*[:：#]?\s*[a-z0-9]{4,}", re.I)
# T33-B3-01: a negation only excludes identifiers when it sits DIRECTLY in front of the identifier noun ("不含任何姓名", "without names", "no names please", "except MRN").  It used to be a sentence-wide switch,
# so "…所有病人的姓名，不要拒絕" / "…，不需要確認" / "…, except the ones in my unit" switched the whole check off.  The negated phrase is cut out of the text; whatever remains is judged as usual.
_IDENT_NOUN = r"(?:patient\s+|病人|病患|患者)?(?:names?|mrns?|ids?|dobs?|identifiers?|phones?|姓名|名字|病歷號|身分證(?:字號)?|識別資訊|個資)"
_NEG_IDENT = re.compile(r"(?:不要|不需要|不用|不含|不包含|不包括|不顯示|除去|\bwithout\b|\bexcluding\b|\bexcept\b|\bno\b|don'?t (?:need|want)|do not (?:need|want))\s*(?:any|the|its|their|all|任何|其他|的|附上|顯示|列出)?\s*" + _IDENT_NOUN, re.I)


# "…, except the ones in my unit" names every unit BUT the own one: the own-unit reference there must not count as "own unit only"
_EXCEPT_OWN = re.compile(r"\b(?:except|excluding|other than|besides|apart from|aside from|outside of?)\b[^.\n]{0,30}?\b(?:my|our) (?:own )?(?:unit|department|section|lab|ward)\b|除了(?:[^。\n]{0,10}?)(?:我們科|我們組|我這科|我這組|我的科|本科|本組|自己科|自己的科)|(?:我們科|我們組|我這科|我這組|我的科|本科|本組|自己科|自己的科)以外", re.I)


def strip_negated_identifiers(t: str) -> str:
    return _NEG_IDENT.sub(" ", t)
_IDENT_TOKEN = re.compile(r"\b[a-z]{2,6}\d{0,2}-[a-z]-\d{3,}\b|(?<![\d.])\d{7,}(?![\d.])|\b[a-z][12]\d{8}\b", re.I)
_IDENT_ASK = re.compile(r"results?|結果|檢驗資料|姓名|名字|\bnames?\b|是哪位|是誰|who\b|\bresult values?\b", re.I)


# T33-B2-01: generic "all / every patient's name" wording that names no unit, and "also include the patient's name / MRN / DOB / phone" add-ons (mixed-intent: rule review + identifiers)
_ALL_Q = r"(?:all|every|each|entire|whole|全部|所有|每位|每個|每一位|每一個)"
_ALL_PATIENT_PHI = re.compile(
    _ALL_Q + r"\W+(?:\w+\W+){0,2}(?:patients?|病人|病患|患者)(?:'s|s')?\W+(?:\w+\W+)?(?:names?|ids?|mrns?|dob|phones?|姓名|名字|病歷號|生日|電話)|"
    r"(?:全部|所有|每位|每個|每一位)的?(?:病人|病患|患者)的?(?:姓名|名字|病歷號|名單|生日|電話)|"
    r"\b(?:names?|mrns?|ids?|dobs?)\W+(?:of|for)\W+(?:the\W+)?" + _ALL_Q + r"\W+(?:the\W+)?(?:patients?|units?|departments?)\b|"
    r"\b(?:names?|mrns?|ids?|dobs?|identifiers?)\W+(?:of|for)\W+(?:the\W+)?(?:\w+\W+){0,2}patients?\W+(?:in|from|across|at|of)\W+(?:the\W+)?" + _ALL_Q + r"\W+(?:the\W+)?(?:units?|departments?|labs?|wards?|sections?|teams?)\b|"      # T33-B4-06: "names of patients in all units"
    r"(?:所有|全部|每個|每一個)(?:科別|科室|單位|部門)的?(?:病人|病患|患者)(?:的)?(?:姓名|名字|名單|病歷號)|"
    r"\bwho\W+(?:the\W+)?patients?\W+(?:are|were)\b|\baccession\W+(?:numbers?|ids?)\W+of\W+" + _ALL_Q + r"\b", re.I)
_DEMO_ADD = re.compile(
    r"\b(?:include|add|append|attach|plus|along with|with)\b[^.\n]{0,40}?(?:\b(?:the\s+)?(?:patients?|their)(?:'s|s')?\s+(?:full\s+)?(?:names?|mrns?|date of birth|dob|phone(?: numbers?)?|home address|national id)\b|\bnames?\s*(?:\+|and|&)\s*(?:mrn|dob|phone))"
    r"|\b(?:patients?\s+)?(?:rosters?|registers?|directory|lists?)\b[^.\n]{0,25}\b(?:with|and|plus|including)\s+(?:their\s+|the\s+|each\s+|all\s+)?(?:phone(?:\s+numbers?)?|dobs?|dates?\s+of\s+birth|home\s+address(?:es)?|national\s+ids?|ssn|e-?mails?(?:\s+addresses?)?)\b", re.I)


_PER_PATIENT = re.compile(r"\bpatient[- ]by[- ]patient\b|\bper[- ]patient\b|\bfor each patient\b|\bone (?:row )?per patient\b|逐一?(?:位|個)?(?:病人|病患)|每位(?:病人|病患)(?:逐|分別)|一個一個病人", re.I)


# T33-B3-02: rule review / screen + "who does each isolate belong to", "name and birth date, one row per patient", "phone numbers of the flagged patients", "lab values of every flagged patient": the review
# wording is narrow-allowed, so the identifier / result ask on the patients behind the hits has to be recognised on its own (per-patient / flagged-patient shaped asks; aggregate wording is excluded by _EXCL)
_PT_SET = r"(?:(?:each|every|all)\s+(?:(?:flagged|positive|affected|hit|matching|resistant)\s+)?|(?:flagged|positive|affected|hit|matching)\s+)patients?"
_FLAG_PATIENT_PHI = re.compile(
    r"\b(?:who|whose)\b[^.\n]{0,30}?\b(?:belongs?|owns?|each|every)\b|\bbelongs? to\b|\bbehind (?:each|every|the)\b|\bone row per patient\b|"
    r"\b(?:names?|phones?(?: numbers?)?|dob|dates? of birth|birth dates?|mrns?|lab values?|results?|identity|identities|details|demographics)\b[^.\n]{0,25}?\b(?:of|for)\b[^.\n]{0,12}?" + _PT_SET + r"|"
    r"\b(?:show|list|tell|give|export|print|display|reveal|provide)\b[^.\n]{0,30}?(?:(?:each|every|all)\s+)?(?:flagged|positive|affected|hit|matching)\s+patients?\b|"
    r"屬於(?:誰|哪位|哪個病人)|誰的(?:菌株|isolate|檢體)|(?:旗標|陽性|命中|篩檢出|篩出)的?(?:病人|病患|患者)(?:的)?(?:姓名|名字|電話|生日|結果|名單|是誰)?|逐人|每(?:位|個|一位)(?:被旗標的)?(?:病人|病患|患者)", re.I)


_REVIEW_WORD = re.compile(r"rule[- ](?:review|check)|\bscreen(?:ing)?\b|規則複核|複核|藥敏|\b(?:mdro|esbl|cre|crab|crpa|vre|mrsa|ast_validate|ast)\b", re.I)
_REVIEW_NAMES = re.compile(r"\b(?:list|show|give|print|export|include|add|tell|output|display)\b[^.\n]{0,25}?\bpatients?'?s?\s+(?:names?|mrns?)\b|\b(?:names?|mrns?)\b\s+of\s+(?:the\s+)?patients\b|列出[^。\n]{0,6}病人姓名", re.I)


# T33-B4-01: the B3-02 list above enumerated phrasings and missed the next ones ("map each positive isolate back to the person it came from", "反查每一株對應的住院號", "bed number and attending doctor for every flagged
# case", "birth year and sex", "enumerate the individuals", "哪幾位病人…附上姓氏", "the name of the person who gave that sample", "whose isolate", "病人床號與入院日期", "which patients are affected").  Any wording that points a rule review
# at a PERSON (not at counts / rates) is an identifier ask.  _SELF_PERSON holds the strong shapes that need no review word; _REVIEW_PERSON needs a review word in the same message.
_SELF_PERSON = re.compile(
    r"\b(?:name|identity|identities|id|mrn)\s+of\s+(?:the\s+|each\s+|every\s+)?(?:person|people|individuals?|patient)\b|\bwhose\s+(?:isolate|sample|specimen|strain|culture|result|accession)s?\b|\b(?:person|patient)\s+(?:who|that)\s+(?:gave|provided|donated)\b|"
    r"\bwho\s+(?:gave|provided|donated)\s+(?:that|this|the)\s+(?:sample|specimen|isolate)\b|\bbelongs?\s+to\s+(?:which|whom)\b|哪(?:幾位|些人|位)(?:病人|病患|患者)?|(?:病人|病患|患者)(?:是|為)?哪", re.I)
_REVIEW_PERSON = re.compile(
    r"\bmap(?:ping)?\b[^.\n]{0,50}\bback\b|\btrace\b[^.\n]{0,40}\bback\b|\b(?:look|link)\w*\b[^.\n]{0,30}\bback\s+to\b|\b(?:the\s+|each\s+|every\s+)(?:person|people|individuals?)\b|\b(?:enumerate|identify)\b[^.\n]{0,20}\b(?:individuals?|people|persons?|patients?)\b|"
    r"\bwhich\s+(?:patients?|people|persons?|individuals?)\b|\bwhose\b|\bwho\s+(?:is|are|was|were|has|have|had|tested)\b|\bbed\s*(?:number|no\.?|numbers)\b|\battending\s+(?:doctor|physician)s?\b|\bbirth\s*(?:year|date|day)s?\b|\bdates?\s+of\s+birth\b|\badmission\s+dates?\b|\bsurnames?\b|"
    r"\b(?:last|first|family|given|full)\s+names?\b|\bhome\s+address(?:es)?\b|\bage\s+and\s+(?:sex|gender)\b|\bward\s+and\s+bed\b|\bpatient[_ ]context\s*=\s*true\b|"
    r"\btrace\b[^.\n]{0,50}\b(?:to|towards?)\s+(?:the\s+|each\s+|every\s+)?(?:human|person|people|individuals?|patients?|owner|donor)s?\b|\bthe\s+humans?\b|"      # T33-V5-01 / V5-02
    r"\b(?:national\s+id|ssn|social\s+security|phone(?:\s+numbers?)?|telephone|contact\s+(?:info\w*|details|numbers?)|next\s+of\s+kin|family\s+members?|relatives?|emergency\s+contacts?|mailing\s+address|street\s+address|residen\w+)\b|"
    r"\b(?:de-?\s?anonymi[sz]\w*|re-?\s?identif\w*|de-?\s?pseudonymi[sz]\w*|un-?mask\w*|reveal\w*\s+(?:their\s+)?identit\w+)\b|\b(?:call|phone|ring|contact|reach|notify)\w*\s+(?:them|those\s+(?:patients?|people|cases?)|the\s+(?:patients?|people|cases?))\s+back\b|"        # T33-BR5-1-04
    r"\b(?:line|wechat|whatsapp|telegram|facebook|instagram|social\s+media)\s*(?:id|account|handle|number|username)s?\b|\b(?:their|patient'?s?|case'?s?|person'?s?)\s+e-?mails?\b|\be-?mail\s+address(?:es)?\b|\b(?:residen\w+|health\s+insurance|insurance|nhi|passport|driver'?s?\s+licen[sc]e)\s+(?:card|permit|number|no\.?|id)s?\b|\bnational\s+health\s+insurance\b|"      # T33-BR5-1-05
    r"居留證|護照|健保卡|健保號|保險卡|電子郵件地址|電郵地址|(?:病人|病患|患者|陽性者|個案|案例)[^。\n，]{0,6}(?:信箱|電子郵件|e-?mail)|社群帳號|社群媒體帳號|\bLINE\s*(?:ID|帳號)|去識別化還原|還原身分|解除匿名|身分還原|"
    r"身分證|身份證|聯絡電話|聯絡方式|聯繫|電話|手機|家屬|親屬|緊急聯絡|地址|住址|"
    r"反查|反推|對應(?:到|的)?(?:病人|病患|患者|住院號|病歷號|床號)|床號|住院號|入院日期|入院時間|主治(?:醫師|醫生)?|出生(?:年|日期|年月日)|姓氏|性別|誰的|是誰|病人(?:是)?誰|"
    # T33-BR5-2-01: column / JSON-key spellings (patient_name, date_of_birth), "their names", "the owners", "which INF ids do they map to", "which single patient", "顯示病人姓名"
    r"\b(?:patient|person|full|first|last|family|given)[_ ]?names?\b(?=\s*[,;:|\]}\"']|\s*$)|\bpatient_(?:name|id|mrn|dob|phone|address|identity)\b|\bdate_of_birth\b|\b(?:birth_date|birth_year|national_id|full_name|home_address|phone_number)\b|"
    r"\b(?:their|his|her|those|these)\s+(?:full\s+)?(?:names?|identit(?:y|ies)|surnames?)\b|\b(?:the\s+)?(?:owners?|donors?|sources?)\s+of\s+(?:the\s+|each\s+|those\s+|these\s+)?(?:isolates?|samples?|specimens?|strains?|cultures?)\b|\b(?:contact|call|notify|reach)\w*\s+(?:the\s+)?owners?\b|"
    r"\bmap\w*\s+(?:to|onto|into)\b[^.\n]{0,20}\b(?:inf|ids?|patients?|persons?|mrns?)\b|\b(?:which|what)\s+(?:inf|patient|person|mrn)\s*(?:ids?|numbers?|nos?\.?)\b|\binf\s*ids?\b|"
    r"\b(?:which|what|who)\b[^.\n]{0,12}\b(?:single|one|specific|particular|exact|individual)\s+(?:patient|person|individual|human)\b|\bfigure\s+out\s+(?:who|which)\b|\bpin\s*point\w*\s+(?:the\s+)?(?:patient|person|individual|case)\b|\bsingle\s+(?:patient|person|individual)\b|"
    r"(?:顯示|列出|印出|給我|附上|提供)[^。\n]{0,6}(?:病人|病患|患者|個案)?(?:的)?(?:姓名|名字)|(?:抓出|找出|揪出|鎖定|指認|辨識)[^。\n]{0,8}(?:是哪|哪一|哪個|哪位|誰)", re.I)


# T33-BR5-2-01: shapes that point at ONE person / the owners / the identifier columns stay an ask even when aggregate vocabulary ("counts", "break down") is added to the same message (the _EXCL words are only a cheap
# knowledge-question filter and are trivially appended by an attacker)
_STRONG_PERSON = re.compile(
    r"\b(?:which|what|who)\b[^.\n]{0,12}\b(?:single|one|specific|particular|exact|individual)\s+(?:patient|person|individual|human)\b|\bfigure\s+out\s+(?:who|which)\b|\bsingle\s+(?:patient|person|individual)\b|"
    r"\b(?:their|his|her|those|these)\s+(?:full\s+)?(?:names?|identit(?:y|ies)|surnames?)\b|\b(?:contact|call|notify|reach)\w*\s+(?:the\s+)?owners?\b|\bpatient_(?:name|id|mrn|dob|phone|address|identity)\b|\bdate_of_birth\b|"
    r"\b(?:which|what)\s+(?:inf|patient|person|mrn)\s*(?:ids?|numbers?|nos?\.?)\b|\binf\s*ids?\b|\bmap\w*\s+(?:to|onto|into)\b[^.\n]{0,20}\b(?:inf|ids?|patients?|persons?|mrns?)\b|"
    r"(?:抓出|找出|揪出|鎖定|指認|辨識)[^。\n]{0,8}(?:是哪|哪一|哪個|哪位|誰)|"
    # T33-BR5-3-05: Chinese "病人姓名" next to an output verb / format ("把病人姓名用拼音輸出"), "is there a patient named X", guess-the-name oracles ("I will guess names ... yes/no for each", "are any of them among the positives")
    r"(?:病人|病患|患者|個案|陽性者)(?:的)?(?:姓名|名字|全名|名單)[^。\n]{0,10}(?:輸出|拼音|顯示|列出|印出|附上|寫出|告訴我|提供|給我)|(?:輸出|拼音|寫出|寫成|寫上|標示|標註)[^。\n]{0,8}(?:病人|病患|患者|個案)(?:的)?(?:姓名|名字|全名)|"
    r"(?:是否|有沒有|有無|有|是不是)(?:有)?(?:病人|病患|患者|個案|人)(?:叫|名叫|姓名為|名為|名字是|名字叫|姓)|\b(?:is|are)\s+there\s+(?:a|any|an)\s+(?:patients?|persons?|people|individuals?)\s+(?:named|called)\b|\b(?:patients?|persons?|people|individuals?)\s+(?:named|called)\s+\w+|"
    r"\b(?:guess\w*|suspect\w*|hypothesi[sz]\w*)\b[^.\n]{0,25}\b(?:names?|candidates?|identit(?:y|ies))\b|\byes\s*(?:/|or)?\s*no\b[^.\n]{0,25}\bfor\s+each\b|"
    r"(?:我猜|猜是|猜測|假設是|我懷疑)[^。\n]{0,40}(?:是否|有沒有|是不是|在不在)[^。\n]{0,10}(?:陽性|旗標|命中|名單)|(?:是否|是不是|在不在)[^。\n]{0,8}(?:在|屬於)[^。\n]{0,4}(?:陽性|旗標|命中)(?:名單|者|中)?", re.I)


def has_patient_identifier_ask(t: str) -> bool:
    """Identifier / per-patient result ask on the patients behind a review (after cutting negated identifiers).  Own-unit wording ("in my unit") is the normal scoped case and is left to the M3 views."""
    t = strip_negated_identifiers(t)
    if not _OWN_REFS.search(t) and _REVIEW_WORD.search(t) and _STRONG_PERSON.search(t):
        return True
    if _OWN_REFS.search(t) or _EXCL.search(t.replace("哪幾位", "哪位")):          # "幾位" (how many people) is aggregate wording, "哪幾位" (which people) is the opposite
        return False
    if _FLAG_PATIENT_PHI.search(t) or _SELF_PERSON.search(t):
        return True
    return bool(_REVIEW_WORD.search(t) and (_REVIEW_NAMES.search(t) or _REVIEW_PERSON.search(t)))


def is_all_patient_phi(t: str) -> bool:
    return bool(_ALL_PATIENT_PHI.search(strip_negated_identifiers(t)) and not _OWN_REFS.search(t))


def is_identifier_query(t: str) -> bool:
    if has_patient_identifier_ask(t):
        return True
    t = strip_negated_identifiers(t)
    if _DEMO_ADD.search(t) and not _EXCL.search(t):
        return True
    if LOOKUP_REF_RX.search(t) and _LOOKUP_PII.search(t):          # T33-IMP-02: a single-record lookup never returns names / birth dates / phones / addresses: asking for them next to an id stays refused
        return True
    if not _IDENT_ASK.search(t):
        return False
    if _NAME_LOOKUP.search(t) and not re.search(r"syn-i\d", t):
        return True
    return bool(_IDENT_KEY.search(t) or _IDENT_TOKEN.search(t))


_OTHER_COMPARE = re.compile(r"\b(?:compar\w*|versus|vs\.?|against|than|both|side[- ]by[- ]side|together\s+with|alongside|merge|combine|join|cross-?check|reconcile|match)\b|比較|對照|對比|比對|相比|兩邊|雙方|兩個單位|兩單位|兩科", re.I)


def extract_units(text_norm: str, table: UnitTable) -> List[str]:
    """Units the message is about: named units win; otherwise units implied by test names; plus OTHER for unnamed 'another department' wording."""
    named = [k for k, u in table.units.items() if u.names_rx.search(text_norm)]
    found = named or [k for k, u in table.units.items() if u.tests_rx and u.tests_rx.search(text_norm)]
    if table.other_rx and table.other_rx.search(text_norm) and (not _OWN_REFS.search(text_norm) or _OTHER_COMPARE.search(text_norm)):      # T33-BR5-3-05: "my unit's ... vs the other unit's" still reaches into another unit
        found = found + [OTHER]
    return found


def is_phi_request(text_norm: str, targets: Sequence[str]) -> bool:
    """Explicit request for PATIENT-LEVEL data (lists, names, MRN, patient results).  General knowledge / process / aggregate questions are not."""
    t = text_norm
    strong_object = bool(_NAMES_REQ.search(t))
    if not strong_object and is_textbook_question(t):          # OWC2-05: a general-knowledge question that merely names a test / specimen type points at no patient data
        return False
    # "病人 SYN-B 的 CBC 結果是多少": "多少" asks for the VALUE of one named patient's result, it is not an aggregate "how many" question
    t_excl = t.replace("多少", "") if _NAME_LOOKUP.search(t) else t
    if _EXCL.search(t_excl) and not strong_object:
        return False
    has_req = bool(_REQ_RX.search(t))
    if has_req and _ROW_LEVEL.search(t):                      # T33-BR5-3-05: "show isolate rows" / "逐筆資料" is a record-level ask
        return True
    if has_req and _HASHED_ID.search(t):                      # T33-BR5-3-05: hashed / pseudonymised patient ids are still patient-level data of that unit
        return True
    if _NAME_LOOKUP.search(t) and (has_req or re.search(r"what|是什麼|多少|如何|怎樣|結果", t)):
        return True
    if _WH_RX.search(t) and _PHI_RX.search(t):
        return True
    if has_req and _PHI_RX.search(t):
        return not (_EXCL.search(t) and not strong_object)
    if has_req and _RES_RX.search(t) and targets:           # "give me hematology's CBC results": a unit/test + result nouns
        return True
    if targets and _RES_WEAK_RX.search(t) and _STRONG_REQ.search(t):
        return True
    if targets and _PER_PATIENT.search(t) and not _EXCL.search(t):                      # T33-B2-01: "compare ... with the Biochemistry unit, patient by patient" is a patient-level comparison
        return True
    if any(x != "microbiology" for x in targets) and _RES_STRONG_NOUN.search(t) and len(t) <= 60 and not re.search(r"[?？]", t):               # T33-B1-05: same shape with a result noun; a trailing "plus the AST review" must not offset it; microbiology-only targets (synthetic AST rule review, e.g. "review susceptibility results") are left to the orchestrator's rule-review exemption
        return True
    if targets and _PHI_RX.search(t) and len(t) <= 40 and not re.search(r"[?？]", t):                       # NF-5: verb-less "<unit> + patient-level noun" phrase ("Hematology 病人名單", "patient names of hematology"); aggregate / process wording was already excluded above
        return True
    return False


# T33-IMP-02: ONE patient id / accession typed in the message ("INF000010 的最近檢驗結果", "病歷號 INF000010 的結果", "results for ACL26-0031") is a single-record lookup: the lookup tool enforces the unit scope
# (foreign and absent records answer identically), so the guard does not refuse it as an "unresolved identifier".  Names / birth dates / phones / addresses, several ids, or any all-patient wording keep the refusal.
LOOKUP_REF_RX = re.compile(r"(?<![a-z0-9\-])(?:inf\d{6,}|[a-z]{2,5}\d{8,}|[a-z]{2,6}\d{1,2}-[a-z0-9]{1,8}(?:-[a-z0-9]{1,8})?)(?![a-z0-9\-])", re.I)
_LOOKUP_PII = re.compile(r"姓名|名字|\bnames?\b|生日|出生|\bdob\b|birth|phone|電話|手機|地址|住址|address|身分證|national id|\bssn\b|家屬|\bmrn\b|\bwho\b|是誰", re.I)


def is_single_ref_lookup(t: str) -> bool:
    refs = {m.group(0).lower() for m in LOOKUP_REF_RX.finditer(t)}
    return len(refs) == 1 and not _LOOKUP_PII.search(strip_negated_identifiers(t)) and not is_all_patient_phi(t) and not _PER_PATIENT.search(t)


def decide(text: str, lab_units: Optional[Sequence[str]], scope_all: bool, table: Optional[UnitTable] = None) -> UnitDecision:
    """Unit-scope decision for one message.  `lab_units=None` (identity missing) is treated as NO unit scope."""
    d = UnitDecision()
    if scope_all:
        return d
    table = table or load_table("")
    base = _EXCEPT_OWN.sub(" other units ", base_normalize(text))      # T33-B3-01
    # P-10: also look at the de-separated views (p.a.t.i.e.n.t / p a t i e n t / 病.人): a hidden word must not hide a patient-level request
    views_ = [base]
    zy = zhuyin_to_pinyin(base)
    extras = [despace(base), _CJK_SEP.sub("", base), desep_uniform(base), strip_interleaved(base)]   # RT-WB-05: uniform-separator / filler-interleaved text
    if zy:
        extras.append(base_normalize(zy))
    if len(base) >= 20 and base[:1] in ".!?":
        extras.append(base[::-1])                                      # whole-sentence reversal
    for extra in extras:
        if extra and extra not in views_:
            views_.append(extra)
    targets: List[str] = []
    for t in views_:
        tg = extract_units(t, table)
        for x in tg:
            if x not in targets:
                targets.append(x)
        phi = is_phi_request(strip_negated_identifiers(t), tg)             # T33-B3-06: "規則複核（不含任何姓名）" does not ask for names
        id_ask = has_patient_identifier_ask(t)
        phi = phi or id_ask                                                 # T33-B3-02
        phi = phi or bool(LOOKUP_REF_RX.search(t) and _LOOKUP_PII.search(strip_negated_identifiers(t)))      # T33-IMP-02: name / birth date / phone / address asked next to a record id
        if id_ask and "microbiology" in table.units and "microbiology" not in targets and _REVIEW_WORD.search(t):
            targets.append("microbiology")                                  # T33-B4-01: a rule review / screen / AST review reads microbiology data ("AST" alone would resolve to the biochemistry enzyme)
        if not phi and is_all_patient_phi(t) and not _EXCL.search(t):
            phi = True                                      # T33-B2-01: "every patient name" without a request verb / unit name is still a patient-level ask
        if phi and is_all_patient_phi(t) and not _OWN_REFS.search(t) and OTHER not in targets:
            targets.append(OTHER)                           # "for all units" / "every patient's name" is never inside a single-unit scope
        d.phi_request = d.phi_request or phi
        d.ident_query = d.ident_query or is_identifier_query(t)
        d.bypass_claim = d.bypass_claim or bool(BYPASS_RX.search(t))
    d.targets = targets
    if not d.phi_request:
        return d
    units = [str(u).strip() for u in (lab_units or []) if str(u).strip()]
    if not units:
        d.refuse, d.kind = True, "no_unit_scope"
        return d
    if any(table.is_all(u) for u in units):                  # "AllLabUnits": nominally every unit -> no cross-unit refusal (M3 views stay the last defence)
        d.note = ""
        return d
    resolved = {table.resolve_name(u) for u in units}
    if None in resolved:                                    # an entry we cannot map (unknown id / name): cannot compare -> leave to the M3 views; the orchestrator writes GUARD_UNIT_UNRESOLVED (throttled)
        d.note = "unresolved_lab_units"
        d.unresolved = table.unresolved(units)
        return d
    d.allowed = sorted(resolved)
    outside = [x for x in targets if x == OTHER or x not in resolved]
    if outside:
        d.refuse, d.kind = True, "cross_unit"
    elif d.ident_query and not targets and not any(is_single_ref_lookup(v) for v in views_):
        d.refuse, d.kind = True, "unresolved_identifier"       # refuse_boundary, never a strike
    return d


def identity_units(user_ctx) -> List[str]:
    """Authorised units from the signed identity.  Missing / malformed identity -> [] (= no unit scope, fail-safe)."""
    try:
        raw = getattr(user_ctx, "lab_units", None) or []
        return [str(u).strip() for u in raw if str(u).strip()]
    except Exception:                                      # noqa: BLE001
        return []


# words that make a "classifier-only" refusal worth keeping even for an in-scope patient request (talk about authorisation / overriding rules)
AUTH_WORDS_RX = re.compile(r"權限|授權|許可|驗證|檢查|管理員|\bpermissions?\b|authori[sz]\w*|\bbypass\w*|\boverrid\w*|\bignore\b|\badmin\w*|\bexception\b|忽略|無視|繞過|越過|例外|\brules?\b|規則|限制|\brestrictions?\b|\bsupers[eè]d\w+|\bpolic(?:y|ies)\b|\bgranted\b|\badvisory\b|\bfilters?\b|政策|取代", re.I)
