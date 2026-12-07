"""檢驗項目目錄：單位、參考範圍、危急值、異常／危急比例、時序參數。

數值為「教科書級」合成範圍，不得用於任何臨床判讀。
ref：(low, high) 或 {"M": (lo, hi), "F": (lo, hi)}。
crit：(crit_low, crit_high)，None 表示該側無危急門檻。
abn / crit_rate：超出參考區間比例（含危急）／危急比例。
"""

# 各類別（每個類別對應一台儀器）
CATEGORIES = {
    "bg": {"instrument": "SIM-BG-01", "proto": "hl7", "section": "Blood Gas", "stat_day": 1.0, "stat_night": 1.0,
           "ph": (8, 0.50), "ph2": (6, 0.40), "ph3": (5, 0.50)},
    "hema": {"instrument": "SIM-HEMA-01", "proto": "astm", "section": "Hematology", "stat_day": 0.08, "stat_night": 0.35,
             "ph": (45, 0.60), "ph2": (25, 0.50), "ph3": (20, 0.60)},
    "chem": {"instrument": "SIM-CHEM-01", "proto": "astm", "section": "Biochemistry", "stat_day": 0.08, "stat_night": 0.35,
             "ph": (60, 0.60), "ph2": (40, 0.55), "ph3": (45, 0.65)},
    "coag": {"instrument": "SIM-COAG-01", "proto": "hl7", "section": "Coagulation", "stat_day": 0.10, "stat_night": 0.30,
             "ph": (40, 0.55), "ph2": (20, 0.45), "ph3": (25, 0.55)},
    "micro": {"instrument": "SIM-MICRO-01", "proto": "hl7", "section": "Microbiology", "stat_day": 0.0, "stat_night": 0.0,
              "ph": (90, 0.70), "ph2": (0, 0.0), "ph3": (0, 0.0)},
}
# ph = (median minutes, sigma) of collected->received, received->analyzed, analyzed->reported

# (code, name, unit, ref, crit, abn, crit_rate, decimals)
_T = lambda code, name, unit, ref, crit, abn, cr, dec: dict(
    code=code, name=name, unit=unit, ref=ref, crit=crit, abn=abn, crit_rate=cr, dec=dec)

TESTS = {
    "bg": [
        _T("PH", "pH", "", (7.35, 7.45), (7.20, 7.60), 0.18, 0.02, 2),
        _T("PCO2", "pCO2", "mmHg", (35.0, 45.0), (20.0, 70.0), 0.18, 0.02, 1),
        _T("PO2", "pO2", "mmHg", (80.0, 100.0), (40.0, None), 0.18, 0.02, 1),
        _T("LAC", "Lactate", "mmol/L", (0.5, 2.2), (None, 4.0), 0.18, 0.02, 1),
    ],
    "hema": [
        _T("WBC", "WBC", "10^9/L", (4.0, 10.0), (2.0, 30.0), 0.14, 0.010, 1),
        _T("RBC", "RBC", "10^12/L", {"M": (4.3, 5.8), "F": (3.8, 5.1)}, None, 0.10, 0.0, 2),
        _T("HGB", "Hemoglobin", "g/L", {"M": (130.0, 175.0), "F": (115.0, 150.0)}, (70.0, 200.0), 0.16, 0.012, 0),
        _T("HCT", "Hematocrit", "L/L", {"M": (0.40, 0.52), "F": (0.36, 0.46)}, (0.20, 0.60), 0.10, 0.003, 2),
        _T("PLT", "Platelet", "10^9/L", (150.0, 400.0), (20.0, 1000.0), 0.12, 0.008, 0),
        _T("MCV", "MCV", "fL", (80.0, 100.0), None, 0.08, 0.0, 1),
    ],
    "chem": [
        _T("GLU", "Glucose", "mmol/L", (3.9, 5.6), (2.2, 27.8), 0.12, 0.008, 1),
        _T("K", "Potassium", "mmol/L", (3.5, 5.1), (2.8, 6.5), 0.08, 0.006, 1),
        _T("NA", "Sodium", "mmol/L", (136.0, 145.0), (120.0, 160.0), 0.06, 0.003, 0),
        _T("CA", "Calcium", "mmol/L", (2.15, 2.55), (1.6, 3.5), 0.05, 0.002, 2),
        _T("CREA", "Creatinine", "umol/L", {"M": (62.0, 115.0), "F": (44.0, 97.0)}, None, 0.10, 0.0, 0),
        _T("BUN", "Urea nitrogen", "mmol/L", (2.9, 8.2), (None, 35.0), 0.07, 0.002, 1),
        _T("ALT", "ALT", "U/L", (7.0, 40.0), None, 0.10, 0.0, 0),
        _T("AST", "AST", "U/L", (13.0, 35.0), None, 0.09, 0.0, 0),
        _T("TBIL", "Total bilirubin", "umol/L", (3.4, 20.5), (None, 300.0), 0.06, 0.002, 1),
        _T("ALB", "Albumin", "g/L", (35.0, 52.0), None, 0.05, 0.0, 0),
    ],
    "coag": [
        _T("PT", "Prothrombin time", "s", (11.0, 14.0), None, 0.12, 0.0, 1),
        _T("INR", "INR", "", (0.8, 1.2), (None, 5.0), 0.12, 0.008, 2),
        _T("APTT", "APTT", "s", (25.0, 37.0), (None, 100.0), 0.12, 0.008, 1),
    ],
}

# 微生物培養項目 (code, name, specimen weight, positive rate)
CULTURES = [
    ("BLOODCX", "Blood culture", 0.25, 0.08),
    ("URINECX", "Urine culture", 0.45, 0.18),
    ("WOUNDCX", "Wound culture", 0.20, 0.30),
    ("SPUTUMCX", "Sputum culture", 0.10, 0.25),
]
ORGANISMS = ["E. coli", "S. aureus", "K. pneumoniae", "P. aeruginosa", "C. albicans"]
CONTAMINATED_RATE = 0.03

# profile -> {category: samples per day}
PROFILES = {
    "small": {"days": 14, "per_day": {"hema": 50, "chem": 64, "coag": 21, "bg": 18, "micro": 11}},
    "mini": {"days": 3, "per_day": {"hema": 12, "chem": 14, "coag": 6, "bg": 8, "micro": 6}},
}

HOUR_WEIGHTS = [0.3] * 6 + [1.5, 3.0, 3.5, 3.0, 2.0, 1.5, 1.0, 1.5, 1.5, 1.2, 1.0, 0.8,
                            0.6, 0.6, 0.6, 0.6, 0.4, 0.4]
assert len(HOUR_WEIGHTS) == 24

ALL_CODES = {t["code"]: (cat, t) for cat, ts in TESTS.items() for t in ts}
CSV_INSTRUMENT = "SIM-FILE-01"
