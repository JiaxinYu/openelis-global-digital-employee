"""T33-B2-06: day-month-name-year dates separated by '-', '.' or '/' ('31-Dec-1975') are detected as category C; ordinary ids / ranges are not."""
from __future__ import annotations

import pytest

from app.privacy.safe_harbor import scan_safe_harbor


@pytest.mark.parametrize("text", ["DOB 31-Dec-1975", "born 31.Dec.1975", "Dec-31-1975", "1975-Dec-31", "31-Dec-75", "admitted 5-Mar-2026", "DOB 31 Dec 1975", "Dec 31, 1975"])
def test_month_name_dates_detected(text):
    assert "C" in scan_safe_harbor(text)["hits"], text


@pytest.mark.parametrize("text", ["ACL26-12-Mar", "Lot ABC-12-may-x", "MIC 0.25 at 4 hours dot plot", "TAT 3-5 days", "v3.12-Dec", "Order 12-mar-9", "CBC 4.5-11.0 x10^9/L"])
def test_ids_and_ranges_not_flagged(text):
    assert "C" not in scan_safe_harbor(text)["hits"], text
