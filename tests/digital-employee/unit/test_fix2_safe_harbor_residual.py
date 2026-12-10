"""fix2 NF-8: Safe Harbor residuals - lower-case national id, homoglyph first letter, 'C2 2 2 3 3 3 4 4 4' grouped digits.
Not fixed (documented): nothing in this list.  False-positive guard cases are kept below."""
from __future__ import annotations

import pytest

from app.privacy.safe_harbor import scan_safe_harbor


@pytest.mark.parametrize("text", [
    "a123456789", "身分證 a123456789", "a 1 2 3 4 5 6 7 8 9", "A 1 2 3 4 5 6 7 8 9", "Α123456789", "А123456789", "C2 2 2 3 3 3 4 4 4", "c2 2 2 3 3 3 4 4 4",
    "ａ１２３４５６７８９", "A.1.2.3.4.5.6.7.8.9",
])
def test_national_id_variants_are_detected(text):
    assert "G" in scan_safe_harbor(text)["hits"], text


@pytest.mark.parametrize("text", [
    "see section 2 3 4 5 of the SOP", "page A1 2 3 4 of 10", "run a1 b2 c3 d4", "version 1.2.3", "sample count 1 2 3 4 5 6 7 8", "MIC 0.25 0.5 1 2 4 8", "BRCA1 and TP53 genes",
    "temperature a12345678 not an id", "abc1234567890", "хорошо работает",
])
def test_no_false_positive_on_ordinary_text(text):
    assert "G" not in scan_safe_harbor(text)["hits"], text
