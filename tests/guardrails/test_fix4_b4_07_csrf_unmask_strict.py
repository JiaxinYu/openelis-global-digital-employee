"""T33-B4-07: de_bridge CSRF unmasking only decodes strict base64url; junk inserted into a valid masked token no longer validates."""
from __future__ import annotations

import base64
import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RAW = "0b6f3c1e-2d4a-4f7e-9c11-aa55bb66cc77"          # synthetic CSRF token


@pytest.fixture(scope="module")
def bridge():
    import os
    for k, v in {"BRIDGE_SHARED_SECRET": "s", "OE_SESSION_URL": "http://127.0.0.1:1/s", "DE_API_URL": "http://127.0.0.1:1", "GUARD_STATUS_TOKEN": "t"}.items():
        os.environ.setdefault(k, v)
    spec = importlib.util.spec_from_file_location("de_bridge_b407", ROOT / "deploy" / "trial-full" / "de_bridge.py")
    mod = importlib.util.module_from_spec(spec); sys.modules[spec.name] = mod; spec.loader.exec_module(mod)
    return mod


def mask(raw: str, pad: bytes = b"\x5a\xa5" * 18) -> str:
    r = raw.encode(); p = pad[: len(r)]
    return base64.urlsafe_b64encode(p + bytes(a ^ b for a, b in zip(r, p))).decode().rstrip("=")


def test_valid_masked_and_raw_tokens_accepted(bridge):
    assert bridge.csrf_ok(RAW, RAW)
    assert bridge.csrf_ok(RAW, mask(RAW))
    assert bridge.csrf_ok(RAW, mask(RAW) + "=" * (-len(mask(RAW)) % 4))          # padded form
    assert bridge.csrf_ok(RAW, mask(RAW, bytes(range(7, 43))))                   # a different mask


@pytest.mark.parametrize("junk", [" ", "\t", "\n", "+", "/", ".", "!", " "])
def test_junk_inside_masked_token_rejected(bridge, junk):
    t = mask(RAW)
    assert not bridge.csrf_ok(RAW, t[:10] + junk + t[10:])
    assert not bridge.csrf_ok(RAW, t + junk)


def test_wrong_or_empty_token_rejected(bridge):
    assert not bridge.csrf_ok(RAW, mask("another-token-value-0000000000000000000"))
    assert not bridge.csrf_ok(RAW, "")
    assert not bridge.csrf_ok("", mask(RAW))
