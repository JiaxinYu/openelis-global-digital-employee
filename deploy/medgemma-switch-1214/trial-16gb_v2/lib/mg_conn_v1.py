"""mg_conn_v1.py - medgemma-switch-1214 connectivity preflight.  Runs INSIDE a throw-away container of the already deployed DE image
(stdin script:  docker run --rm -i --network <DE network> -v <pkg>/secret/local_llm_key:/run/secrets/local_llm_key:ro --entrypoint python <image> - BASE_URL [KEY_PATH] [MODEL]).
stdlib only.  The key is read from the mounted file and NEVER printed; no reply body is printed.
Prints one line:  noauth=<code> models=<code> listed=<yes|no> chat=<code> models_ms=<n> chat_ms=<n>     exit 0 only when noauth=401, models=200, chat=200."""
import json
import sys
import time
import urllib.error
import urllib.request

base = sys.argv[1].rstrip("/")
kp = sys.argv[2] if len(sys.argv) > 2 else "/run/secrets/local_llm_key"
model = sys.argv[3] if len(sys.argv) > 3 else "medgemma-2-26B-A4B-it-4bit"
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))      # direct, like the DE api (no proxy from the image env)


def call(method, path, key, body=None, timeout=20):
    h = {"Accept": "application/json"}
    if key:
        h["Authorization"] = "Bearer " + key
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    t0 = time.time()
    try:
        r = OPENER.open(urllib.request.Request(base + path, data=data, headers=h, method=method), timeout=timeout)
        return r.status, r.read(), int((time.time() - t0) * 1000)
    except urllib.error.HTTPError as e:
        return e.code, b"", int((time.time() - t0) * 1000)
    except Exception as e:      # noqa: BLE001 - only the error TYPE is reported
        return "ERR:%s" % type(e).__name__, b"", int((time.time() - t0) * 1000)


try:
    with open(kp) as f:
        key = f.read().strip()
except OSError as e:
    print("noauth=- models=- listed=no chat=- models_ms=0 chat_ms=0 keyfile=ERR:%s" % type(e).__name__)
    sys.exit(1)
na, _, _ = call("GET", "/models", None, timeout=10)
ms, mb, mms = call("GET", "/models", key, timeout=10)
listed = "no"
try:
    listed = "yes" if any(m.get("id") == model for m in json.loads(mb.decode() or "{}").get("data", [])) else "no"
except (ValueError, AttributeError):
    pass
cs, cb, cms = ("-", b"", 0)
if ms == 200:
    cs, cb, cms = call("POST", "/chat/completions", key, {"model": model, "messages": [{"role": "user", "content": "ping"}], "max_tokens": 1, "temperature": 0}, timeout=90)
print("noauth=%s models=%s listed=%s chat=%s models_ms=%d chat_ms=%d" % (na, ms, listed, cs, mms, cms))
sys.exit(0 if (na == 401 and ms == 200 and cs == 200) else 1)
