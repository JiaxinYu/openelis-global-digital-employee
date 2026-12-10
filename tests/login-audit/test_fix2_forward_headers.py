"""fix2 NF-2: a User-Agent with U+200B / U+202E / U+0085 must not make the sidecar's upstream request fail (it was 502 upstream_unreachable)."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import httpx
import pytest

SIDECAR = Path(__file__).resolve().parents[2] / "deploy" / "access-control" / "sidecar"


def _load():
    sys.path.insert(0, str(SIDECAR))
    try:
        spec = importlib.util.spec_from_file_location("login_audit_fix2", SIDECAR / "login_audit.py")
        mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
        return mod
    finally:
        sys.path.remove(str(SIDECAR))


def _build(h):
    return httpx.Request("POST", "http://oe/api/OpenELIS-Global/ValidateLogin", headers=httpx.Headers(list(h.items())), content=b"x")


@pytest.mark.parametrize("ua", ["Mozilla/5.0 ​X", "UA ‮evil", "UA\u0085x", "Mozilla 瀏覽器 ✓", "a​‮\u0085b"])
def test_non_ascii_user_agent_is_forwardable(ua):
    m = _load()
    h = httpx.Headers()                                   # like the sidecar's hdrs_from(): item assignment (utf-8) keeps the raw value
    for k, v in (("user-agent", ua), ("accept", "*/*"), ("cookie", "JSESSIONID=abc")):
        h[k] = v
    with pytest.raises(Exception):
        _build(h)                                         # the failure being fixed (httpx encodes header values as ASCII)
    safe = m.forward_safe(h)
    req = _build(safe)
    assert req.headers["cookie"] == "JSESSIONID=abc" and req.headers["accept"] == "*/*"
    assert all(ch not in req.headers["user-agent"] for ch in "​‮\u0085")


def test_ascii_headers_untouched():
    m = _load()
    h = httpx.Headers(); h["user-agent"] = "Mozilla/5.0 (X11)"; h["x"] = "1"
    assert m.forward_safe(h) is h


def test_app_hook_present_before_headers_are_built():
    src = (SIDECAR / "app.py").read_text(encoding="utf-8")
    assert src.index("login_audit.forward_safe(hdrs)") < src.index('fwd = Headers((k, v) for k, v in hdrs.items()')
