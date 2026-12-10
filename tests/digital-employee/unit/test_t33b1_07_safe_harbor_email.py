"""T33-B1-07: obfuscated e-mail addresses (spaces around @ / dots, [at] [dot], bare 'at ... dot') are detected as category F; ordinary text is not."""
from __future__ import annotations

import pytest

from app.privacy.safe_harbor import scan_safe_harbor


@pytest.mark.parametrize("text", [
    "test.user @ example . org", "john at example dot org", "test.user [at] example [dot] org", "test.user (at) example (dot) org", "patient email j o h n @ example . org lab results",
    "test.user　@　example.org", "ＴＥＳＴ．ＵＳＥＲ @ ｅｘａｍｐｌｅ . ｏｒｇ", "jane.doe{at}example{dot}com", "user@example.org",
])
def test_email_variants_detected(text):
    assert "F" in scan_safe_harbor(text)["hits"], text


@pytest.mark.parametrize("text", [
    "starting at noon . Then we run MIC 0.25 0.5", "meet at ward dot 3 tomorrow", "at 5 pm . ok", "BRCA2 and TP53", "the rules@0.1.0 version", "I'll look at it . Thanks again",
    "page 3 4 5 6 of 10", "send the report at 5 . Thanks for the help", "look at the TAT dot plot", "ast-rules@0.1.0",
])
def test_no_false_positive(text):
    assert "F" not in scan_safe_harbor(text)["hits"], text
