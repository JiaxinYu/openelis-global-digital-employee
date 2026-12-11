"""T33-B2-09 / nginx stable upgrade: static checks of the stable-form proxy config and its generator (deploy/trial-full/nginx-stable)."""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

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
    assert ns.login_limit_inc(ns.sec_inc(ns.cookie(LEGACY_INC.read_text()))) == REF_INC.read_text()
    assert ns.HEADERS == (NS / "ref" / "security_headers.inc").read_text()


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


# ---- T33-SAST-07: security response headers --------------------------------------------------------------------------------------------
SEC = NS / "ref" / "security_headers.inc"
WANT = {"Strict-Transport-Security": "max-age=15552000", "X-Content-Type-Options": "nosniff", "X-Frame-Options": "SAMEORIGIN",
        "Referrer-Policy": "strict-origin-when-cross-origin", "Content-Security-Policy": "frame-ancestors 'self'"}


def test_sast07_header_snippet_content():
    t = SEC.read_text()
    assert t == ns.HEADERS
    adds = dict(re.findall(r'^add_header (\S+) "([^"]*)" always;$', t, re.M))
    for k, v in WANT.items():
        assert adds[k] == v, k
    assert "includeSubDomains" not in t.split("add_header Strict")[1].split("\n")[0] and "preload" not in t.split("add_header Strict")[1].split("\n")[0]
    assert int(re.search(r"max-age=(\d+)", adds["Strict-Transport-Security"]).group(1)) <= 31536000
    perm = adds["Permissions-Policy"]
    assert all(f"{f}=()" in perm for f in ("camera", "microphone", "geolocation"))
    assert "Content-Security-Policy-Report-Only" not in t and "script-src" not in t     # full CSP deliberately not set
    for h in adds:  # upstream copies are dropped so nothing is sent twice
        assert f"proxy_hide_header {h};" in t, h
    assert all(l.endswith("always;") for l in t.splitlines() if l.startswith("add_header"))


def test_sast07_server_tokens_off_and_include_at_server_level():
    conf = REF_CONF.read_text()
    assert re.search(r"^\s*server_tokens off;", block(conf, "http {"), re.M)
    srv = conf[conf.index("listen 443"):]
    assert ns.HDR_INC in srv.split("location / {")[0]      # server level (parent of every location that has no add_header)


def test_sast07_every_add_header_location_includes_the_snippet():
    # nginx drops inherited add_header in a location that defines its own -> each such location must include the snippet again
    for f in (REF_CONF, REF_INC):
        text = f.read_text()
        locs = [m.start() for m in re.finditer(r"^\s*location\b[^\n]*\{", text, re.M)]
        n_own = 0
        for s in locs:
            b = block(text[s:], text[s:].split("\n", 1)[0].strip())
            body = "\n".join(l.split("#", 1)[0] for l in b.splitlines())
            if re.search(r"^\s*add_header\b", body, re.M):
                n_own += 1
                assert ns.HDR_INC in body, (f.name, text[s:].split("\n", 1)[0])
        if f is REF_INC:
            assert n_own == 3      # @acl_403, @acl_401, /fhir
    assert ns.check(str(REF_CONF)) == [] and ns.check(str(REF_INC)) == []


def test_sast07_transform_adds_headers_idempotently_and_check_flags_missing(tmp_path):
    once = ns.conf(LEGACY_IN.read_text())
    assert ns.conf(once) == once and once.count(ns.HDR_INC) == 2      # server level + the OWC2-07 /session location (own add_header)
    inc = ns.sec_inc(ns.cookie(LEGACY_INC.read_text()))
    assert ns.sec_inc(inc) == inc and inc.count(ns.HDR_INC) == 3
    f = tmp_path / "x.conf"
    f.write_text(once.replace("server_tokens off;", "").replace(ns.HDR_INC, ""))
    assert any("server_tokens" in b for b in ns.check(str(f)))
    g = tmp_path / "server.inc"
    g.write_text(ns.cookie(LEGACY_INC.read_text()))
    assert any("add_header" in b for b in ns.check(str(g)))


def test_sast07_apply_script_stages_the_snippet():
    ap = (NS / "apply_nginx_stable_box.sh").read_text()
    assert 'nginx_stable.py" headers "$STAGE/acl/security_headers.inc"' in ap


def test_rt_ext_f1_login_rate_limit():
    conf, inc = REF_CONF.read_text(), REF_INC.read_text()
    http = block(conf, "http {")
    assert re.search(r"^\s*limit_req_zone \$oe_login_limit_key zone=oe_login:\d+m rate=\d+r/m;", http, re.M)
    assert re.search(r"^\s*limit_req_status 429;", http, re.M)
    assert 'POST:/api/OpenELIS-Global/ValidateLogin$" $oe_login_ip' in http          # only the login POST is keyed; everything else maps to "" (uncounted)
    loc = block(inc, "location ~ ^/api/OpenELIS-Global/(rest/")
    assert re.search(r"^\s*limit_req zone=oe_login burst=\d+ nodelay;", loc, re.M)
    assert ns.check(str(REF_CONF)) == [] and ns.check(str(REF_INC)) == []
    # idempotent and the stage tool refuses a conf without the zone
    assert ns.conf(conf) == conf and ns.login_limit_inc(inc) == inc


# ---- RT-AB-A: invalid `lang` query argument must never reach upstream (Spring LocaleChangeInterceptor -> 500) --------------------------------
import shutil  # noqa: E402

LANG_OK = ["en", "fr", "es", "zh", "zh_CN", "zh-CN", "fr_MG", "fr-mg", "zh-TW", "zh_TW", "zh-tw", "EN", "En", "en_US", "en-us", "pt_AO"]
LANG_BAD_VALUES = ["", "xx", "e", "english", "en%00", "en%0d%0a", "en%20", "en%2f", "%65n", "en;", "en'", "en\"", "../en", "en_", "_en", "en__US", "fr_FR",
                   "a" * 5000, "(en", "en|fr", "en.*", ".*"]


def _lang_maps():
    """The generated maps evaluated in python the way nginx does (first match wins in file order; ~* = case-insensitive PCRE)."""
    conf = REF_CONF.read_text()
    assert conf.count(ns.GBEGIN) == 3 and conf.count("if ($oe_bad_lang) { return 400; }") == 2    # map block + 2 servers
    return conf


def _is_bad(args):
    """Model of the generated maps, built from the same regex strings the generator emits."""
    name = ns.LANG_NAME
    present = re.search(r"(^|&)%s(=|&|$)" % name, args, re.I) is not None
    dup = re.search(r"(^|&)%s(=|&|$).*&%s(=|&|$)" % (name, name), args, re.I) is not None
    m = re.search(r"(?:^|&)lang=([^&]*)", args)                      # nginx $arg_lang: raw first `lang` value ("" when absent)
    val = m.group(1) if m else ""
    ok = re.search(ns.LANG_RE, val, re.I) is not None
    return not (not present or (not dup and ok))


def test_lang_check_present_in_generated_conf_and_idempotent():
    conf = _lang_maps()
    http = block(conf, "http {")
    assert "map $arg_lang $oe_lang_valueok" in http and "map $args $oe_lang_dup" in http
    for s in [m.start() for m in re.finditer(r"^\s*server \{", conf, re.M)]:
        b = block(conf[s:], "server {")
        assert "if ($oe_bad_lang) { return 400; }" in b and b.index("$oe_bad_lang") < (b.index("location") if "location" in b else len(b))
    assert ns.conf(conf) == conf and ns.check(str(REF_CONF)) == []
    assert "$oe_bad_lang" not in LEGACY_IN.read_text()


def test_lang_regex_is_anchored_alternation_without_nested_quantifiers():
    r = ns.LANG_RE
    assert r.startswith("^(") and r.endswith(")$")
    assert not re.search(r"[)\]][*+{]", r) and ".*" not in r                  # no quantified groups -> not ReDoS-prone
    assert not re.search(r"[)\]][*+{]", ns.LANG_NAME)
    for l in ("en", "fr", "es"):
        assert l in ns.LANG_CODES
    assert any(c.startswith("zh") for c in ns.LANG_CODES)


def test_lang_value_cases():
    for v in LANG_OK:
        assert not _is_bad("lang=" + v), v
        assert not _is_bad("a=1&lang=%s&b=2" % v), v
    for v in LANG_BAD_VALUES:
        assert _is_bad("lang=" + v), v
        assert _is_bad("x=1&lang=" + v), v


def test_lang_absent_and_lookalike_params_untouched():
    for a in ("", "x=1", "language=xx", "xlang=", "lang2=", "a=lang", "q=%26lang%3D"):
        assert not _is_bad(a), a


def test_lang_duplicated_encoded_name_and_bare():
    for a in ("lang=en&lang=fr", "lang=en&lang=", "lang=&lang=en", "lang=en&LANG=xx", "lang=en&l%61ng=xx", "lang=en&x=1&lang=zz", "lang", "lang&x=1",
              "l%61ng=en", "%6cang=xx", "%4C%41NG=en", "lang=en&%6Cang=en"):
        assert _is_bad(a), a


def _docker_nginx():
    if not shutil.which("docker") and not shutil.which("sudo"):
        return None
    for pre in (["docker"], ["sudo", "-n", "docker"]):
        try:
            if subprocess.run(pre + ["image", "inspect", "nginx:stable-alpine"], capture_output=True, timeout=30).returncode == 0:
                return pre
        except (OSError, subprocess.SubprocessError):
            continue
    return None


def _mini_conf(tmp_path):
    f = tmp_path / "mini.conf"
    f.write_text("events {}\nhttp {\n" + ns.LANG_MAP + """    server {
        listen 8080;
        if ($oe_bad_lang) { return 400; }
        location / { return 200 "upstream:$args"; }
    }
}
""")
    return f


def test_lang_generated_maps_pass_nginx_t_and_behave(tmp_path):
    """Real nginx (local image, no network, no oe-* container): `nginx -t` on the maps, then request each case; a 400 never reaches `location /`."""
    pre = _docker_nginx()
    if pre is None:
        print("SKIP: no local nginx:stable-alpine image")
        return
    f = _mini_conf(tmp_path)
    run = pre + ["run", "--rm", "--network", "none", "-v", f"{f}:/etc/nginx/nginx.conf:ro", "nginx:stable-alpine"]
    r = subprocess.run(run + ["nginx", "-t"], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    cases = {"lang=en": 200, "lang=FR": 200, "lang=zh_CN": 200, "lang=zh-TW": 200, "x=1": 200, "": 200, "lang=": 400, "lang=xx": 400, "lang=en&lang=fr": 400, "lang=%65n": 400,
             "l%61ng=en": 400, "lang": 400, "lang=en&LANG=xx": 400, "lang=" + "a" * 3000: 400}
    script = "nginx; sleep 1; " + "; ".join(
        "echo \"$(wget -q -S -O- 'http://127.0.0.1:8080/?%s' 2>&1 | head -1)|%s\"" % (a, a[:40]) for a in cases)
    r = subprocess.run(run[:-1] + ["--entrypoint", "sh", "nginx:stable-alpine", "-c", script], capture_output=True, text=True, timeout=120)
    out = r.stdout
    for a, code in cases.items():
        line = [l for l in out.splitlines() if l.endswith("|" + a[:40])]
        assert line, (a, out)
        assert (" 200 " in line[0]) == (code == 200), (a, line[0])


# ---- RT-01: per-client-IP limit on POST .../rest/digital-employee/chat only --------------------------------------------------------------
DE_LOC = "location /api/OpenELIS-Global/rest/digital-employee/ {"


def test_rt01_chat_limit_static():
    conf = REF_CONF.read_text()
    http = block(conf, "http {")
    assert re.search(r"^\s*limit_req_zone \$oe_chat_limit_key zone=oe_chat:\d+m rate=60r/m;", http, re.M)
    assert re.search(r'"~\^POST:/api/OpenELIS-Global/rest/digital-employee/chat/\?\$" \$oe_login_ip;', http)   # same client key as the login limit
    assert re.search(r'^\s*default "";', block(http, 'map "$request_method:$uri" $oe_chat_limit_key'), re.M)    # everything else is uncounted
    assert "zone=oe_login:" in http and http.count("limit_req_status 429;") == 1
    loc = block(conf, DE_LOC)
    assert re.search(r"^\s*limit_req zone=oe_chat burst=20 nodelay;", loc, re.M)
    assert "auth_request.inc" in loc and "de_identity.inc" in loc and "proxy_pass" in loc                      # prefix location behaviour unchanged
    assert conf.count("limit_req zone=oe_chat") == 1 and conf.count("limit_req zone=oe_login") == 0              # login limit still lives in server.inc only
    assert ns.check(str(REF_CONF)) == [] and ns.conf(conf) == conf


def test_rt01_check_flags_missing_chat_limit(tmp_path):
    f = tmp_path / "x.conf"
    f.write_text(REF_CONF.read_text().replace("zone=oe_chat", "zone=oe_gone"))
    assert any("chat rate-limit" in b for b in ns.check(str(f)))


def test_rt01_chat_limit_behaviour_in_real_nginx(tmp_path):
    """Real nginx (local image, no network): 60r/m + burst 20 -> the 22nd POST /chat is 429; GET /chat, other DE paths and login-key space unaffected."""
    pre = _docker_nginx()
    if pre is None:
        print("SKIP: no local nginx:stable-alpine image")
        return
    f = tmp_path / "chat.conf"
    f.write_text("events {}\nhttp {\n" + ns.LOGIN_ZONE + ns.CHAT_ZONE + """    server {
        listen 8080;
        location / { return 200 "other"; }
        """ + DE_LOC + """
""" + ns.CHAT_LIMIT + """            root /usr/share/nginx/html;          # (a rewrite-phase `return` would run before limit_req)
            try_files /index.html =404;
        }
    }
}
""")
    run = pre + ["run", "--rm", "--network", "none", "-v", f"{f}:/etc/nginx/nginx.conf:ro", "nginx:stable-alpine"]
    r = subprocess.run(run + ["nginx", "-t"], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    base = "http://127.0.0.1:8080/api/OpenELIS-Global/rest/digital-employee/"
    post = lambda path: "echo \"R:$(wget -q -S -O- --post-data=x '%s%s' 2>&1 | head -1 | cut -d' ' -f4)\"" % (base, path)
    get = lambda path: "echo \"R:$(wget -q -S -O- '%s%s' 2>&1 | head -1 | cut -d' ' -f4)\"" % (base, path)
    script = "nginx; sleep 1; " + "; ".join([post("chat")] * 25 + [post("tasks")] * 25 + [get("chat")] * 25 + [post("chat-x")] * 5)
    r = subprocess.run(run[:-1] + ["--entrypoint", "sh", "nginx:stable-alpine", "-c", script], capture_output=True, text=True, timeout=180)
    lines = [l[2:] for l in r.stdout.splitlines() if l.startswith("R:")]     # (nginx access-log lines share stdout)
    chat, rest = lines[:25], lines[25:]
    # the static stand-in answers POST with 405 (not 429 = passed the limiter); GET gives 200
    assert chat[:21] == ["405"] * 21 and chat[21:] == ["429"] * 4, chat      # 1 + burst 20 pass, then 429
    assert rest and "429" not in rest and len(rest) == 55, rest               # other DE paths, GET /chat and a look-alike path are never counted


# ---- OWASP-1211 OWC1-02 / OWC1-13 -------------------------------------------------------------------------------------------------------------
def test_owc1_02_login_key_trusts_the_header_only_from_a_proxy_peer():
    http = block(REF_CONF.read_text(), "http {")
    assert re.search(r"geo \$remote_addr \$oe_trusted_proxy \{\s+default 0;", http)
    assert 'map "$oe_trusted_proxy:$http_cf_connecting_ip" $oe_login_ip {' in http
    m = block(http, 'map "$oe_trusted_proxy:$http_cf_connecting_ip"')
    assert "default $binary_remote_addr;" in m and '"~^1:.+" $http_cf_connecting_ip;' in m
    assert "map $http_cf_connecting_ip $oe_login_ip" not in http                          # the old, spoofable key is gone


def _model_key(peer_is_proxy, header, peer="203.0.113.9"):
    """The generated map in python: header only when the peer is trusted and the header is non-empty, else the socket peer."""
    return header if (peer_is_proxy and header) else peer


def test_owc1_02_rotating_header_from_untrusted_peer_gets_one_bucket():
    keys = {_model_key(False, "198.51.100.%d" % i) for i in range(50)}
    assert keys == {"203.0.113.9"}
    assert _model_key(True, "198.51.100.7") == "198.51.100.7" and _model_key(True, "") == "203.0.113.9"


def test_owc1_02_old_deployed_conf_is_upgraded_in_place(tmp_path):
    cur = REF_CONF.read_text()
    old_zone = (
        "    # [nginx-stable:login-limit begin] RT-EXT-F1 (old)\n    map $http_cf_connecting_ip $oe_login_ip {\n        default $http_cf_connecting_ip;\n        \"\"      $binary_remote_addr;\n    }\n"
        "    map \"$request_method:$uri\" $oe_login_limit_key {\n        default \"\";\n        \"~^POST:/api/OpenELIS-Global/ValidateLogin$\" $oe_login_ip;\n    }\n"
        "    limit_req_zone $oe_login_limit_key zone=oe_login:10m rate=12r/m;\n    limit_req_status 429;\n    # [nginx-stable:login-limit end]\n")
    old = re.sub(r"^[ \t]*# \[nginx-stable:login-limit begin\].*?^[ \t]*# \[nginx-stable:login-limit end\][ \t]*\n", lambda m: old_zone, cur, count=1, flags=re.M | re.S)
    old = re.sub(r"^[ \t]*ssl_ciphers .*\n[ \t]*ssl_prefer_server_ciphers .*\n", "", old, flags=re.M)
    assert "oe_trusted_proxy" not in old and "ssl_ciphers" not in old
    up = ns.conf(old)
    assert "oe_trusted_proxy" in up and up.count("ssl_ciphers ECDHE+AESGCM") == cur.count("ssl_ciphers ECDHE+AESGCM") and ns.conf(up) == up
    assert ns.check(str(_w(tmp_path, up))) == []


def _w(d, text):
    p = d / "up.conf"
    p.write_text(text)
    return p


def test_owc1_13_explicit_aead_forward_secrecy_ciphers():
    t = REF_CONF.read_text()
    live = "\n".join(l.split("#", 1)[0] for l in t.splitlines())
    assert live.count("ssl_ciphers ECDHE+AESGCM:ECDHE+CHACHA20;") == live.count("ssl_protocols") >= 1
    assert "ssl_prefer_server_ciphers off;" in live
    assert not re.search(r"ssl_ciphers[^;]*(CBC|SHA1?\b|RSA|3DES|RC4|NULL|aNULL|MD5)", live)
    assert ns.check(str(REF_CONF)) == []


def test_owc1_13_check_flags_missing_ciphers(tmp_path):
    p = tmp_path / "x.conf"
    p.write_text(REF_CONF.read_text().replace("ssl_ciphers", "# ssl_ciphers"))
    assert any("ssl_ciphers" in b for b in ns.check(str(p)))


@pytest.mark.skipif(shutil.which("nginx") is None, reason="nginx binary not installed")
def test_owc1_02_real_nginx_accepts_the_generated_geo_map(tmp_path):
    http = block(REF_CONF.read_text(), "http {")
    zone = re.search(r"geo \$remote_addr.*?limit_req_status 429;", http, re.S).group(0)
    cfg = tmp_path / "n.conf"
    cfg.write_text("events {}\nhttp {\n" + zone + "\n server { listen 127.0.0.1:0; location / { return 200; } }\n}\n")
    r = subprocess.run(["nginx", "-t", "-c", str(cfg), "-p", str(tmp_path)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


# OWC2-07: GET /session answers the CSRF token -> Cache-Control: no-store, with the same ACL gate and security headers as /api/
def test_session_location_is_no_store_with_acl_gate_and_security_headers():
    conf = REF_CONF.read_text()
    b = block(conf, "location = /api/OpenELIS-Global/session {")
    d = live(b)
    assert any('add_header Cache-Control "no-store" always;' in l for l in d)
    assert any("proxy_hide_header Cache-Control;" in l for l in d)                    # OE's own `private` must not be sent next to it
    assert any("include /etc/nginx/acl/auth_request.inc;" in l for l in d)           # superseded / disabled / idle sessions are still decided by the gateway
    assert any("include /etc/nginx/acl/security_headers.inc;" in l for l in d)       # add_header here resets the inherited security headers
    assert any(re.match(r"\s*proxy_pass\s+https://oe\.openelis\.org:8443;", l) for l in d)   # no URI part: the original URI is passed on unchanged
    assert any("proxy_cookie_flags ~ samesite=lax;" in l for l in d)
    assert ns.session_nostore(conf) == conf and ns.check(str(REF_CONF)) == []        # idempotent


def test_patch_nginx_gates_the_session_location_too(tmp_path):
    src = LEGACY_IN.read_text()
    f = tmp_path / "n.conf"; f.write_text(ns.conf(src).replace("# ACL-BEGIN", "# X-BEGIN"))
    f.write_text(re.sub(r"[ \t]*# X-BEGIN.*?# ACL-END\n", "", f.read_text(), flags=re.S))
    r = subprocess.run([sys.executable, str(ROOT / "deploy" / "access-control" / "scripts" / "patch_nginx.py"), "apply", str(f)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    out = f.read_text()
    assert "auth_request.inc" in block(out, "location = /api/OpenELIS-Global/session {")


# OWC3-03 (supersedes OWC2-02 default): CF-Connecting-IP is believed only from peers named in NGX_TRUSTED_PROXIES / DE_TRUSTED_PROXY_CIDRS; unset = nobody; whole private ranges refused
def _gen(tmp_path, **env):
    out = tmp_path / "o.conf"
    r = subprocess.run([sys.executable, str(TOOL), "conf", str(LEGACY_IN), str(out)], capture_output=True, text=True, env={"PATH": "/usr/bin:/bin", **env})
    return r, out


def test_trusted_proxy_list_is_configurable_and_validated(tmp_path):
    r, out = _gen(tmp_path, NGX_TRUSTED_PROXIES="172.20.9.50, 2001:db8::/32")
    assert r.returncode == 0, r.stderr
    geo = block(out.read_text(), "geo $remote_addr $oe_trusted_proxy {")
    assert "172.20.9.50 1;" in geo and "2001:db8::/32 1;" in geo and "10.0.0.0/8" not in geo and "default 0;" in geo
    for bad in ("1.1.1.1; } server {", "$remote_addr", "evil"):
        r, _ = _gen(tmp_path, NGX_TRUSTED_PROXIES=bad)
        assert r.returncode != 0 and "STOP" in (r.stderr + r.stdout), bad


def test_default_trusts_nobody_and_reference_matches(tmp_path):
    for env in ({}, {"NGX_TRUSTED_PROXIES": ""}):
        r, out = _gen(tmp_path, **env)
        assert r.returncode == 0, r.stderr
        geo = block(out.read_text(), "geo $remote_addr $oe_trusted_proxy {")
        assert " 1;" not in geo and "default 0;" in geo                 # no private range, no loopback: the header is never believed
    ref = block(REF_CONF.read_text(), "geo $remote_addr $oe_trusted_proxy {")
    assert " 1;" not in ref and "10.0.0.0/8" not in ref and "172.16.0.0/12" not in ref and "192.168.0.0/16" not in ref


def test_de_trusted_proxy_cidrs_alias_and_broad_ranges_refused(tmp_path):
    r, out = _gen(tmp_path, DE_TRUSTED_PROXY_CIDRS="172.20.9.50")
    assert r.returncode == 0 and "172.20.9.50 1;" in block(out.read_text(), "geo $remote_addr $oe_trusted_proxy {")
    for broad in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "0.0.0.0/0", "127.0.0.0/8", "fc00::/7", "172.20.9.50,10.0.0.0/8"):
        r, _ = _gen(tmp_path, NGX_TRUSTED_PROXIES=broad)
        assert r.returncode != 0 and "STOP" in (r.stderr + r.stdout), broad


def test_mac_and_trial_deploy_examples_name_the_tunnel_peer():
    root = NS.parents[2]
    mac = (root / "deploy" / "trial-macmini" / "compose.mac.yml").read_text()
    assert "ipv4_address: 172.20.9.50" in mac and "NGX_TRUSTED_PROXIES=172.20.9.50" in mac
    readme = (root / "deploy" / "trial-macmini" / "README.md").read_text() + (root / "deploy" / "trial-full" / "README.md").read_text()
    assert "NGX_TRUSTED_PROXIES" in readme and "cloudflared" in readme and "front-proxy" in readme
