"""Localhost stubs + small helpers for the local-knowledge-1214 tests (synthetic data only; 127.0.0.1 only).

StubOmlx : stand-in for oMLX (GET /v1/models, POST /v1/chat/completions, /v1/embeddings, /v1/rerank); records bodies and
           request headers; knobs: delay, status (forced HTTP status), raw_reply (bytes instead of JSON).
StubKb   : stand-in for the local KB service (POST /v1/kb/search, GET /v1/kb/meta), same knobs."""
import http.client
import json
import os
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
PKG = os.path.join(REPO, "deploy", "local-knowledge-1214")
GW_KB_PY = os.path.join(PKG, "gw-32gb-kb_v1", "mg_gateway_kb_v1.py")
VERIFY_SH = os.path.join(PKG, "verify-32gb_v1", "verify_omlx_kb_v1.sh")
VERIFY_HELPER = os.path.join(PKG, "verify-32gb_v1", "verify_omlx_kb_helper_v1.py")
CHAT_MODEL = "medgemma-2-26B-A4B-it-4bit"
EMBED_MODEL = "Qwen3-Embedding-0.6B-4bit-DWQ"
RERANK_MODEL = "Qwen3-Reranker-0.6B-4bit"
KEY = "0123456789abcdef" * 4      # synthetic test key
SECRET_MARKER = "STUB-UPSTREAM-SECRET-DETAIL-4471"


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def write(path, text, mode=None):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    with open(path, "w") as f:
        f.write(text)
    if mode is not None:
        os.chmod(path, mode)


def call(url, method, path, key=KEY, body=None, raw=None, headers=None, timeout=30):
    """-> (status, body bytes, headers lower-cased).  A gateway that closes early on a big body -> status 0."""
    host, port = url.split("//")[1].rsplit(":", 1)
    c = http.client.HTTPConnection(host, int(port), timeout=timeout)
    h = dict(headers or {})
    if key is not None:
        h["Authorization"] = "Bearer " + key
    data = raw
    if body is not None:
        data = json.dumps(body).encode()
    if data is not None:
        h.setdefault("Content-Type", "application/json")
    try:
        c.request(method, path, body=data, headers=h)
        r = c.getresponse()
        return r.status, r.read(), {k.lower(): v for k, v in r.getheaders()}
    except (BrokenPipeError, ConnectionResetError):
        return 0, b"", {}
    finally:
        c.close()


def ecode(b):
    try:
        return json.loads(b.decode())["error"]["code"]
    except (ValueError, KeyError, TypeError):
        return None


def start_gateway_kb(key_file, upstream, kb_upstream=None, extra=(), log_file=None, port=None):
    """mg_gateway_kb_v1.py as a subprocess (sys.executable) bound to 127.0.0.1.  -> (Popen, url)."""
    port = port or free_port()
    args = [sys.executable, GW_KB_PY, "--bind", "127.0.0.1", "--port", str(port), "--upstream", upstream, "--key-file", key_file]
    if kb_upstream:
        args += ["--kb-upstream", kb_upstream]
    args += list(extra)
    if log_file:
        args += ["--log-file", log_file]
    p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", port), 0.2).close()
            return p, "http://127.0.0.1:%d" % port
        except OSError:
            if p.poll() is not None:
                break
            time.sleep(0.05)
    p.kill()
    raise RuntimeError("gateway did not start: %s" % (p.stderr.read() if p.stderr else ""))


class _Server(ThreadingHTTPServer):
    daemon_threads = True


class _Stub(object):
    def __init__(self):
        self.delay = 0.0
        self.status = 200
        self.raw_reply = None
        self.bodies = []
        self.headers = []
        self.paths = []
        self.lock = threading.Lock()
        self.inflight = 0
        self.max_inflight = 0

    def start(self):
        self.httpd = _Server(("127.0.0.1", 0), self.handler())
        self.port = self.httpd.server_address[1]
        self.url = "http://127.0.0.1:%d" % self.port
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        return self

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def reply(self, path, body):      # overridden
        return {}

    def handler(self):
        stub = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def log_message(self, *a):
                pass

            def _send(self, code, b):
                try:
                    self.send_response(code)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(b)))
                    self.end_headers()
                    self.wfile.write(b)
                except (BrokenPipeError, ConnectionResetError):      # the gateway gave up (timeout test): expected
                    pass

            def _do(self, body):
                with stub.lock:
                    stub.paths.append((self.command, self.path))
                    stub.headers.append({k.lower(): v for k, v in self.headers.items()})
                    if body is not None:
                        stub.bodies.append(body)
                    stub.inflight += 1
                    stub.max_inflight = max(stub.max_inflight, stub.inflight)
                try:
                    time.sleep(stub.delay)
                    if stub.status != 200:
                        return self._send(stub.status, json.dumps({"detail": SECRET_MARKER}).encode())
                    if stub.raw_reply is not None:
                        return self._send(200, stub.raw_reply)
                    obj = stub.reply(self.path, body)
                    if obj is None:
                        return self._send(404, b'{"error":"nf"}')
                    return self._send(200, json.dumps(obj).encode())
                finally:
                    with stub.lock:
                        stub.inflight -= 1

            def do_GET(self):
                self._do(None)

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                self._do(json.loads(self.rfile.read(n).decode() or "{}"))

        return H


class StubOmlx(_Stub):
    def reply(self, path, body):
        if path == "/v1/models":
            return {"object": "list", "data": [{"id": CHAT_MODEL, "object": "model", "owned_by": "omlx", "memory_gb": 17.5},
                                               {"id": EMBED_MODEL, "object": "model"}]}
        if path == "/v1/chat/completions":
            return {"id": "c1", "object": "chat.completion", "model": body.get("model"),
                    "choices": [{"index": 0, "message": {"role": "assistant", "content": "pong"}, "finish_reason": "stop"}]}
        if path == "/v1/embeddings":
            inp = body.get("input")
            n = 1 if isinstance(inp, str) else len(inp or [])
            return {"object": "list", "model": body.get("model"),
                    "data": [{"object": "embedding", "index": i, "embedding": [0.25] * 16} for i in range(n)]}
        if path == "/v1/rerank":
            return {"model": body.get("model"),
                    "results": [{"index": i, "relevance_score": 1.0 / (i + 1)} for i in range(len(body.get("documents") or []))]}
        return None


class StubKb(_Stub):
    def reply(self, path, body):
        if path == "/v1/kb/meta":
            return {"status": "ok", "docs": [{"doc_id": "synthetic-doc", "editions": ["e1"]}], "counts": {"chunks": 3}}
        if path == "/v1/kb/search":
            return {"status": "ok", "results": [{"doc_id": "synthetic-doc", "score": 0.5, "text": "synthetic passage"}]}
        return None
