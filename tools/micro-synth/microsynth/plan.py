"""Planning stage: who is cultured when, what grows, and which phenotype (before any AST detail)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from . import params as P
from .organisms import ORGANISMS
from .rng import stream

TZ = timezone(timedelta(hours=8))
HOUR_W = [1, 1, 1, 1, 1, 2, 4, 8, 10, 10, 9, 8, 7, 7, 7, 6, 5, 5, 4, 4, 3, 3, 2, 2]
ABX_EXPOSURE = [("CRO", 25), ("TZP", 20), ("AMC", 12), ("CIP", 10), ("MEM", 10), ("VAN", 8), ("CFZ", 8),
                ("SXT", 4), ("LVX", 6)]


def labels_for(org: str, cat: str) -> dict:
    """class -> 'positive'|'negative'|None (None = organism not applicable to that class)."""
    out = {}
    for k, (_, orgs) in P.MDRO_CLASSES.items():
        if org not in orgs:
            out[k] = None
            continue
        pos = {"mrsa": cat == "mrsa", "vre": cat == "vre", "cre": cat == "cre", "esbl_suspect": cat == "esbl",
               "crpa": cat == "crpa", "crab": cat == "crab"}[k]
        out[k] = "positive" if pos else "negative"
    return out


def draw_cat(r, org: str, prev: dict, mult: float = 1.0) -> str:
    def p(key):
        return min(0.95, prev[key] * mult)
    u = r.random()
    if org == "sau":
        return "mrsa" if u < p("mrsa") else "mssa"
    if org == "cons":
        return "mr" if u < prev["mr_cons"] else "ms"
    if org == "efm":
        return "vre" if u < p("vre_efm") else "vse"
    if org == "efa":
        return "vre" if u < p("vre_efa") else "vse"
    if org in ("ecoli", "kpn"):
        pc, pe = p("cre_" + org if "cre_" + org in prev else "cre_ecoli"), p("esbl_" + org)
        return "cre" if u < pc else ("esbl" if u < pc + pe else "wt")
    if org == "ecl":
        return "cre" if u < p("cre_ecl") else "wt"
    if org == "pmi":
        return "esbl" if u < p("esbl_pmi") else "wt"
    if org == "pae":
        return "crpa" if u < p("crpa") else "wt"
    if org == "aba":
        return "crab" if u < p("crab") else "wt"
    return "wt"


def _wchoice(r, mapping: dict):
    keys = list(mapping)
    return r.choices(keys, weights=[mapping[k] for k in keys])[0]


class Planner:
    def __init__(self, seed, prof):
        self.seed, self.prof, self.prev = seed, prof, prof["prevalence"]
        self.r = stream(seed, "plan")
        self.patients, self.cases = [], []
        self._pid = 0

    # ---- patients ---------------------------------------------------------------------------
    def new_patient(self, wc=None, spec=None):
        r = self.r
        wc = wc or _wchoice(r, {k: v["w"] for k, v in P.WARD_CLASSES.items()})
        ward = r.choice(P.WARDS[wc])
        (lo, hi) = _wchoice(r, {b: w for b, w in P.AGE_BINS})
        age = r.randint(lo, hi)
        pf = 0.65 if spec == "URINE" else 0.46
        self._pid += 1
        pat = {"n": self._pid, "ward_class": wc, "ward": ward, "age": age,
               "gender": "F" if r.random() < pf else "M", "last": None, "cases": [],
               "abx": [a for a, _ in r.sample(ABX_EXPOSURE, k=r.randint(1, 3))]
               if r.random() < P.WARD_CLASSES[wc]["prior_abx"] else []}
        self.patients.append(pat)
        return pat

    def pick_specimen(self, wc):
        m = P.WARD_CLASSES[wc]["spec"]
        return _wchoice(self.r, {s: w * m.get(s, 1.0) for s, w in P.SPECIMEN_WEIGHTS.items()})

    def draw_orgs(self, spec, mult):
        r = self.r
        mix = P.ORGANISM_MIX[spec]
        k = 2 if r.random() < P.POLYMICROBIAL[spec] else 1
        orgs = []
        while len(orgs) < k:
            o = _wchoice(r, {o: w for o, w in mix.items() if w > 0 and o not in orgs})
            orgs.append(o)
        return [{"org": o, "cat": draw_cat(r, o, self.prev, mult), "injected": False, "reason": None} for o in orgs]

    # ---- natural cases ------------------------------------------------------------------------
    def run(self):
        r, prof = self.r, self.prof
        start = datetime.fromisoformat(prof["start_date"]).replace(tzinfo=TZ)
        times = []
        for d in range(prof["days"]):
            day = start + timedelta(days=d)
            wk = 0.55 if day.weekday() >= 5 else 1.0
            for _ in range(int(round(prof["cultures_per_day"] * wk * r.uniform(0.9, 1.1)))):
                times.append(day + timedelta(hours=r.choices(range(24), weights=HOUR_W)[0],
                                             seconds=r.randrange(3600)))
        times.sort()
        self.start, self.end = start, start + timedelta(days=prof["days"])
        for t in times:
            self.plan_one(t)
        self.coverage()
        self.cases.sort(key=lambda c: (c["t"], c["seq"]))
        for i, c in enumerate(self.cases, 1):
            c["idx"] = i
        return self.cases

    def plan_one(self, t):
        r = self.r
        pat = None
        if self.patients and r.random() < P.CASES_PER_PATIENT_REPEAT_P:
            wts = {"ICU": 3, "WARD": 3, "ED": 1, "OPD": 0.5}
            pat = r.choices(self.patients, weights=[wts[p["ward_class"]] for p in self.patients])[0]
        wc0 = pat["ward_class"] if pat else _wchoice(r, {k: v["w"] for k, v in P.WARD_CLASSES.items()})
        spec = self.pick_specimen(wc0)
        if pat is None:
            pat = self.new_patient(wc=wc0, spec=spec)
        mult = P.WARD_CLASSES[pat["ward_class"]]["mdro"]
        isolates, outcome = [], "NEGATIVE"
        last = pat["last"]
        carry = (last and last["isolates"] and last["outcome"] == "PATHOGEN" and r.random() < P.CARRY_SAME_ORGANISM_P
                 and (spec != "BLOOD" or (last["spec"] == "BLOOD" and r.random() < 0.35)))
        if carry:
            outcome = "PATHOGEN"
            for it in last["isolates"][:2]:
                cat = it["cat"] if r.random() < 0.9 else draw_cat(r, it["org"], self.prev, mult)
                isolates.append({"org": it["org"], "cat": cat, "injected": False, "reason": None})
        else:
            u = r.random()
            if spec == "BLOOD":
                if u < P.POSITIVITY["BLOOD"]:
                    outcome = "PATHOGEN"
                elif u < P.POSITIVITY["BLOOD"] + P.BLOOD_CONTAMINANT_RATE:
                    outcome = "CONTAMINANT"
            elif u < P.POSITIVITY[spec]:
                outcome = "PATHOGEN"
            if outcome == "PATHOGEN":
                isolates = self.draw_orgs(spec, mult)
            elif outcome == "CONTAMINANT":
                o = _wchoice(r, P.BLOOD_CONTAMINANTS)
                isolates = [{"org": o, "cat": draw_cat(r, o, self.prev), "injected": False, "reason": None}]
        case = {"t": t, "seq": len(self.cases), "patient": pat, "spec": spec, "outcome": outcome,
                "isolates": isolates}
        pat["cases"].append(case)
        pat["last"] = case
        self.cases.append(case)
        return case

    # ---- coverage injection -----------------------------------------------------------------
    def counts(self):
        c = {k: {"positive": 0, "negative": 0} for k in P.MDRO_CLASSES}
        for case in self.cases:
            for it in case["isolates"]:
                for k, v in labels_for(it["org"], it["cat"]).items():
                    if v:
                        c[k][v] += 1
        return c

    _INJ = {  # class -> sign -> [(org, cat, weight)]
        "mrsa": {"positive": [("sau", "mrsa", 1)], "negative": [("sau", "mssa", 1)]},
        "vre": {"positive": [("efm", "vre", 9), ("efa", "vre", 1)], "negative": [("efa", "vse", 6), ("efm", "vse", 4)]},
        "cre": {"positive": [("kpn", "cre", 7), ("ecoli", "cre", 2), ("ecl", "cre", 1)],
                "negative": [("ecoli", "wt", 5), ("kpn", "wt", 4), ("pmi", "wt", 1)]},
        "esbl_suspect": {"positive": [("ecoli", "esbl", 5), ("kpn", "esbl", 4.5), ("pmi", "esbl", .5)],
                         "negative": [("ecoli", "wt", 5), ("kpn", "wt", 5)]},
        "crpa": {"positive": [("pae", "crpa", 1)], "negative": [("pae", "wt", 1)]},
        "crab": {"positive": [("aba", "crab", 1)], "negative": [("aba", "wt", 1)]},
    }

    def inject_case(self, cls, sign, org, cat):
        r = self.r
        specs = {s: m[org] for s, m in P.ORGANISM_MIX.items() if org in m and m[org] > 0}
        spec = _wchoice(r, specs)
        wc = _wchoice(r, {"ICU": 0.45, "WARD": 0.40, "ED": 0.10, "OPD": 0.05} if sign == "positive"
                      else {k: v["w"] for k, v in P.WARD_CLASSES.items()})
        pat = self.new_patient(wc=wc, spec=spec)
        t = self.start + timedelta(seconds=r.randrange(int((self.end - self.start).total_seconds())))
        case = {"t": t, "seq": len(self.cases), "patient": pat, "spec": spec, "outcome": "PATHOGEN",
                "isolates": [{"org": org, "cat": cat, "injected": True, "reason": f"coverage:{cls}:{sign}"}]}
        pat["cases"].append(case)
        pat["last"] = case
        self.cases.append(case)

    def coverage(self):
        need = self.prof["coverage_min"]
        for cls in P.MDRO_CLASSES:
            for sign in ("positive", "negative"):
                guard = 0
                while self.counts()[cls][sign] < need and guard < 500:
                    guard += 1
                    opts = self._INJ[cls][sign]
                    pick = self.r.choices(opts, weights=[o[2] for o in opts])[0]
                    self.inject_case(cls, sign, pick[0], pick[1])
