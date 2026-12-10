"""T33-IMP-08: an OpenELIS accession (INF000010 ...) in a rule-review request is answered 422, never a silent whole-fixture review (same family as T33-B1-12)."""
from __future__ import annotations

import pytest
from test_t33b1_12_isolate_ref import _ref, _chat, fx_client  # noqa: F401  (fixture re-export)


@pytest.mark.parametrize("msg,expect", [("review susceptibility of INF000010", "INF000010"), ("請複核 inf000010 的藥敏", "INF000010"), ("run the MDRO screen", ""), ("MDRO screen for seed 42 in 2026", ""),
                                        ("validate SYN-I000001", "SYN-I000001")])
def test_extraction(msg, expect):
    assert _ref(msg) == expect


@pytest.mark.parametrize("msg", ["review susceptibility of INF000010", "請複核 INF000010 的藥敏"])
def test_accession_is_422(fx_client, msg):
    r = _chat(fx_client, msg)
    assert r.status_code == 422 and ("synthetic isolate" in r.text.lower() or "合成 isolate" in r.text)
