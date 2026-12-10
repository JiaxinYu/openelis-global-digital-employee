"""fix1: client-supplied audit fields (User-Agent, login name, request id) are length-capped and stripped of control / bidi / zero-width characters."""
from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

SIDECAR = Path(__file__).resolve().parents[2] / "deploy" / "access-control" / "sidecar"


def _load():
    sys.path.insert(0, str(SIDECAR))
    try:
        spec = importlib.util.spec_from_file_location("login_audit_fix1", SIDECAR / "login_audit.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    finally:
        sys.path.remove(str(SIDECAR))


def test_clean_strips_controls_and_invisible_but_keeps_text():
    m = _load()
    ua = "Mozilla/5.0\r\nX-Forged: 1\x00\x07‮​ \u0085 ﻿ (X11) <script>alert(1)</script>"
    out = m._clean(ua, 200)
    assert "\r" not in out and "\n" not in out and "\x00" not in out
    for ch in ("‮", "​", " ", " ", "\u0085", "﻿"):
        assert ch not in out
    assert out.startswith("Mozilla/5.0X-Forged: 1") and "<script>alert(1)</script>" in out      # original text kept (escape on display)


def test_clean_caps_length_and_keeps_normal_unicode():
    m = _load()
    assert len(m._clean("A" * 5000, 200)) == 200
    assert m._clean("使用者代理 / Ünïcode ✓", 50) == "使用者代理 / Ünïcode ✓"
    assert m._clean(None, 10) == ""
    assert m.UA_MAX >= 16
