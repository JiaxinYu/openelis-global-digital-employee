"""H-2: Safe Harbor detector (164.514(b)(2)(i)(A)-(R)). Synthetic strings only."""
from __future__ import annotations

import json

import pytest

from app.privacy import safe_harbor as sh
from app.privacy.safe_harbor import scan_safe_harbor as scan

# category -> (positive text, the identifying substring that must never appear in output, negative text)
CASES = {
    "B": ("Residence: 12 Main Street, zip 036", "12 Main Street", "Residence: unknown; zip 100"),
    "C": ("collected on 2026-03-05 08:10", "2026-03-05", "report issued in 2026; Hb 5/97"),
    "D": ("call 0912-345-678 today", "0912-345-678", "TAT 45 min; 10^5 CFU/mL"),
    "E": ("fax: 02-2345-6780", "02-2345-6780", "fax machine broken"),
    "F": ("contact a.b@example.org", "a.b@example.org", "contact the ward by internal message"),
    "G": ("id A123456789 on file", "A123456789", "ward A12 bed 3"),
    "H": ("MRN: 7654321", "7654321", "MRN field is empty"),
    "I": ("member id ZX99881", "ZX99881", "member of the team"),
    "J": ("account number 99887766", "99887766", "account closed"),
    "K": ("license no. 55-1234", "55-1234", "licensed technologist"),
    "L": ("plate: ABC-1234", "ABC-1234", "plate count 40 colonies"),
    "M": ("serial number: SN12345X", "SN12345X", "serial dilution 1:8"),
    "N": ("see https://lab.example.org/r/1", "lab.example.org", "see the ward notice board"),
    "O": ("from 192.168.1.20", "192.168.1.20", "ratio 1:2:3 at 12:30:45"),
    "P": ("fingerprint on file", "fingerprint", "finger-stick sample"),
    "Q": ("full-face photograph attached", "full-face", "face mask worn"),
    "R": ("accession: LAB123456", "LAB123456", "accession pending"),
}


@pytest.mark.parametrize("cat", sorted(CASES))
def test_category_positive_and_negative(cat):
    pos, secret, neg = CASES[cat]
    r = scan(pos)
    assert r["blocked"] is True and cat in r["hits"] and r["hits"][cat] >= 1
    assert secret not in json.dumps(r, ensure_ascii=False)  # output never echoes matched text
    rn = scan(neg)
    assert cat not in rn["hits"], (cat, neg, rn)


def test_category_a_names_only_via_known_identifiers():
    assert scan("Wang Xiao-Ming was seen")["hits"] == {}  # cannot detect names by pattern
    r = scan("Wang Xiao-Ming was seen", known_identifiers=[("A", "wang  xiao-ming")])
    assert r["hits"] == {"A": 1} and r["blocked"]
    assert "Wang" not in json.dumps(r)


def test_known_identifiers_exact_match_plain_string_is_category_r():
    r = scan("sample LABX-77 was received", known_identifiers=["LABX-77"])
    assert r["hits"] == {"R": 1}
    assert scan("sample LABX-777 was received", known_identifiers=["LABX-77"])["hits"] == {}


def test_age_over_89_boundary():
    assert scan("89 years old")["hits"] == {}
    assert scan({"age_years": 89})["hits"] == {}
    assert scan("90 years old")["hits"] == {"C": 1}
    assert scan({"age_years": 95})["hits"] == {"C": 1}
    assert scan("95歲")["hits"] == {"C": 1}


@pytest.mark.parametrize(
    "text",
    ["3/5/2026", "Mar 5, 2026", "5 March 2026", "114年3月5日", "20260305", "2026.03.05", "March 2026"],
)
def test_multiple_date_formats(text):
    assert scan(text)["hits"].get("C") == 1


@pytest.mark.parametrize("text", ["5/97", "Hb 5/97 g/dL", "mg/L 10^5 CFU/mL", "MIC <=0.5", "13/45/99"])
def test_false_positive_cases_not_dates(text):
    assert "C" not in scan(text)["hits"]


def test_synthetic_ids_not_misread_as_date_or_phone():
    r = scan("SYN-C00001 SYN-I000001 SYN-R000001 SYN-ACC-20260305-0001 SYN-P00001 SYN-M000001")
    assert "C" not in r["hits"] and "D" not in r["hits"]
    assert r["hits"].get("R", 0) >= 4 and r["hits"].get("H") == 1


def test_lab_units_not_phone():
    for t in ("mg/dL 12-345", "1.5 x 10^9/L", "WBC 10.2 K/uL", "pH 7.35-7.45"):
        assert "D" not in scan(t)["hits"], t


def test_zip_codes_five_nine_and_hhs_restricted_three_digit():
    assert "B" in scan("zip code: 12345")["hits"]
    assert "B" in scan("ZIP 94105-1234")["hits"]
    assert "B" in scan("zip 036")["hits"] and "B" in scan("zip 893")["hits"]
    assert "B" not in scan("zip 100")["hits"]
    assert len(sh.RESTRICTED_ZIP3) == 17


def test_address_words_chinese_and_english():
    assert "B" in scan("新北市板橋區文化路100號")["hits"]
    assert "B" in scan("742 Evergreen Terrace Road")["hits"] or "B" in scan("742 Evergreen Road")["hits"]


def test_ipv6_and_ipv4():
    assert scan("fe80::1ff:fe23:4567:890a")["hits"] == {"O": 1}
    assert scan("2001:0db8:85a3:0000:0000:8a2e:0370:7334")["hits"] == {"O": 1}
    assert scan("10.20.30.40")["hits"] == {"O": 1}
    assert scan("12:30:45")["hits"] == {}


def test_object_input_is_scanned_by_value_with_key_labels():
    r = scan({"patient": {"mrn": "123456", "note": "fine"}, "tags": ["x", "tel: 02-2345-6789"]})
    assert r["hits"].get("H") == 1 and r["hits"].get("D") == 1
    assert "123456" not in json.dumps(r) and "2345" not in json.dumps(r)


def test_clean_text_is_not_blocked_but_not_declared_deidentified():
    r = scan("Review prompt: S/R contradiction on a reading; please recheck.")
    assert r == {"hits": {}, "blocked": False}
    assert "NOT mean" in sh.__doc__ and "DETECT" in sh.__doc__


def test_output_only_categories_and_counts():
    r = scan("MRN: 123456 and MRN: 654321 call 0912-345-678")
    assert set(r) == {"hits", "blocked"} and all(isinstance(v, int) for v in r["hits"].values())
    assert r["hits"]["H"] == 2


def test_version_strings_are_not_email():
    assert "F" not in scan("ast-rules@0.1.0 prompt@3 SYNTH-CLSI-like-2026")["hits"]
    assert scan("a.b@lab.example.org")["hits"].get("F") == 1
