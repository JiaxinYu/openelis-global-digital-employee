"""red-team 1211: RT-WB-04 (days overflow -> 422, not 500) and RT-WB-06 (refs counted on the NFKC / zero-width-folded view)."""
from __future__ import annotations

import pytest

from app.clinical import patient_lookup as P
from app.core.errors import AgentError


@pytest.mark.parametrize("days", [10**9, 10**12, float("inf"), float("nan"), -1, 3651, True, "9" * 5000, "x"])
def test_window_days_never_overflow(days):
    with pytest.raises(AgentError) as e:
        P._window({"days": days})
    assert e.value.status_code == 422


def test_window_days_boundaries_ok():
    assert P._window({"days": 1})[2] == 1 and P._window({"days": P.MAX_DAYS})[2] == P.MAX_DAYS


@pytest.mark.parametrize("msg", ["INF000010 and ＩＮＦ000011", "INF000010 und IN​F000011", "INF000010 / ＩＮＦ００００１１"])
def test_extract_refs_counts_folded_variants(msg):
    assert len(P.extract_refs(msg)) >= 2


def test_extract_refs_single_unchanged():
    assert P.extract_refs("results of INF000010 please") == ["INF000010"]
