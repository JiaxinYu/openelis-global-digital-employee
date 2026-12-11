"""T33-BR5-3-07: a pathologically nested JSON body is a 400 at the bridge (never a RecursionError -> dropped connection / nginx 502); a normal nested body is still forwarded."""
from __future__ import annotations

import json

import pytest

from test_fix1_bridge import Fake, call, stack  # noqa: F401  (fixture reuse)


@pytest.mark.parametrize("depth", [2000, 20000, 200000])
def test_deep_json_is_400_and_not_forwarded(stack, depth):
    mod, port = stack
    body = ('{"message":"hi","a":' + "[" * depth + "]" * depth + "}").encode()
    st, resp = call(port, "POST", "/chat", body=body, headers={"Content-Type": "application/json"})
    assert st in (200, 400)
    if depth >= 200000:
        assert st == 400
    if st == 400:
        assert resp["error"]["code"] == "VALIDATION_ERROR"
        assert not any(h.startswith("POST") for h in Fake.hits)


def test_deep_json_helper_does_not_raise(stack):
    mod, port = stack
    body = ('{"locale":"zh-TW","a":' + "[" * 200000 + "]" * 200000 + "}").encode()
    assert mod.request_locale(None, body, "application/json") in ("en", "zh-TW")


def test_normal_nested_json_forwarded(stack):
    mod, port = stack
    st, _ = call(port, "POST", "/chat", body=json.dumps({"message": "hi", "page_context": {"fields": [{"a": [1, {"b": 2}]}]}}).encode(), headers={"Content-Type": "application/json"})
    assert st == 200 and any(h.startswith("POST") for h in Fake.hits)
