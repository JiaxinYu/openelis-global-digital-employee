"""Detail generation: patients, specimens, readings, isolates, AST, confirm tests, history, truth."""
from __future__ import annotations

import math
from datetime import timedelta

from . import astmodel as A
from . import breakpoints as B
from . import params as P
from .organisms import GRAM_TEXT, ORGANISMS
from .plan import ABX_EXPOSURE, Planner, draw_cat, labels_for
from .rng import stream

CLASS_TAG = {"mrsa": "MRSA", "vre": "VRE", "cre": "CRE", "esbl_suspect": "ESBL", "crpa": "CRPA", "crab": "CRAB"}
INCONSISTENCY_TYPES = [
    "instrument_sir_mic_conflict", "tech_override_differs", "esbl_flag_unsupported", "fox_screen_pos_oxa_S",
    "carbapenem_high_no_cre_flag", "intrinsic_resistance_reported_S", "mrsa_text_no_mic_evidence",
]
DIRTY_TYPE = "yeast_antibacterial_ast"
SPEC_DETAIL = {
    "URINE": [("MIDSTREAM", "clean-catch midstream", 0.6), ("CATHETER", "indwelling/straight catheter", 0.35),
              ("OTHER", "bag/other", 0.05)],
    "BLOOD": [("PERIPHERAL", "peripheral venipuncture", 0.8), ("CENTRAL_LINE", "central venous catheter", 0.17),
              ("ARTERIAL", "arterial line", 0.03)],
    "SPUTUM": [("EXPECTORATED", "expectorated sputum", 0.5), ("TRACHEAL_ASPIRATE", "tracheal aspirate", 0.4),
               ("BAL", "bronchoalveolar lavage", 0.1)],
    "WOUND": [("SWAB", "wound swab", 0.6), ("TISSUE", "tissue biopsy", 0.2), ("ASPIRATE", "pus aspirate", 0.2)],
    "OTHER": [("BODY_FLUID", "sterile body fluid", 0.5), ("CATHETER_TIP", "catheter tip", 0.3),
              ("CSF", "cerebrospinal fluid", 0.2)],
}
HISTORY = {"URINE": ["dysuria, suspected UTI", "fever with urinary symptoms", "post-catheter fever"],
           "BLOOD": ["fever, suspected sepsis", "chills and hypotension", "line-related infection?"],
           "SPUTUM": ["pneumonia, ventilator-associated?", "productive cough and fever", "COPD exacerbation"],
           "WOUND": ["post-operative wound erythema", "diabetic foot ulcer", "abscess drainage"],
           "OTHER": ["peritonitis?", "fever of unknown origin", "line tip culture"]}


def iso(dt):
    return dt.replace(microsecond=0).isoformat()


def mins(x):
    return timedelta(minutes=x)


def hrs(x):
    return timedelta(hours=x)


def wpick(r, items):
    return r.choices([i[0] for i in items], weights=[i[-1] for i in items])[0]


def flip(r, sir):
    return {"S": "R", "R": "S"}.get(sir) or r.choice(["S", "R"])


class Ctx:
    def __init__(self, seed, prof, inject_dirty):
        self.seed, self.prof, self.inject_dirty = seed, prof, inject_dirty
        self.rows = {k: [] for k in ["patients", "encounters", "specimens", "culture_readings", "report_versions",
                                     "isolates", "ast_runs", "ast_readings", "confirm_tests",
                                     "critical_communications", "prior_history", "truth_labels"]}
        self.n = {k: 0 for k in ["iso", "run", "ast", "read", "rv", "comm", "conf", "hist"]}
        self.iso = {}        # isolate_id -> dict(refs)
        self.cases = {}

    def nid(self, kind, prefix, width=6):
        self.n[kind] += 1
        return f"SYN-{prefix}{self.n[kind]:0{width}d}"


# ------------------------------------------------------------------------------------------------
def ast_group(org, spec):
    return ORGANISMS[org]["group"]


def derived_map(readings):
    return {x["antibiotic_code"]: x["_derived"] for x in readings}


def phenotype_ok(org, cat, d):
    """Does the generated (true) susceptibility pattern realise the assigned phenotype?"""
    g = ORGANISMS[org]["group"]
    R = lambda *ds: any(d.get(x) == "R" for x in ds)
    if org in ("sau", "cons"):
        pos = cat in ("mrsa", "mr")
        return (R("OXA") and R("FOX")) if pos else (not R("OXA") and not R("FOX"))
    if org in ("efa", "efm"):
        return R("VAN") if cat == "vre" else not R("VAN")
    if g == "ENTEROBACTERALES":
        acq = R("MEM", "ETP") or (R("IPM") and org not in B.ELEVATED_NOT_CRE)
        anycarb = R("MEM", "ETP", "IPM")
        ceph = R("CRO", "CTX", "CAZ")
        if cat == "cre":
            return acq
        if cat == "esbl":
            return ceph and not anycarb
        return (not acq) and (org in ("ecl",) or not ceph) and (org in B.ELEVATED_NOT_CRE or not anycarb)
    if org == "pae":
        return R("IPM", "MEM") if cat == "crpa" else not R("IPM", "MEM")
    if org == "aba":
        return R("IPM", "MEM") if cat == "crab" else not R("IPM", "MEM")
    return True


def expected_flags(org, cat):
    if cat == "mrsa":
        return ["MRSA"]
    if cat == "vre":
        return ["VRE"]
    if cat == "esbl":
        return ["ESBL"]
    if cat == "cre":
        return ["CRE"]
    return []


def gen_readings(r, group, org, cat, spec, technique, disk_rate, forced_model=None):
    model = forced_model or A.MODEL[(org, cat)]
    panel = [d for d in B.PANELS[group] if not (d == "NIT" and spec != "URINE")]
    for _ in range(40):
        out = []
        for seq, drug in enumerate(panel, 1):
            name, wcode, _cls = B.ANTIBIOTICS[drug]
            row = {"antibiotic_code": drug, "whonet_abx_code": wcode, "antibiotic_name": name, "entry_sequence": seq,
                   "raw_value": None, "operator": None, "disk_mm": None, "units": "mg/L", "reported": True,
                   "breakpoint_group": group}
            if drug == "FOX":
                pos = cat in ("mrsa", "mr")
                row.update(method="SCREEN", technique=technique, raw_text="POS" if pos else "NEG", units=None,
                           _derived="R" if pos else "S")
            else:
                if org in B.ELEVATED_NOT_CRE and drug == "IPM":
                    vals, w = A.ELEV_IPM_ESBL if cat == "esbl" else A.ELEV_IPM_WT
                    value = r.choices(vals, weights=w)[0]
                    shift_cls = None
                else:
                    pR, pI = model[drug]
                    shift_cls = A.draw_class(r, pR, pI)
                    value = A.draw_mic(r, group, drug, shift_cls)
                    if drug == "VAN" and org in ("efa", "efm") and cat == "vre":
                        pass
                if A.has_disk(group, drug) and r.random() < disk_rate:
                    cls = B.derive_sir(group, drug, "=", value)
                    zone = A.zone_for_class(r, group, drug, cls)
                    row.update(method="DISK", technique="DISK_DIFFUSION", raw_text=None, disk_mm=zone, units="mm",
                               _derived=B.derive_from_zone(group, drug, zone))
                else:
                    text = B.mic_text(drug, value)
                    op, val = B.parse_mic(text)
                    d = B.derive_sir(group, drug, op, val)
                    assert d is not None, (group, drug, text)
                    row.update(method="MIC", technique="BROTH_MICRODILUTION" if drug == "CST" else technique,
                               raw_text=text, raw_value=val, operator=op, _derived=d)
            out.append(row)
        if phenotype_ok(org, cat, derived_map(out)):
            return out
    raise RuntimeError(f"cannot realise phenotype {org}/{cat}")


# ------------------------------------------------------------------------------------------------
def build(seed, profile="small", overrides=None, inject_dirty=False):
    prof = P.resolve(profile, overrides)
    planner = Planner(seed, prof)
    cases = planner.run()
    ctx = Ctx(seed, prof, inject_dirty)
    ctx.planner = planner
    ctx.start = planner.start
    _patients(ctx, planner)
    for c in cases:
        _case(ctx, c)
    _inconsistencies(ctx)
    _history(ctx, planner)
    _finalize_truth(ctx)
    return ctx


def _patients(ctx, planner):
    for pat in planner.patients:
        if not pat["cases"]:
            continue
        r = stream(ctx.seed, f"enc:{pat['n']}")
        first = min(c["t"] for c in pat["cases"])
        last = max(c["t"] for c in pat["cases"])
        wc = pat["ward_class"]
        if wc == "ICU":
            db = min(40.0, r.expovariate(1 / 8.0))
        elif wc == "WARD":
            db = min(30.0, r.expovariate(1 / 5.0))
        else:
            db = 0.0
        admit = first - timedelta(days=db, hours=r.uniform(0, 8))
        if wc in ("ICU", "WARD"):
            disch = last + timedelta(days=r.uniform(1, 15))
        elif wc == "ED":
            disch = last + hrs(r.uniform(2, 30))
        else:
            disch = last + hrs(r.uniform(0.5, 3))
        pat["admit"], pat["pid"] = admit, f"SYN-P{pat['n']:05d}"
        pat["eid"] = f"SYN-E{pat['n']:05d}"
        by = ctx.start.year - pat["age"]
        birth = f"{by}-{r.randint(1, 12):02d}-{r.randint(1, 28):02d}"
        ctx.rows["patients"].append({"patient_id": pat["pid"], "mrn": f"SYN-M{pat['n']:06d}", "gender": pat["gender"],
                                     "birth_date": birth, "age_years": pat["age"], "synthetic": True})
        ctx.rows["encounters"].append({
            "encounter_id": pat["eid"], "patient_id": pat["pid"], "ward_class": wc, "ward_code": pat["ward"][0],
            "ward_name": pat["ward"][1], "is_icu": wc == "ICU", "patient_origin": P.PATIENT_ORIGIN[wc],
            "admission_date": iso(admit), "discharge_date": iso(disch),
            "antibiotic_exposure_30d": pat["abx"]})


def _case(ctx, c):
    seed, r = ctx.seed, stream(ctx.seed, f"case:{c['idx']}")
    pat, spec, outcome = c["patient"], c["spec"], c["outcome"]
    cid = f"SYN-C{c['idx']:05d}"
    collected = c["t"]
    received = collected + mins(min(720, max(8, P.T_COLLECT_TO_RECEIVE[0] * math.exp(P.T_COLLECT_TO_RECEIVE[1] * r.gauss(0, 1)))))
    inoc = received + mins(min(240, max(5, P.T_RECEIVE_TO_INOCULATE[0] * math.exp(P.T_RECEIVE_TO_INOCULATE[1] * r.gauss(0, 1)))))
    contam = outcome == "CONTAMINANT"
    blood = spec == "BLOOD"
    sub = wpick(r, SPEC_DETAIL[spec])
    sub_desc = [d for k, d, _ in SPEC_DETAIL[spec] if k == sub][0]
    if spec == "URINE" and pat["ward_class"] == "ICU" and r.random() < 0.5:
        sub, sub_desc = "CATHETER", "indwelling/straight catheter"
    nsets = r.choices([2, 1, 3, 4], weights=[80, 12, 5, 3])[0] if blood else None
    sets_pos = None
    if blood and outcome != "NEGATIVE":
        sets_pos = 1 if contam else (nsets if r.random() < 0.85 else max(1, nsets - 1))
    sp = {"case_id": cid, "accession_number": f"SYN-ACC-{c['idx']:06d}", "patient_id": pat["pid"],
          "encounter_id": pat["eid"], "workflow_type": "BACTERIOLOGY", "specimen_type": spec,
          "specimen_subtype": sub, "collection_source": sub_desc, "number_of_sets": nsets,
          "sets_positive": sets_pos, "culture_purpose": "DIAGNOSTIC",
          "priority": "STAT" if (blood and pat["ward_class"] in ("ICU", "ED")) else "ROUTINE",
          "patient_origin": P.PATIENT_ORIGIN[pat["ward_class"]], "ward_code": pat["ward"][0],
          "admission_date": iso(pat["admit"]),
          "hospital_day_at_collection": int((collected - pat["admit"]).total_seconds() // 86400) + 1,
          "antibiotic_exposure": pat["abx"], "clinical_history": r.choice(HISTORY[spec]),
          "collected_at": iso(collected), "received_at": iso(received), "inoculated_at": iso(inoc)}
    reads, versions, comms = [], [], []

    def add_reading(stage, t, text, day=None, **kw):
        ctx.n["read"] += 1
        reads.append({"reading_id": f"SYN-CR{ctx.n['read']:06d}", "case_id": cid, "inoculation_id": f"SYN-INO-{cid[5:]}",
                      "stage": stage, "recorded_at": iso(t), "incubation_day": day if day is not None else
                      int((t - inoc).total_seconds() // 86400) + 1,
                      "hours_since_inoculation": round((t - inoc).total_seconds() / 3600, 2), "reading": text, **kw})

    def add_version(label, rtype, t, content, corrects=None):
        ctx.n["rv"] += 1
        vid = f"SYN-RV{ctx.n['rv']:06d}"
        versions.append({"report_version_id": vid, "case_id": cid, "version_number": len(versions) + 1,
                         "stage_label": label, "release_type": rtype, "released_at": iso(t),
                         "released_by": f"SYN-TECH-{r.randint(1, 6):02d}", "content": content,
                         "corrects_version_id": corrects,
                         "tat_collect_to_release_min": int((t - collected).total_seconds() // 60)})
        return vid

    iso_recs = []
    ts = {}
    if outcome == "NEGATIVE":
        sp["growth_result"] = "NO_GROWTH"
        if blood:
            for d in (1, 2, 3, 4):
                add_reading("INCUBATING", inoc + hrs(24 * d + r.uniform(0, 2)), f"No growth at {24 * d}h", day=d + 0,
                            quantity=None)
            prelim = inoc + hrs(r.uniform(23, 27))
            final = inoc + hrs(120 + r.uniform(0, 3))
        else:
            prelim = inoc + hrs(r.uniform(18, 24))
            final = inoc + hrs(r.uniform(48, 72))
            add_reading("INCUBATING", prelim, "No growth at 24h", quantity=None)
        add_version("NO_GROWTH_PRELIM", "PRELIMINARY", prelim, "No growth to date; culture continues.")
        add_reading("PRELIM_RELEASED", prelim + mins(1), "No growth to date", quantity=None)
        add_version("FINAL", "FINAL", final, "No growth after final incubation." if blood else "No growth.")
        add_reading("FINAL_RELEASED", final, "No growth (final)", quantity=None)
        ts.update(prelim=prelim, final=final)
        sp.update(stage="FINAL_RELEASED", final_release_state="FINAL_RELEASED", n_isolates=0)
    else:
        sp["growth_result"] = "CONTAMINANT_SUSPECTED" if contam else "SIGNIFICANT_GROWTH"
        if blood:
            signal = inoc + hrs(r.uniform(20, 34) if contam else r.uniform(12, 24))
            gram = signal + mins(r.uniform(20, 60))
            ts["signal"] = signal
            sp["time_to_positivity_h"] = round((signal - inoc).total_seconds() / 3600, 2)
        else:
            gram = inoc + hrs(r.uniform(18, 24))
        id_at = inoc + hrs(r.uniform(24, 34))
        id_at = max(id_at, gram + (hrs(3) if blood else mins(30)))
        grams = []
        recs = []
        for k, it in enumerate(c["isolates"]):
            org = ORGANISMS[it["org"]]
            iid = ctx.nid("iso", "I")
            if org["gram"] not in grams:
                grams.append(org["gram"])
            if spec == "URINE":
                qty = r.choices([">=10^5 CFU/mL", "10^4-10^5 CFU/mL"], weights=[80, 20])[0]
            elif blood:
                qty = f"{sets_pos}/{nsets} sets positive"
            else:
                qty = r.choices(["HEAVY", "MODERATE", "LIGHT"], weights=[50, 30, 20])[0]
            sig = "CONTAMINANT" if contam else ("UNKNOWN" if (org["yeast"] and spec == "SPUTUM") else "CLINICALLY_SIGNIFICANT")
            cat = it["cat"]
            labs = labels_for(it["org"], cat)
            tags = [CLASS_TAG[k2] for k2, v in labs.items() if v == "positive"]
            has_ast = bool(org["group"]) and not org["yeast"] and (not contam or r.random() < P.AST_ON_CONS_P)
            rec = {"isolate_id": iid, "case_id": cid, "patient_id": pat["pid"], "isolate_label": chr(65 + k),
                   "organism_name": org["name"], "organism_key": it["org"], "whonet_org_code": org["whonet"],
                   "organism_group": org["group"], "gram_stain": org["gram"], "gram_stain_text": GRAM_TEXT[org["gram"]],
                   "colony_morphology": {"GNB": "lactose/non-lactose fermenter rods", "GNCB": "non-fermenter coccobacilli",
                                         "GPC_CLUSTERS": "cream/white colonies", "GPC_PAIRS_CHAINS": "small grey colonies",
                                         "GPB": "dry small colonies", "YEAST": "creamy yeast colonies"}[org["gram"]],
                   "growth_quantity": qty, "significance": sig,
                   "identification_method": "MALDI_TOF" if r.random() < 0.85 else "VITEK_2",
                   "identification_confidence": round(r.uniform(0.93, 0.999), 3), "identification_status": "CONFIRMED",
                   "identified_at": iso(id_at), "phenotype_tags": tags, "phenotype_text": None,
                   "reported_organism_text": org["name"] + (f" ({'/'.join(tags)})" if tags else ""),
                   "ast_performed": has_ast}
            ctx.rows["isolates"].append(rec)
            truth = {"isolate_id": iid, "case_id": cid, "patient_id": pat["pid"], "organism": org["name"],
                     "organism_key": it["org"], "whonet_org_code": org["whonet"], "phenotype_category": cat,
                     "labels": {k2: (v or "negative") for k2, v in labs.items()},
                     "applicable": [k2 for k2, v in labs.items() if v], "injected": it["injected"],
                     "injected_reason": it["reason"], "inconsistencies": [], "dirty": False,
                     "is_contaminant": contam, "has_ast": has_ast, "is_yeast": org["yeast"],
                     "intrinsic_confounds": [], "confirmed_mechanism": None,
                     "expected_expert_flags": expected_flags(it["org"], cat), "reported_expert_flags": [],
                     "prior_mdro_90d": []}
            ctx.rows["truth_labels"].append(truth)
            ref = {"rec": rec, "truth": truth, "org": it["org"], "cat": cat, "readings": [], "run": None,
                   "spec": spec, "case_id": cid}
            ctx.iso[iid] = ref
            if has_ast:
                _ast(ctx, r, ref, id_at)
            _confirm(ctx, r, ref, id_at)
            recs.append(ref)
        ast_ts = [x["run"]["_completed"] for x in recs if x["run"]]
        v2 = (max(ast_ts) + mins(r.uniform(10, 50))) if ast_ts else id_at + mins(r.uniform(10, 40))
        conf_ts = [cf["_resulted"] for x in recs for cf in x.get("confirms", [])]
        final = max(v2 + hrs(r.uniform(1, 6)), inoc + hrs(r.uniform(48, 72)),
                    (max(conf_ts) + mins(30)) if conf_ts else inoc)
        gtxt = "; ".join(GRAM_TEXT[g] for g in grams)
        if blood:
            add_reading("POSITIVE_SIGNAL", signal, "Blood culture bottle flagged positive", quantity=qty_s(sets_pos, nsets))
        add_reading("GROWTH_DETECTED", gram, f"Growth; Gram stain: {gtxt}", quantity=None, gram_morphologies=grams)
        add_version("GRAM_PRELIM", "PRELIMINARY", gram, f"Gram stain: {gtxt}. Identification pending.")
        add_reading("IDENTIFICATION", id_at, "Identified: " + "; ".join(x["rec"]["organism_name"] for x in recs),
                    quantity=None, gram_morphologies=grams)
        add_version("ID_AST_PRELIM", "PRELIMINARY", v2,
                    "Organism(s): " + "; ".join(x["rec"]["reported_organism_text"] for x in recs) +
                    ("; AST preliminary available." if ast_ts else "; no AST performed."))
        add_reading("PRELIM_RELEASED", v2 + mins(1), "ID/AST preliminary released", quantity=None)
        fv = add_version("FINAL", "FINAL", final, "Final report: " + "; ".join(x["rec"]["reported_organism_text"] for x in recs))
        add_reading("FINAL_RELEASED", final, "Final report released", quantity=None)
        ts.update(gram=gram, id=id_at, ast=v2 if ast_ts else None, prelim=gram, final=final)
        sp.update(stage="FINAL_RELEASED", final_release_state="FINAL_RELEASED", n_isolates=len(recs))
        if r.random() < P.AMENDMENT_RATE:
            amend = final + hrs(r.uniform(2, 48))
            add_version("AMENDED", "AMENDED", amend, "Corrected report: " + r.choice(
                ["identification wording corrected", "AST interpretation re-verified", "specimen source corrected"]),
                        corrects=fv)
            add_reading("AMENDED", amend, "Amended report released", quantity=None)
            sp.update(stage="AMENDED", amended=True)
            ts["amended"] = amend
        if blood:
            ctx.n["comm"] += 1
            ct = gram + mins(r.uniform(10, 45))
            ack = r.random() < 0.93
            comms.append({"communication_id": f"SYN-CC{ctx.n['comm']:06d}", "case_id": cid, "critical_type": "POSITIVE_BLOOD_GRAM",
                          "message": f"Positive blood culture, Gram stain: {gtxt}", "recipient": f"SYN-RECIP-{pat['ward'][0]}",
                          "communicated_by": f"SYN-TECH-{r.randint(1, 6):02d}", "communication_method": "PHONE",
                          "communicated_at": iso(ct), "read_back_done": ack,
                          "acknowledgement_status": "ACKNOWLEDGED" if ack else r.choice(["OPEN", "CLOSED"]),
                          "acknowledged_at": iso(ct + mins(r.uniform(1, 6))) if ack else None,
                          "tat_gram_to_call_min": int((ct - gram).total_seconds() // 60)})
    sp["amended"] = sp.get("amended", False)
    for k, v in ts.items():
        sp[f"{k}_at"] = iso(v) if v else None
    if blood and "signal_at" in sp:
        pass
    def tat(a, b):
        return int((b - a).total_seconds() // 60) if a and b else None
    sp.update(tat_collect_to_receive_min=tat(collected, received), tat_receive_to_inoculate_min=tat(received, inoc),
              tat_collect_to_first_report_min=tat(collected, ts["prelim"]),
              tat_collect_to_id_min=tat(collected, ts.get("id")), tat_collect_to_ast_prelim_min=tat(collected, ts.get("ast")),
              tat_collect_to_final_min=tat(collected, ts["final"]),
              tat_collect_to_amended_min=tat(collected, ts.get("amended")))
    ctx.rows["specimens"].append(sp)
    ctx.rows["culture_readings"].extend(reads)
    ctx.rows["report_versions"].extend(versions)
    ctx.rows["critical_communications"].extend(comms)
    ctx.cases[cid] = sp


def qty_s(a, b):
    return f"{a}/{b} sets positive"


def _ast(ctx, r, ref, id_at, org_override=None, group_override=None):
    org, cat, spec = ref["org"], ref["cat"], ref["spec"]
    group = group_override or ORGANISMS[org]["group"]
    tech = "VITEK_2" if r.random() < 0.7 else "PHOENIX"
    model = None
    rows = gen_readings(r, group, org, cat, spec, tech, P.DISK_RATE, forced_model=model)
    rid = ctx.nid("run", "R")
    started = id_at + mins(r.uniform(15, 45))
    completed = started + hrs(r.uniform(6, 12))
    flags = list(ref["truth"]["expected_expert_flags"])
    run = {"ast_run_id": rid, "isolate_id": ref["rec"]["isolate_id"], "case_id": ref["case_id"], "panel_id": f"SYN-PANEL-{group}",
           "status": "REVIEWED", "attempt_type": "ORIGINAL", "method": "MIC", "technique": tech,
           "analyzer_instrument_id": "SYN-VITEK2-01" if tech == "VITEK_2" else "SYN-PHOENIX-01",
           "analyzer_card_id": f"SYN-CARD-{rid[5:]}", "analyzer_organism_name": ref["rec"]["organism_name"],
           "analyzer_organism_confidence": round(r.uniform(0.92, 0.999), 3), "analyzer_expert_flags": flags,
           "breakpoint_version": B.VERSION, "started_at": iso(started), "analyzer_completed_at": iso(completed),
           "reviewed_at": iso(completed + mins(r.uniform(5, 30))), "_completed": completed + mins(30)}
    ctx.rows["ast_runs"].append(run)
    for row in rows:
        ctx.n["ast"] += 1
        d = row.pop("_derived")
        row.update(reading_id=f"SYN-A{ctx.n['ast']:07d}", ast_run_id=rid, isolate_id=run["isolate_id"],
                   case_id=ref["case_id"], instrument_interpretation=d, interpretation=d,
                   override_interpretation=None, override_reason=None, breakpoint_version=B.VERSION,
                   created_at=run["analyzer_completed_at"])
        if row["antibiotic_code"] == "CST":
            row["interpretation_note"] = "colistin: I/R only (no S category; simplified)"
        ctx.rows["ast_readings"].append(row)
        ref["readings"].append(row)
    ref["run"] = run
    ref["truth"]["reported_expert_flags"] = list(flags)
    d = derived_map([{"antibiotic_code": x["antibiotic_code"], "_derived": x["interpretation"]} for x in rows])
    if org in B.ELEVATED_NOT_CRE and d.get("IPM") == "R":
        ref["truth"]["intrinsic_confounds"].append("IPM_elevated_intrinsic")
    if org in B.INTRINSIC_R:
        ref["truth"]["intrinsic_confounds"] += [f"{x}_intrinsic_R" for x in B.INTRINSIC_R[org] if x in d]


def _confirm(ctx, r, ref, id_at):
    org, cat = ref["org"], ref["cat"]
    tests = []
    if cat == "esbl":
        res = "POSITIVE" if r.random() < 0.88 else "NEGATIVE"
        tests.append(("ESBL_CONFIRM_DDST", res, "ESBL" if res == "POSITIVE" else "AmpC/other (no ESBL confirmed)"))
    elif cat == "cre":
        if r.random() < 0.70:
            g = r.choices(["KPC", "NDM", "OXA-48-like", "IMP/VIM"], weights=[35, 30, 25, 10])[0]
            tests.append(("CARBAPENEMASE_TEST", "POSITIVE", g))
        else:
            tests.append(("CARBAPENEMASE_TEST", "NEGATIVE", "non-carbapenemase mechanism (e.g. porin loss + AmpC/ESBL)"))
    elif cat == "mrsa":
        tests.append(("PBP2A_LATEX", "POSITIVE", "mecA/PBP2a"))
    elif cat == "vre":
        tests.append(("VAN_SCREEN_AGAR", "POSITIVE", r.choices(["vanA", "vanB"], weights=[80, 20])[0]))
    elif cat == "mssa" and org == "sau" and r.random() < 0.1:
        tests.append(("PBP2A_LATEX", "NEGATIVE", "PBP2a not detected"))
    ref["confirms"] = []
    for tname, res, detail in tests:
        if r.random() > P.CONFIRM_PERFORMED_P:
            continue
        ctx.n["conf"] += 1
        started = id_at + hrs(r.uniform(1, 8))
        resulted = started + hrs(r.uniform(2, 14))
        row = {"confirm_id": f"SYN-CF{ctx.n['conf']:06d}", "isolate_id": ref["rec"]["isolate_id"],
               "case_id": ref["case_id"], "test_type": tname, "result": res, "detail": detail,
               "performed_at": iso(started), "resulted_at": iso(resulted), "_resulted": resulted}
        ctx.rows["confirm_tests"].append(row)
        ref["confirms"].append(row)
        if res == "POSITIVE" and tname != "ESBL_CONFIRM_DDST":
            ref["truth"]["confirmed_mechanism"] = detail
        elif res == "POSITIVE":
            ref["truth"]["confirmed_mechanism"] = "ESBL"


# ------------------------------------------------------------------------------------------------
def _add_inc(ref, typ, ab, detail):
    ref["truth"]["inconsistencies"].append({"type": typ, "antibiotic": ab, "detail": detail})


def _inconsistencies(ctx):
    r = stream(ctx.seed, "inconsist")
    n = ctx.prof["inconsistency_per_type"]
    used = set()
    refs = [ctx.iso[k] for k in sorted(ctx.iso)]

    def pool(pred):
        return [x for x in refs if x["rec"]["isolate_id"] not in used and pred(x)]

    def take(pred, typ):
        c = pool(pred)
        r.shuffle(c)
        out = c[:n]
        for x in out:
            used.add(x["rec"]["isolate_id"])
        return out

    ast_ok = lambda x: x["run"] is not None and not x["truth"]["is_yeast"]
    for x in take(lambda x: ast_ok(x) and x["org"] == "sau" and x["cat"] == "mrsa", "fox"):
        rd = next(y for y in x["readings"] if y["antibiotic_code"] == "OXA")
        v = A.draw_mic(r, "STAPHYLOCOCCUS", "OXA", "S")
        text = B.mic_text("OXA", v)
        op, val = B.parse_mic(text)
        rd.update(raw_text=text, raw_value=val, operator=op, disk_mm=None, method="MIC", units="mg/L",
                  instrument_interpretation="S", interpretation="S")
        fox = next(y for y in x["readings"] if y["antibiotic_code"] == "FOX")
        _add_inc(x, "fox_screen_pos_oxa_S", "OXA", f"cefoxitin screen {fox['raw_text']} (R) but oxacillin MIC {text} reported S; "
                 "true phenotype MRSA")
    for x in take(lambda x: ast_ok(x) and x["cat"] == "cre", "cre"):
        x["run"]["analyzer_expert_flags"] = []
        x["rec"]["phenotype_tags"] = [t for t in x["rec"]["phenotype_tags"] if t != "CRE"]
        x["rec"]["reported_organism_text"] = x["rec"]["organism_name"] + (
            f" ({'/'.join(x['rec']['phenotype_tags'])})" if x["rec"]["phenotype_tags"] else "")
        x["truth"]["reported_expert_flags"] = []
        _add_inc(x, "carbapenem_high_no_cre_flag", "MEM", "carbapenem MIC resistant but no CRE flag/tag reported")
    for x in take(lambda x: ast_ok(x) and x["org"] == "sau" and x["cat"] == "mssa", "mrsatext"):
        x["rec"]["phenotype_tags"] = x["rec"]["phenotype_tags"] + ["MRSA"]
        x["rec"]["phenotype_text"] = "MRSA"
        x["rec"]["reported_organism_text"] = x["rec"]["organism_name"] + " (MRSA)"
        _add_inc(x, "mrsa_text_no_mic_evidence", "OXA", "text says MRSA; oxacillin/cefoxitin are susceptible")
    for x in take(lambda x: ast_ok(x) and x["org"] in ("ecoli", "kpn") and x["cat"] == "wt", "esbl"):
        x["run"]["analyzer_expert_flags"] = ["ESBL"]
        x["rec"]["phenotype_tags"] = x["rec"]["phenotype_tags"] + ["ESBL"]
        x["rec"]["reported_organism_text"] = x["rec"]["organism_name"] + " (ESBL)"
        x["truth"]["reported_expert_flags"] = ["ESBL"]
        _add_inc(x, "esbl_flag_unsupported", "CRO", "instrument ESBL flag but ceftriaxone/cefotaxime/ceftazidime not resistant")
    for x in take(lambda x: ast_ok(x) and x["org"] in B.INTRINSIC_R, "intr"):
        ab = r.choice([d for d in B.INTRINSIC_R[x["org"]] if any(y["antibiotic_code"] == d for y in x["readings"])])
        rd = next(y for y in x["readings"] if y["antibiotic_code"] == ab)
        g = ORGANISMS[x["org"]]["group"]
        v = A.draw_mic(r, g, ab, "S")
        text = B.mic_text(ab, v)
        op, val = B.parse_mic(text)
        rd.update(raw_text=text, raw_value=val, operator=op, disk_mm=None, method="MIC", units="mg/L",
                  instrument_interpretation="S", interpretation="S")
        _add_inc(x, "intrinsic_resistance_reported_S", ab, f"{x['rec']['organism_name']} is intrinsically resistant to {ab}; reported S ({text})")
    for x in take(ast_ok, "instr"):
        cand = [y for y in x["readings"] if y["interpretation"] in ("S", "R") and y["method"] != "SCREEN"
                and y["antibiotic_code"] != "CST"]
        if not cand:
            used.discard(x["rec"]["isolate_id"])
            continue
        rd = r.choice(cand)
        d = rd["interpretation"]
        f = flip(r, d)
        rd.update(instrument_interpretation=f, interpretation=f)
        _add_inc(x, "instrument_sir_mic_conflict", rd["antibiotic_code"], f"MIC/zone derives {d}; instrument reported {f}")
    for x in take(ast_ok, "tech"):
        cand = [y for y in x["readings"] if y["method"] != "SCREEN" and y["antibiotic_code"] != "CST"
                and y["interpretation"] == y["instrument_interpretation"]]
        if not cand:
            used.discard(x["rec"]["isolate_id"])
            continue
        rd = r.choice(cand)
        d = rd["interpretation"]
        f = flip(r, d)
        rd.update(override_interpretation=f, interpretation=f,
                  override_reason=r.choice(["manual review", "repeat test", "clinical correlation"]))
        _add_inc(x, "tech_override_differs", rd["antibiotic_code"], f"instrument {d}; technologist reported {f}")
    if ctx.inject_dirty:
        yeast = [x for x in refs if x["truth"]["is_yeast"]]
        r.shuffle(yeast)
        for x in yeast[:n]:
            ref = {"org": "ecoli", "cat": "wt", "spec": x["spec"], "truth": x["truth"], "rec": x["rec"],
                   "case_id": x["case_id"], "readings": [], "run": None}
            id_at = _parse_iso(x["rec"]["identified_at"])
            _ast(ctx, r, ref, id_at, group_override="ENTEROBACTERALES")
            x["readings"], x["run"] = ref["readings"], ref["run"]
            x["rec"]["ast_performed"] = True
            x["truth"]["has_ast"] = True
            x["truth"]["dirty"] = True
            x["truth"]["intrinsic_confounds"] = []
            x["truth"]["expected_expert_flags"] = []
            x["truth"]["reported_expert_flags"] = []
            _add_inc(x, DIRTY_TYPE, "*", "yeast isolate carries an antibacterial AST panel (dirty data)")
    for run in ctx.rows["ast_runs"]:
        run.pop("_completed", None)
    for cf in ctx.rows["confirm_tests"]:
        cf.pop("_resulted", None)


def _parse_iso(s):
    from datetime import datetime
    return datetime.fromisoformat(s)


def _history(ctx, planner):
    r = stream(ctx.seed, "history")
    first_by_pat = {}
    for cid in sorted(ctx.cases):
        sp = ctx.cases[cid]
        first_by_pat.setdefault(sp["patient_id"], sp)
    iso_by_case = {}
    for k in sorted(ctx.iso):
        iso_by_case.setdefault(ctx.iso[k]["case_id"], []).append(ctx.iso[k])
    prev = ctx.prof["prevalence"]
    for pat in planner.patients:
        if not pat["cases"] or "pid" not in pat:
            continue
        idx = first_by_pat.get(pat["pid"])
        if idx is None or r.random() >= P.PRIOR_HISTORY_P:
            continue
        index_t = _parse_iso(idx["collected_at"])
        isos = iso_by_case.get(idx["case_id"], [])
        for _ in range(r.choice([1, 1, 2, 3])):
            outside = r.random() < P.PRIOR_HISTORY_OUTSIDE_WINDOW_P
            days = r.randint(91, 150) if outside else r.randint(3, 90)
            when = index_t - timedelta(days=days, hours=r.uniform(0, 20))
            if isos and r.random() < P.PRIOR_SAME_AS_INDEX_P:
                src = r.choice(isos)
                org, cat = src["org"], src["cat"]
                spec = r.choice(["URINE", "BLOOD", "SPUTUM", "WOUND"])
            else:
                spec = r.choices(list(P.SPECIMEN_WEIGHTS), weights=list(P.SPECIMEN_WEIGHTS.values()))[0]
                mix = P.ORGANISM_MIX[spec]
                org = r.choices(list(mix), weights=list(mix.values()))[0]
                cat = draw_cat(r, org, prev)
            labs = labels_for(org, cat)
            ctx.n["hist"] += 1
            o = ORGANISMS[org]
            ctx.rows["prior_history"].append({
                "history_id": f"SYN-H{ctx.n['hist']:06d}", "patient_id": pat["pid"], "index_case_id": idx["case_id"],
                "culture_date": iso(when), "days_before_index": days, "within_90d_of_index": days <= 90,
                "specimen_type": spec, "organism_name": o["name"], "whonet_org_code": o["whonet"],
                "mdro_flags": [CLASS_TAG[k] for k, v in labs.items() if v == "positive"]})


def _finalize_truth(ctx):
    """prior_mdro_90d per isolate = MDRO flags from prior_history (<=90 d before that case) and earlier study cultures."""
    hist = {}
    for h in ctx.rows["prior_history"]:
        hist.setdefault(h["patient_id"], []).append(h)
    by_pat = {}
    for t in ctx.rows["truth_labels"]:
        sp = ctx.cases[t["case_id"]]
        by_pat.setdefault(t["patient_id"], []).append((sp["collected_at"], t))
    for pid, lst in by_pat.items():
        lst.sort(key=lambda x: (x[0], x[1]["isolate_id"]))
        for ts, t in lst:
            now = _parse_iso(ts)
            flags = set()
            for h in hist.get(pid, []):
                if now - timedelta(days=90) <= _parse_iso(h["culture_date"]) < now:
                    flags.update(h["mdro_flags"])
            for ts2, t2 in lst:
                d = now - _parse_iso(ts2)
                if timedelta(0) < d <= timedelta(days=90):
                    flags.update(CLASS_TAG[k] for k, v in t2["labels"].items() if v == "positive")
            t["prior_mdro_90d"] = sorted(flags)
