"""OWASP-1211 bridge: OWC1-14 Cache-Control and OWC1-15 Retry-After reach the browser; OWC1-17 / T33-BR5-4-09 OPTIONS is answered (no 501) and client-error codes are consistent."""
from __future__ import annotations

import http.client
import json

import pytest

from test_fix1_bridge import PATH, Fake, call, stack  # noqa: F401  (fixture reuse)


@pytest.fixture()
def rate_limited_upstream(monkeypatch):
    orig = Fake.do_GET

    def do_GET(self):
        if self.path.startswith("/internal/v1/rl"):
            b = b'{"error":{"code":"CHAT_RATE_LIMITED"}}'
            self.send_response(429)
            self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b)))
            self.send_header("Retry-After", "7"); self.send_header("Cache-Control", "no-store")
            self.end_headers(); self.wfile.write(b)
            return
        return orig(self)
    monkeypatch.setattr(Fake, "do_GET", do_GET)


def raw(port, method, sub, cookie="good"):
    c = http.client.HTTPConnection("127.0.0.1", port)
    c.request(method, PATH + sub, headers={"Cookie": "JSESSIONID=" + cookie, "X-CSRF-Token": "c"})
    r = c.getresponse()
    body = r.read()
    return r.status, {k.lower(): v for k, v in r.getheaders()}, body


def test_retry_after_and_cache_control_are_forwarded(stack, rate_limited_upstream):
    mod, port = stack
    st, h, _ = raw(port, "GET", "/rl")
    assert st == 429 and h.get("retry-after") == "7" and h.get("cache-control") == "no-store"


def test_bridge_error_responses_are_no_store(stack):
    mod, port = stack
    st, h, _ = raw(port, "GET", "/chat", cookie="nobody")
    assert st == 401 and h.get("cache-control") == "no-store"


@pytest.mark.parametrize("sub", ["/chat", "/conversations", "/does-not-exist"])
def test_options_is_not_501(stack, sub):
    mod, port = stack
    st, h, body = raw(port, "OPTIONS", sub, cookie="nobody")
    assert st == 204 and "OPTIONS" in h["allow"] and body == b""
    assert not any(k.startswith("access-control-") for k in h)           # no CORS grant
    assert not Fake.hits


def test_client_error_codes_are_validation_error(stack):
    mod, port = stack
    st, body = call(port, "POST", "/chat", body=b"{bad", headers={"Content-Type": "application/json"})
    assert st == 400 and body["error"]["code"] == "VALIDATION_ERROR"
