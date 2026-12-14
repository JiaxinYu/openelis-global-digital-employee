"""mg_gateway_v1.py against a localhost mock oMLX (bind 127.0.0.1; no tailnet IP needed).  Synthetic prompts only."""
import http.client
import json
import os
import subprocess
import sys
import threading
import time

import pytest

from conftest import GW_PY, MODEL, free_port, start_gateway, write

KEY = "0123456789abcdef" * 4      # synthetic test key


@pytest.fixture
def keyfile(tmp_path):
    p = str(tmp_path / "gw.key")
    write(p, KEY + "\n", 0o600)
    return p


@pytest.fixture
def gw(keyfile, omlx, tmp_path):
    procs = []

    def _start(*extra):
        p, url = start_gateway(keyfile, omlx.url, extra=extra, log_file=str(tmp_path / "gw.log"))
        procs.append(p)
        return url

    yield _start
    for p in procs:
        p.terminate()
        p.wait(10)


def call(url, method, path, key=KEY, body=None, raw=None, headers=None, timeout=30):
    host, port = url.split("//")[1].split(":")
    c = http.client.HTTPConnection(host, int(port), timeout=timeout)
    h = dict(headers or {})
    if key is not None:
        h["Authorization"] = "Bearer " + key
    data = raw
    if body is not None:
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    try:
        c.request(method, path, body=data, headers=h)
        r = c.getresponse()
        return r.status, r.read(), {k.lower(): v for k, v in r.getheaders()}
    finally:
        c.close()


def chat_body(**kw):
    b = {"model": MODEL, "messages": [{"role": "user", "content": "ping"}], "max_tokens": 8}
    b.update(kw)
    return b


def test_auth_ok_and_401_without_leak(gw):
    url = gw()
    s, b, h = call(url, "GET", "/v1/models", key=None)
    assert s == 401 and json.loads(b) == {"error": {"code": "unauthorized"}}
    s, b, _ = call(url, "GET", "/v1/models", key="f" * 64)
    assert s == 401 and KEY.encode() not in b
    s, b, _ = call(url, "GET", "/v1/models", key=None, headers={"Authorization": "Basic " + KEY})
    assert s == 401
    s, b, _ = call(url, "GET", "/v1/models", key=KEY[:-1])
    assert s == 401
    s, b, h = call(url, "GET", "/v1/models")
    assert s == 200
    assert "python" not in h.get("server", "").lower()


def test_models_only_configured_model_without_details(gw):
    s, b, _ = call(gw(), "GET", "/v1/models")
    j = json.loads(b)
    assert [m["id"] for m in j["data"]] == [MODEL]
    assert "memory_gb" not in b.decode()


def test_only_allowed_paths(gw):
    url = gw()
    assert call(url, "GET", "/admin")[0] == 404
    assert call(url, "GET", "/v1/completions")[0] == 404
    assert call(url, "GET", "/admin", key=None)[0] == 401          # unauthenticated: nothing about routes
    assert call(url, "GET", "/v1/chat/completions")[0] == 405
    assert call(url, "POST", "/v1/models", body={})[0] == 405
    assert call(url, "DELETE", "/v1/models")[0] == 405
    assert call(url, "GET", "/health-lite")[0] == 200


def test_health_lite(gw, omlx):
    url = gw()
    s, b, _ = call(url, "GET", "/health-lite")
    assert s == 200 and json.loads(b) == {"ok": True, "upstream": True}


def test_health_lite_upstream_down(keyfile, tmp_path):
    p, url = start_gateway(keyfile, "http://127.0.0.1:%d" % free_port())
    try:
        s, b, _ = call(url, "GET", "/health-lite")
        assert s == 200 and json.loads(b) == {"ok": True, "upstream": False}
        assert call(url, "POST", "/v1/chat/completions", body=chat_body())[0] == 502
        assert call(url, "GET", "/v1/models")[0] == 502
    finally:
        p.terminate()
        p.wait(10)


def test_max_tokens_clamp_and_model_forced(gw, omlx):
    url = gw()
    assert call(url, "POST", "/v1/chat/completions", body=chat_body(max_tokens=5000, model="other-model-x"))[0] == 200
    assert omlx.bodies[-1]["max_tokens"] == 1024 and omlx.bodies[-1]["model"] == MODEL
    call(url, "POST", "/v1/chat/completions", body=chat_body(max_tokens=100))
    assert omlx.bodies[-1]["max_tokens"] == 100
    b = chat_body()
    del b["max_tokens"]
    del b["model"]
    call(url, "POST", "/v1/chat/completions", body=b)
    assert omlx.bodies[-1]["max_tokens"] == 1024 and omlx.bodies[-1]["model"] == MODEL
    call(url, "POST", "/v1/chat/completions", body=chat_body(max_tokens="9999", max_completion_tokens=99999))
    assert omlx.bodies[-1]["max_tokens"] == 1024 and omlx.bodies[-1]["max_completion_tokens"] == 1024
    call(url, "POST", "/v1/chat/completions", body=chat_body(max_tokens=0))
    assert omlx.bodies[-1]["max_tokens"] == 1024


def test_body_cap_and_bad_bodies(gw, omlx):
    url = gw()
    big = chat_body(messages=[{"role": "user", "content": "x" * (260 * 1024)}])
    try:
        s = call(url, "POST", "/v1/chat/completions", body=big)[0]
    except (BrokenPipeError, ConnectionResetError):
        s = 413      # the gateway may close before the client finished sending
    assert s == 413
    assert call(url, "POST", "/v1/chat/completions", raw=b"{not json", headers={"Content-Type": "application/json"})[0] == 400
    assert call(url, "POST", "/v1/chat/completions", body=[1, 2])[0] == 400
    assert call(url, "POST", "/v1/chat/completions", body={"no": "messages"})[0] == 400
    assert len(omlx.bodies) == 0


def test_stream_passthrough(gw, omlx):
    omlx.stream_chunks = [b'data: {"x":1}\n\n', b'data: {"x":2}\n\n', b"data: [DONE]\n\n"]
    s, b, h = call(gw(), "POST", "/v1/chat/completions", body=chat_body(stream=True))
    assert s == 200 and h["content-type"].startswith("text/event-stream")
    assert b.count(b"data:") == 3 and b.endswith(b"[DONE]\n\n")


def _parallel(url, n, stagger=0.15):
    res = [None] * n

    def one(i):
        res[i] = call(url, "POST", "/v1/chat/completions", body=chat_body(), timeout=60)

    th = []
    for i in range(n):
        t = threading.Thread(target=one, args=(i,))
        t.start()
        th.append(t)
        time.sleep(stagger)
    for t in th:
        t.join()
    return res


def test_queue_one_inflight_three_waiting_fifth_busy(gw, omlx):
    omlx.delay = 1.0
    url = gw("--queue-wait", "10")
    t0 = time.time()
    res = _parallel(url, 5)
    codes = sorted(r[0] for r in res)
    assert codes == [200, 200, 200, 200, 429], codes
    busy = [r for r in res if r[0] == 429][0]
    assert json.loads(busy[1]) == {"error": {"code": "busy"}}
    assert omlx.max_inflight == 1
    assert time.time() - t0 >= 3.5      # served one after the other


def test_queue_wait_timeout_gives_429(gw, omlx):
    omlx.delay = 2.5
    url = gw("--queue-wait", "0.5")
    res = _parallel(url, 2, stagger=0.2)
    assert sorted(r[0] for r in res) == [200, 429]


def test_upstream_timeout_504(gw, omlx):
    omlx.delay = 3.0
    url = gw("--upstream-timeout", "1")
    t0 = time.time()
    s, b, _ = call(url, "POST", "/v1/chat/completions", body=chat_body())
    assert s == 504 and json.loads(b) == {"error": {"code": "upstream_timeout"}}
    assert time.time() - t0 < 2.8
    omlx.delay = 0
    time.sleep(2.5)      # the slow upstream reply finishes; the slot is free again
    assert call(url, "POST", "/v1/chat/completions", body=chat_body())[0] == 200


def test_log_one_line_per_request_no_secrets_no_bodies(gw, tmp_path):
    url = gw()
    marker = "SYNTHETIC-PROMPT-MARKER-7731"
    call(url, "GET", "/v1/models", key=None)
    call(url, "GET", "/v1/models")
    call(url, "POST", "/v1/chat/completions", body=chat_body(messages=[{"role": "user", "content": marker}]))
    call(url, "GET", "/secret-path?token=%s" % KEY)
    time.sleep(0.2)
    log = open(str(tmp_path / "gw.log")).read()
    lines = [l for l in log.splitlines() if l]
    assert len(lines) == 4
    for bad in (KEY, "Bearer", marker, "Authorization", "pong", "token=", "secret-path"):
        assert bad not in log
    assert "status=401" in lines[0] and "status=200" in lines[1] and "/v1/chat/completions" in lines[2] and " other " in lines[3]
    assert all("ms=" in l and "in=" in l and "out=" in l for l in lines)


@pytest.mark.parametrize("ip", ["0.0.0.0", "::", "192.168.1.20", "10.1.2.3", "172.16.0.9", "8.8.8.8"])
def test_refuses_non_tailnet_bind(keyfile, ip):
    p = subprocess.run([sys.executable, GW_PY, "--bind", ip, "--port", str(free_port()), "--key-file", keyfile], capture_output=True, text=True, timeout=20)
    assert p.returncode == 2 and "refusing to bind" in p.stderr


def test_refuses_open_key_file(tmp_path, omlx):
    kf = str(tmp_path / "k")
    write(kf, KEY, 0o644)
    p = subprocess.run([sys.executable, GW_PY, "--bind", "127.0.0.1", "--port", str(free_port()), "--key-file", kf, "--upstream", omlx.url], capture_output=True, text=True, timeout=20)
    assert p.returncode == 2 and "permissions" in p.stderr and KEY not in p.stderr


def test_refuses_non_local_upstream(keyfile):
    p = subprocess.run([sys.executable, GW_PY, "--bind", "127.0.0.1", "--port", str(free_port()), "--key-file", keyfile, "--upstream", "http://10.0.0.5:11711"], capture_output=True, text=True, timeout=20)
    assert p.returncode == 2 and "upstream" in p.stderr


def test_startup_banner_shows_fingerprint_not_key(keyfile, omlx):
    p, url = start_gateway(keyfile, omlx.url)
    p.terminate()
    out, err = p.communicate(timeout=10)
    import hashlib
    assert hashlib.sha256(KEY.encode()).hexdigest()[:8] in err and KEY not in err + out


def test_self_test_mode():
    p = subprocess.run([sys.executable, GW_PY, "--self-test"], capture_output=True, text=True, timeout=60)
    assert p.returncode == 0 and "SELF-TEST OK" in p.stdout, p.stdout + p.stderr


def test_fingerprint_mode(keyfile):
    import hashlib
    p = subprocess.run([sys.executable, GW_PY, "--fingerprint", "--key-file", keyfile], capture_output=True, text=True, timeout=20)
    assert p.stdout.strip() == hashlib.sha256(KEY.encode()).hexdigest()[:8]


def test_python39_syntax_compatible():
    """The 32GB Mac runs /usr/bin/python3 (3.9): parse with feature_version 3.7."""
    import ast
    ast.parse(open(GW_PY).read(), feature_version=(3, 7))
    ast.parse(open(os.path.join(os.path.dirname(GW_PY), "probe-caps_v1.py")).read(), feature_version=(3, 7))
    for f in ("mg_conn_v1.py", "mg_verify_v1.py", "result_v1.py"):
        ast.parse(open(os.path.join(os.path.dirname(GW_PY), "..", "trial-16gb_v1", "lib", f)).read(), feature_version=(3, 7))
