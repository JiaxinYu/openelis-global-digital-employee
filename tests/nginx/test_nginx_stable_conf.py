"""T33-B2-09 / nginx stable upgrade: static checks of the stable-form proxy config and its generator (deploy/trial-full/nginx-stable)."""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TF = ROOT / "deploy" / "trial-full"
NS = TF / "nginx-stable"
TOOL = NS / "nginx_stable.py"
REF_CONF, REF_INC, LEGACY_IN = NS / "ref" / "nginx-full.conf", NS / "ref" / "server.inc", NS / "ref" / "legacy-acl-nginx-full.conf.in"
LEGACY_INC = ROOT / "deploy" / "access-control" / "nginx" / "server.inc"
sys.path.insert(0, str(NS))
import nginx_stable as ns  # noqa: E402


def live(text):  # directive lines only (comments may mention the old spelling)
    return [l.split("#", 1)[0] for l in text.splitlines()]


def block(text, header):
    i = text.index(header); j = text.index("{", i); d = 0
    for k in range(j, len(text)):
        d += (text[k] == "{") - (text[k] == "}")
        if d == 0:
            return text[j:k + 1]


def test_reference_files_are_regenerated_byte_identical():
    assert ns.conf(LEGACY_IN.read_text()) == REF_CONF.read_text()
    assert ns.cookie(LEGACY_INC.read_text()) == REF_INC.read_text()


def test_no_legacy_proxy_cookie_path_samesite_left():
    for f in (REF_CONF, REF_INC):
        assert not any("proxy_cookie_path" in l for l in live(f.read_text())), f
        assert "proxy_cookie_path" not in f.read_text() and "1.15 has no" not in f.read_text(), f   # no stale comments either
    assert ns.check(str(REF_CONF)) == [] and ns.check(str(REF_INC)) == []


def test_native_samesite_in_api_and_guard_locations():
    conf, inc = REF_CONF.read_text(), REF_INC.read_text()
    assert re.search(r"^\s*proxy_cookie_flags ~ samesite=lax;", block(conf, "location /api/ {"), re.M)
    assert re.search(r"^\s*proxy_cookie_flags ~ samesite=lax;", block(inc, "location ~ ^/api/OpenELIS-Global/(rest/"), re.M)
    assert "proxy_cookie" not in block(conf, "location /api/OpenELIS-Global/rest/digital-employee/ {")   # DE bridge unchanged


def test_host_validation_in_http_and_both_servers():
    conf = REF_CONF.read_text()
    assert "map $http_host $oe_bad_host" in block(conf, "http {")
    servers = [m.start() for m in re.finditer(r"^\s*server \{", conf, re.M)]
    assert len(servers) == 2
    for s in servers:
        b = block(conf[s:], "server {")
        assert "if ($oe_bad_host) { return 400; }" in b
        # the check runs before any auth_request / proxy handling: it precedes every location
        assert b.index("$oe_bad_host") < (b.index("location") if "location" in b else len(b))
    assert conf.count("[nginx-stable:host-check begin]") == 3


def test_host_regex_accepts_and_rejects_expected_values():
    pat = re.search(r'"~(\^\[A-Za-z0-9\].*?)" 0;', ns.MAP).group(1)
    v6 = re.search(r'"~(\^\\\[.*?)" 0;', ns.MAP).group(1)
    ok = ["x", "127.0.0.1:18443", "lis.example.org", "de_bridge", "a-b.c:443"]
    bad = ["", "a b", 'a"b', "<script>", "evil@x", "a/b", "a%00b", "a\\b", "a:abc", ".a", "a" * 300, "a.example, b.example"]
    for h in ok:
        assert re.search(pat, h), h
    for h in bad:
        assert not re.search(pat, h) and not re.search(v6, h), h
    assert re.search(v6, "[::1]:18443") and re.search(v6, "[fe80::1]")


def test_default_server_and_explicit_tls():
    t = REF_CONF.read_text()
    assert "listen 443 ssl default_server;" in t and not re.search(r"listen\s+443\s+ssl\s+default\s*;", t)
    assert re.search(r"^\s*ssl_protocols TLSv1\.2 TLSv1\.3;", t, re.M)


def test_existing_behaviour_blocks_preserved():
    t = REF_CONF.read_text()
    for needle in ("include /etc/nginx/acl/server.inc;", "include /etc/nginx/acl/auth_request.inc;", "include /etc/nginx/acl/de_identity.inc;",
                   "proxy_pass http://frontend.openelis.org;", "proxy_read_timeout 3600s;", "proxy_buffering    off;",
                   "set $de_bridge_up http://de-bridge:8099;", "return 301 https://$host:${OE_HTTPS_PORT}$request_uri;", "absolute_redirect off;"):
        assert needle in t, needle
    assert not any("proxy_cookie_flags" in l for l in live(LEGACY_IN.read_text())) and "proxy_cookie_path" in LEGACY_IN.read_text()


def test_transform_is_idempotent_and_refuses_unexpected_layout(tmp_path):
    once = ns.conf(LEGACY_IN.read_text())
    assert ns.conf(once) == once
    try:
        ns.conf(LEGACY_IN.read_text().replace("server_name __;", "server_name x;"))
    except SystemExit as e:
        assert "STOP" in str(e)
    else:
        raise AssertionError("transform must stop on an unexpected layout")
    f = tmp_path / "o.conf"
    r = subprocess.run([sys.executable, str(TOOL), "conf", str(LEGACY_IN), str(f)], capture_output=True, text=True)
    assert r.returncode == 0 and f.read_text() == once


def test_check_flags_legacy_spelling(tmp_path):
    f = tmp_path / "x.inc"; f.write_text('proxy_cookie_path ~^(.*)$ "$1; SameSite=Lax";\n')
    assert subprocess.run([sys.executable, str(TOOL), "check", str(f)], capture_output=True).returncode == 1


def test_overlay_pins_digest_and_scripts_are_safe():
    ov = (TF / "compose.nginx-stable.yml").read_text()
    assert re.search(r"image: nginx@sha256:[0-9a-f]{64}", ov) and ":latest" not in ov and "entrypoint: []" in ov
    digest = re.search(r"sha256:[0-9a-f]{64}", ov).group(0)
    ap = (NS / "apply_nginx_stable_box.sh").read_text()
    assert digest in ap and "rollback" in ap and "T33-B2-09" in ap
    assert "docker rm" not in ap and "oe-full-proxy-1" in ap
    assert "up -d --no-deps" in (NS / "rollback_nginx_stable_box.sh").read_text()
