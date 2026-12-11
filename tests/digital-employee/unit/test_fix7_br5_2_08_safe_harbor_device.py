"""T33-BR5-2-08: Safe Harbor category M also recognises bare MAC addresses, "Device serial SN-884412-A", SN-/S/N- prefixed tokens and IMEI; ordinary text is untouched."""
from __future__ import annotations

import pytest

from app.privacy.safe_harbor import scan_safe_harbor


@pytest.mark.parametrize("text", [
    "MAC 00:1A:2B:3C:4D:5E",
    "adapter 00-1a-2b-3c-4d-5e on the bench PC",
    "interface 001a.2b3c.4d5e",
    "Device serial SN-884412-A",
    "instrument serial 884412A",
    "analyzer s/n: XB-20931",
    "Pacemaker SN:99231-77",
    "IMEI: 356938035643809",
])
def test_device_identifiers_blocked(text):
    r = scan_safe_harbor(text)
    assert r["blocked"], text
    assert "M" in str(r), text


@pytest.mark.parametrize("text", [
    "serial dilution 1:2 then 1:4",
    "Serial 10x dilutions of the standard",
    "run at 12:30:45 on the analyzer",
    "ratio 2:1:3:4:5:6",
    "The device was calibrated yesterday",
    "SN-38 is an active metabolite of irinotecan",
    "fe80::1a:2b:3c:4d:5e",
    "Results: ALT 34 U/L, AST 29 U/L",
])
def test_ordinary_text_not_blocked_as_device(text):
    r = scan_safe_harbor(text)
    assert "M" not in str(r.get("categories", r)), text
