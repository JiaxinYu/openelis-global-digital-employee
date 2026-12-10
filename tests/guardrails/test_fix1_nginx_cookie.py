"""fix1 P-11: the OE proxy location marks JSESSIONID SameSite (static check of deploy/trial-full/nginx-full.conf)."""
from __future__ import annotations

import re
from pathlib import Path

CONF = Path(__file__).resolve().parents[2] / "deploy" / "trial-full" / "nginx-full.conf"


def _location_block(text: str, header: str) -> str:
    i = text.index(header)
    depth, j = 0, text.index("{", i)
    k = j
    while True:
        if text[k] == "{":
            depth += 1
        elif text[k] == "}":
            depth -= 1
            if depth == 0:
                return text[j:k + 1]
        k += 1


def test_oe_api_location_sets_samesite_lax_on_jsessionid():
    block = _location_block(CONF.read_text(encoding="utf-8"), "location /api/ {")
    assert re.search(r'^\s*proxy_cookie_path\s+~\^\(\.\*\)\$\s+"\$1;\s*SameSite=Lax"\s*;', block, re.M)


def test_conf_never_uses_proxy_cookie_flags_directive():
    # proxy image is nginx 1.15.12; proxy_cookie_flags needs >= 1.19.3 (nginx -t fails).  Comments may mention it.
    lines = [l.split("#", 1)[0] for l in CONF.read_text(encoding="utf-8").splitlines()]
    assert not any("proxy_cookie_flags" in l for l in lines)


def test_bridge_location_is_unchanged_and_has_no_cookie_flags():
    block = _location_block(CONF.read_text(encoding="utf-8"), "location /api/OpenELIS-Global/rest/digital-employee/ {")
    assert "proxy_cookie_path" not in block and "de-bridge:8099" in block
