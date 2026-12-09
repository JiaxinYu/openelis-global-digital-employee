"""fix1 P-07: Safe Harbor scan sees through full-width forms, zero-width characters and space-split identifiers. Synthetic strings only."""
from __future__ import annotations

import json

import pytest

from app.privacy.safe_harbor import scan_safe_harbor as scan

ZW = "​"


@pytest.mark.parametrize("text,cat", [
    ("id Ａ１２３４５６７８９ on file", "G"),
    ("id A 1 2 3 4 5 6 7 8 9 on file", "G"),
    ("id A 123 456 789 on file", "G"),
    (f"id A12{ZW}3456{ZW}789 on file", "G"),
    ("身分證字號：Ａ１２３４５６７８９", "G"),
    ("call ０９１２－３４５－６７８ today", "D"),
    (f"call 0912{ZW}-345{ZW}-678 today", "D"),
    ("contact ａ.ｂ＠ｅｘａｍｐｌｅ.ｏｒｇ", "F"),
    ("collected on ２０２６－０３－０５", "C"),
])
def test_obfuscated_identifiers_are_detected(text, cat):
    r = scan(text)
    assert r["blocked"] and cat in r["hits"], (text, r)
    assert "123456789" not in json.dumps(r) and "A1" not in json.dumps(r)   # categories and counts only


@pytest.mark.parametrize("text", [
    "TAT 45 min; 10^5 CFU/mL", "ward A12 bed 3", "step 1 2 3 4 then rinse", "Hb 5/97", "the 3 of 4 samples were pending",
    "dilution 1 2 4 8 16", "see page 3 4 5 6 of the manual",
])
def test_ordinary_text_has_no_new_false_positive(text):
    assert scan(text)["hits"] == {}


def test_plain_counts_are_unchanged_not_doubled():
    assert scan("id A123456789 on file")["hits"] == {"G": 1}
    assert scan("id Ａ１２３４５６７８９ on file")["hits"] == {"G": 1}
    assert scan("a@example.org and b@example.org")["hits"]["F"] == 2
