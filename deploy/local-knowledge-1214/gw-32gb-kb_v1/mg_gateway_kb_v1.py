#!/usr/bin/env python3
"""mg_gateway_kb_v1.py - local-knowledge-1214: the medgemma-switch-1214 gateway (mg_gateway_v1.py) plus OPT-IN
embeddings / rerank / local knowledge-base routes (32GB Mac mini).

stdlib only; Python 3.7+ (macOS /usr/bin/python3 = 3.9, oMLX's bundled CPython 3.11).  Never prints / logs a key,
a header or a body.

  serve      mg_gateway_kb_v1.py [--bind 100.80.13.64] [--port 11712] [--upstream http://127.0.0.1:11711]
                                [--key-file ~/astai-medgemma-gw/gw.key] [--model medgemma-2-26B-A4B-it-4bit]
                                [--enable-embeddings] [--enable-rerank] [--enable-kb] [--kb-upstream http://127.0.0.1:11713]
                                [--pid-file F] [--log-file F]
  smoke      mg_gateway_kb_v1.py --smoke --url http://100.80.13.64:11712 --key-file F [--chat] [--kb] [--embed] [--rerank]
  self-test  mg_gateway_kb_v1.py --self-test      in-process mock oMLX + mock KB + gateway on 127.0.0.1, temp key
  print      mg_gateway_kb_v1.py --fingerprint --key-file F                                  first 8 hex of sha256(key)

Unchanged from v1: GET /v1/models, POST /v1/chat/completions -> oMLX, GET /health-lite answered here.  Everything
needs "Authorization: Bearer <key>" (constant-time compare; 401 without detail).  Chat: body <= 256 KB, max_tokens
clamped to <= 1024, model forced, ONE request in flight, at most 3 waiting for <= 25 s, else 429 {"error":{"code":"busy"}};
upstream timeout 80 s -> 504.  Bind: tailnet 100.64.0.0/10 or loopback only.

NEW, each OFF unless its flag is given (off => 404 not_found exactly like an unknown path, and not a known log route):
  --enable-embeddings  POST /v1/embeddings -> oMLX /v1/embeddings     (model forced to --embed-model)
  --enable-rerank      POST /v1/rerank     -> oMLX /v1/rerank         (model forced to --rerank-model)
  --enable-kb          POST /v1/kb/search, GET /v1/kb/meta -> --kb-upstream (loopback KB service, default :11713)
These share a SEPARATE small "aux" gate (default 2 in flight, 4 waiting for <= 10 s, else 429 busy) and a shorter
upstream budget (--aux-timeout 15 s -> 504), so a KB query never waits behind an 80 s chat generation in this gateway.
oMLX itself may still serialise embedding / rerank work behind a running generation (UNVERIFIED).
Limits and error codes: see validate_embeddings / validate_rerank / validate_kb_search below and README_v1.md.
"""
import argparse
import hashlib
import hmac
import http.client
import ipaddress
import json
import os
import signal
import socket
import stat
import sys
import tempfile
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

VERSION = "mg-gateway kb_v1 (local-knowledge-1214)"
DEFAULT_MODEL = "medgemma-2-26B-A4B-it-4bit"
# Placeholders: the exact model ids oMLX reports for these are UNVERIFIED (check GET /v1/models on the 32GB Mac).
DEFAULT_EMBED_MODEL = "Qwen3-Embedding-0.6B-4bit-DWQ"
DEFAULT_RERANK_MODEL = "Qwen3-Reranker-0.6B-4bit"
DEFAULT_KB_UPSTREAM = "http://127.0.0.1:11713"
TAILNET = ipaddress.ip_network("100.64.0.0/10")
ROUTES = {"/v1/models": "GET", "/v1/chat/completions": "POST", "/health-lite": "GET"}      # always on (v1)
EMBED_ROUTES = {"/v1/embeddings": "POST"}
RERANK_ROUTES = {"/v1/rerank": "POST"}
KB_ROUTES = {"/v1/kb/search": "POST", "/v1/kb/meta": "GET"}

# ---- fixed limits of the new routes (characters = Python str length after JSON decoding)
EMBED_MAX_BODY = 512 * 1024
EMBED_MAX_ITEMS = 64
EMBED_MAX_CHARS = 8000
EMBED_MAX_DIMENSIONS = 8192
RERANK_MAX_BODY = 1024 * 1024
RERANK_MAX_QUERY = 2000
RERANK_MAX_DOCS = 50
RERANK_MAX_DOC_CHARS = 4000
KB_MAX_BODY = 16 * 1024
KB_MAX_QUERY = 300
KB_MAX_ID = 64
KB_MAX_TOP_K = 8
AUX_MAX_REPLY = 16 * 1024 * 1024      # an upstream reply larger than this -> 502 upstream_bad_reply


def bind_allowed(ip):
    """True only for a tailnet (CGNAT 100.64.0.0/10) or loopback address; never 0.0.0.0 / :: / LAN / public."""
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if a.is_unspecified:
        return False
    if a.version == 4 and a in TAILNET:
        return True
    return a.is_loopback


def loopback_http(url, what):
    """Parsed http://127.0.0.1|localhost|[::1]:<port> URL, else ValueError (upstreams stay on this Mac)."""
    u = urllib.parse.urlsplit(url)
    if u.scheme != "http" or u.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("%s must be http://127.0.0.1:<port> (it stays on localhost)" % what)
    return u


def read_key(path):
    """Key from a file that only its owner can read (mode 600 / 400).  Returns bytes; raises ValueError with a safe message."""
    st = os.stat(path)
    if not stat.S_ISREG(st.st_mode):
        raise ValueError("key file is not a regular file")
    if st.st_mode & 0o077:
        raise ValueError("key file permissions are too open (want 600)")
    with open(path, "rb") as f:
        k = f.read().strip()
    if len(k) < 32 or any(c in k for c in b" \t\r\n"):
        raise ValueError("key file content is not a single token of >= 32 characters")
    return k


def fingerprint(key):
    return hashlib.sha256(key).hexdigest()[:8]


class Gate(object):
    """`slots` requests in flight; at most max_queue callers waiting, each for at most wait_s seconds."""

    def __init__(self, max_queue, wait_s, slots=1):
        self.sem = threading.Semaphore(slots)
        self.lock = threading.Lock()
        self.waiting = 0
        self.max_queue = max_queue
        self.wait_s = wait_s

    def acquire(self):
        if self.sem.acquire(blocking=False):
            return True
        with self.lock:
            if self.waiting >= self.max_queue:
                return False
            self.waiting += 1
        try:
            return self.sem.acquire(timeout=self.wait_s)
        finally:
            with self.lock:
                self.waiting -= 1

    def release(self):
        self.sem.release()


# ---------------------------------------------------------------------- request validation (pure; raise BadRequest)
class BadRequest(Exception):
    def __init__(self, code):
        Exception.__init__(self, code)
        self.code = code


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _text(v, max_chars, bad, too_long):
    """A non-blank string of <= max_chars characters."""
    if not isinstance(v, str) or not v.strip():
        raise BadRequest(bad)
    if len(v) > max_chars:
        raise BadRequest(too_long)
    return v


def validate_embeddings(body, model):
    """{"input": str | [str, ...] (1..64 items, each 1..8000 chars), "encoding_format"?: "float", "dimensions"?: int 1..8192}
    -> the upstream body {model, input, encoding_format?, dimensions?}; every other field is dropped."""
    inp = body.get("input")
    if isinstance(inp, str):
        _text(inp, EMBED_MAX_CHARS, "bad_input", "input_too_long")
    elif isinstance(inp, list):
        if not inp:
            raise BadRequest("bad_input")
        if len(inp) > EMBED_MAX_ITEMS:
            raise BadRequest("too_many_inputs")
        for x in inp:
            _text(x, EMBED_MAX_CHARS, "bad_input", "input_too_long")
    else:
        raise BadRequest("bad_input")
    out = {"model": model, "input": inp}
    ef = body.get("encoding_format")
    if ef is not None:
        if ef != "float":
            raise BadRequest("bad_encoding_format")
        out["encoding_format"] = "float"
    dims = body.get("dimensions")
    if dims is not None:
        if not _is_int(dims) or dims < 1 or dims > EMBED_MAX_DIMENSIONS:
            raise BadRequest("bad_dimensions")
        out["dimensions"] = dims
    return out


def validate_rerank(body, model):
    """{"query": str 1..2000, "documents": [str | {"text": str}] 1..50 items each 1..4000 chars, "top_n"?: int 1..50}
    -> {model, query, documents: [str], top_n?}; every other field is dropped."""
    q = _text(body.get("query"), RERANK_MAX_QUERY, "bad_query", "query_too_long")
    docs = body.get("documents")
    if not isinstance(docs, list) or not docs:
        raise BadRequest("bad_documents")
    if len(docs) > RERANK_MAX_DOCS:
        raise BadRequest("too_many_documents")
    norm = []
    for d in docs:
        if isinstance(d, dict):
            d = d.get("text")
        norm.append(_text(d, RERANK_MAX_DOC_CHARS, "bad_documents", "document_too_long"))
    out = {"model": model, "query": q, "documents": norm}
    tn = body.get("top_n")
    if tn is not None:
        if not _is_int(tn) or tn < 1 or tn > RERANK_MAX_DOCS:
            raise BadRequest("bad_top_n")
        out["top_n"] = tn
    return out


def validate_kb_search(body):
    """{"query": str 1..300, "doc_id"?: str 1..64, "edition"?: str 1..64, "top_k"?: int 1..8} -> the same keys only."""
    out = {"query": _text(body.get("query"), KB_MAX_QUERY, "bad_query", "query_too_long")}
    for k in ("doc_id", "edition"):
        v = body.get(k)
        if v is not None:
            if not isinstance(v, str) or not v.strip() or len(v) > KB_MAX_ID:
                raise BadRequest("bad_" + k)
            out[k] = v
    tk = body.get("top_k")
    if tk is not None:
        if not _is_int(tk) or tk < 1 or tk > KB_MAX_TOP_K:
            raise BadRequest("bad_top_k")
        out["top_k"] = tk
    return out


# ---------------------------------------------------------------------- upstream exchange for the aux routes
class UpTimeout(Exception):
    pass


class UpUnavailable(Exception):
    pass


class UpTooLarge(Exception):
    pass


def aux_exchange(u, method, path, body, timeout, key, max_reply):
    """One request to a loopback upstream with a TOTAL budget of `timeout` s (a watchdog shuts the socket down at the
    deadline).  -> (status, reply bytes).  Raises UpTimeout / UpUnavailable / UpTooLarge."""
    fired = []
    c = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=timeout)
    h = {"Accept": "application/json"}
    if body is not None:
        h["Content-Type"] = "application/json"
    if key:
        h["Authorization"] = "Bearer " + key
    dup = None
    timer = None
    try:
        try:
            c.connect()
            dup = c.sock.dup()

            def kill():
                fired.append(1)
                try:
                    dup.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            timer = threading.Timer(timeout, kill)
            timer.daemon = True
            timer.start()
            c.request(method, u.path.rstrip("/") + path, body=body, headers=h)
            r = c.getresponse()
            chunks = []
            n = 0
            while True:
                b = r.read(65536)
                if not b:
                    break
                n += len(b)
                if n > max_reply:
                    raise UpTooLarge()
                chunks.append(b)
        except socket.timeout:
            raise UpTimeout()
        except (http.client.HTTPException, OSError):
            if fired:
                raise UpTimeout()
            raise UpUnavailable()
        if fired:
            raise UpTimeout()
        return r.status, b"".join(chunks)
    finally:
        if timer is not None:
            timer.cancel()
        if dup is not None:
            dup.close()
        c.close()


class Cfg(object):
    pass


CFG = Cfg()
CFG.routes = dict(ROUTES)
CFG.log_fh = None
LOG_LOCK = threading.Lock()


def log_line(peer, method, path, status, ms, bin_, bout):
    line = "%s peer=%s %s %s status=%s ms=%d in=%d out=%d\n" % (
        time.strftime("%Y-%m-%dT%H:%M:%S%z"), peer, method, path, status, ms, bin_, bout)
    with LOG_LOCK:
        if CFG.log_fh is not None:
            CFG.log_fh.write(line)
            CFG.log_fh.flush()


def safe_path(raw):
    """What is logged as the path: an ENABLED route, or 'other' (never a query string, never user text)."""
    p = urllib.parse.urlsplit(raw).path
    return p if p in CFG.routes else "other"


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"      # the body of a streamed reply ends when the connection closes
    server_version = "gw"
    sys_version = ""

    def version_string(self):
        return "gw"

    def log_message(self, *a):      # the default access log prints the request line: replaced by log_line
        pass

    # ------------------------------------------------------------------ helpers
    def _send_json(self, code, obj, extra=None):
        b = json.dumps(obj, separators=(",", ":")).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(b)
        self._out += len(b)
        self._status = code

    def _err(self, code, ecode, extra=None):
        self._send_json(code, {"error": {"code": ecode}}, extra)

    def _authorized(self):
        got = (self.headers.get("Authorization") or "").encode("latin-1", "replace")
        want = b"Bearer " + CFG.key
        return hmac.compare_digest(got, want)

    def _upstream(self, method, path, body, timeout):
        """-> (status, headers(dict lower), HTTPResponse, conn).  Raises socket.timeout / OSError."""
        u = CFG.upstream
        conn = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=timeout)
        h = {"Accept": "application/json"}
        if body is not None:
            h["Content-Type"] = "application/json"
        if CFG.upstream_key:
            h["Authorization"] = "Bearer " + CFG.upstream_key
        conn.request(method, (u.path.rstrip("/") + path), body=body, headers=h)
        conn.keep_sock = conn.sock      # getresponse() drops conn.sock for a closing (HTTP/1.0) reply; the reply still reads from it
        r = conn.getresponse()
        return r, conn

    def _read_json_object(self, limit):
        """-> (True, dict) or (False, None) after an error reply (411 / 400 / 413 / 400 bad_json / 400 bad_request)."""
        te = (self.headers.get("Transfer-Encoding") or "").lower()
        cl = self.headers.get("Content-Length")
        if te or cl is None:
            self._err(411, "length_required")
            return False, None
        try:
            n = int(cl)
        except ValueError:
            self._err(400, "bad_request")
            return False, None
        if n < 0:
            self._err(400, "bad_request")
            return False, None
        if n > limit:
            self._err(413, "body_too_large", {"Connection": "close"})
            return False, None
        raw = self.rfile.read(n)
        self._in = len(raw)
        try:
            body = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError, RecursionError):
            self._err(400, "bad_json")
            return False, None
        if not isinstance(body, dict):
            self._err(400, "bad_request")
            return False, None
        return True, body

    # ------------------------------------------------------------------ dispatch
    def _handle(self):
        self._t0 = time.time()
        self._out = 0
        self._in = 0
        self._status = 0
        path = urllib.parse.urlsplit(self.path).path
        try:
            if not self._authorized():
                return self._err(401, "unauthorized", {"WWW-Authenticate": "Bearer"})
            if path not in CFG.routes:
                return self._err(404, "not_found")
            if CFG.routes[path] != self.command:
                return self._err(405, "method_not_allowed", {"Allow": CFG.routes[path]})
            if path == "/health-lite":
                return self._health()
            if path == "/v1/models":
                return self._models()
            if path == "/v1/chat/completions":
                return self._chat()
            if path == "/v1/embeddings":
                return self._embeddings()
            if path == "/v1/rerank":
                return self._rerank()
            if path == "/v1/kb/search":
                return self._kb_search()
            if path == "/v1/kb/meta":
                return self._aux("kb", "GET", "/v1/kb/meta", None)
            return self._err(404, "not_found")
        except (BrokenPipeError, ConnectionResetError):
            self._status = self._status or 499
        finally:
            log_line(self.client_address[0], self.command, safe_path(self.path), self._status,
                     int((time.time() - self._t0) * 1000), self._in, self._out)

    def do_GET(self):
        self._handle()

    def do_POST(self):
        self._handle()

    def do_PUT(self):
        self._handle()

    def do_DELETE(self):
        self._handle()

    def do_PATCH(self):
        self._handle()

    def do_HEAD(self):
        self._handle()

    def do_OPTIONS(self):
        self._handle()

    # ------------------------------------------------------------------ v1 routes (unchanged)
    def _health(self):
        up = False
        try:
            r, c = self._upstream("GET", "/v1/models", None, 3)
            r.read()
            c.close()
            up = r.status == 200
        except Exception:      # noqa: BLE001 - reachability only
            up = False
        out = {"ok": True, "upstream": up}
        if CFG.enable_kb:      # only when the KB routes are enabled: KB service reachable (bool only)
            kb = False
            try:
                st, _ = aux_exchange(CFG.kb_upstream, "GET", "/v1/kb/meta", None, 3, None, AUX_MAX_REPLY)
                kb = st == 200
            except Exception:      # noqa: BLE001 - reachability only
                kb = False
            out["kb"] = kb
        self._send_json(200, out)

    def _models(self):
        try:
            r, c = self._upstream("GET", "/v1/models", None, 10)
            raw = r.read()
            c.close()
        except socket.timeout:
            return self._err(504, "upstream_timeout")
        except OSError:
            return self._err(502, "upstream_unavailable")
        if r.status != 200:
            return self._err(502, "upstream_error")
        try:      # only the configured model is listed, with id / object / owned_by only
            j = json.loads(raw.decode("utf-8"))
            data = [{"id": m.get("id"), "object": m.get("object", "model"), "owned_by": m.get("owned_by", "local")}
                    for m in j.get("data", []) if isinstance(m, dict) and m.get("id") == CFG.model]
            return self._send_json(200, {"object": "list", "data": data})
        except (ValueError, AttributeError):
            return self._err(502, "upstream_error")

    def _chat(self):
        te = (self.headers.get("Transfer-Encoding") or "").lower()
        cl = self.headers.get("Content-Length")
        if te or cl is None:
            return self._err(411, "length_required")
        try:
            n = int(cl)
        except ValueError:
            return self._err(400, "bad_request")
        if n < 0:
            return self._err(400, "bad_request")
        if n > CFG.max_body:
            return self._err(413, "body_too_large", {"Connection": "close"})
        raw = self.rfile.read(n)
        self._in = len(raw)
        try:
            body = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return self._err(400, "bad_json")
        if not isinstance(body, dict) or not isinstance(body.get("messages"), list):
            return self._err(400, "bad_request")
        body["model"] = CFG.model      # any other model id is dropped
        for k in ("max_tokens", "max_completion_tokens"):
            if k in body:
                v = body[k]
                if not isinstance(v, int) or isinstance(v, bool) or v < 1 or v > CFG.max_tokens:
                    body[k] = CFG.max_tokens
        if "max_tokens" not in body and "max_completion_tokens" not in body:
            body["max_tokens"] = CFG.max_tokens
        out = json.dumps(body).encode()
        if not CFG.gate.acquire():
            return self._err(429, "busy", {"Retry-After": "5"})
        try:
            return self._relay_chat(out)
        finally:
            CFG.gate.release()

    def _relay_chat(self, out):
        """Total budget CFG.upstream_timeout for the whole upstream exchange (connect + generation + body): a watchdog
        shuts the upstream socket down at the deadline, so a slow or stalled oMLX gives 504 (or a cut stream)."""
        fired = []
        u = CFG.upstream
        c = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=CFG.upstream_timeout)
        h = {"Accept": "application/json", "Content-Type": "application/json"}
        if CFG.upstream_key:
            h["Authorization"] = "Bearer " + CFG.upstream_key
        dup = None
        timer = None
        try:
            try:
                c.connect()
                dup = c.sock.dup()      # the reply keeps reading from the same connection even after http.client drops conn.sock

                def kill():
                    fired.append(1)
                    try:
                        dup.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
                timer = threading.Timer(CFG.upstream_timeout, kill)
                timer.daemon = True
                timer.start()
                c.request("POST", u.path.rstrip("/") + "/v1/chat/completions", body=out, headers=h)
                r = c.getresponse()
            except (socket.timeout, http.client.HTTPException, OSError) as e:
                if fired or isinstance(e, socket.timeout):
                    return self._err(504, "upstream_timeout")
                return self._err(502, "upstream_unavailable")
            ctype = r.getheader("Content-Type") or "application/json"
            if not ctype.startswith("text/event-stream"):
                chunks = []
                try:
                    while True:
                        b = r.read1(65536) if hasattr(r, "read1") else r.read(65536)
                        if not b:
                            break
                        chunks.append(b)
                except (socket.timeout, http.client.HTTPException, OSError):
                    return self._err(504, "upstream_timeout")
                if fired:
                    return self._err(504, "upstream_timeout")
                data = b"".join(chunks)
                self.send_response(r.status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)
                self._out += len(data)
                self._status = r.status
                return None
            # streamed reply (stream=true): relayed as it arrives, ends with the connection (cut at the budget)
            self.send_response(r.status)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self._status = r.status
            try:
                while True:
                    b = r.read1(65536) if hasattr(r, "read1") else r.read(65536)
                    if not b:
                        break
                    self.wfile.write(b)
                    self.wfile.flush()
                    self._out += len(b)
            except (socket.timeout, http.client.HTTPException, OSError):
                pass
            return None
        finally:
            if timer is not None:
                timer.cancel()
            if dup is not None:
                dup.close()
            c.close()

    # ------------------------------------------------------------------ new (opt-in) routes
    def _validated(self, limit, fn):
        ok, body = self._read_json_object(limit)
        if not ok:
            return None
        try:
            return json.dumps(fn(body)).encode()
        except BadRequest as e:
            self._err(400, e.code)
            return None

    def _embeddings(self):
        out = self._validated(EMBED_MAX_BODY, lambda b: validate_embeddings(b, CFG.embed_model))
        if out is not None:
            self._aux("omlx", "POST", "/v1/embeddings", out)

    def _rerank(self):
        out = self._validated(RERANK_MAX_BODY, lambda b: validate_rerank(b, CFG.rerank_model))
        if out is not None:
            self._aux("omlx", "POST", "/v1/rerank", out)

    def _kb_search(self):
        out = self._validated(KB_MAX_BODY, validate_kb_search)
        if out is not None:
            self._aux("kb", "POST", "/v1/kb/search", out)

    def _aux(self, which, method, path, payload):
        """Aux gate -> upstream (total budget CFG.aux_timeout) -> relay.  200: the JSON reply re-serialised (non-JSON -> 502);
        4xx: same status with {"error":{"code":"upstream_error"}} (401/407 -> 502, never mistaken for our own 401);
        anything else -> 502.  The upstream's error body is never relayed."""
        if not CFG.aux_gate.acquire():
            return self._err(429, "busy", {"Retry-After": "2"})
        try:
            if which == "kb":
                u, key = CFG.kb_upstream, None      # the oMLX key (if any) is never sent to the KB service
            else:
                u, key = CFG.upstream, CFG.upstream_key
            try:
                status, data = aux_exchange(u, method, path, payload, CFG.aux_timeout, key, AUX_MAX_REPLY)
            except UpTimeout:
                return self._err(504, "upstream_timeout")
            except UpTooLarge:
                return self._err(502, "upstream_bad_reply")
            except UpUnavailable:
                return self._err(502, "upstream_unavailable")
        finally:
            CFG.aux_gate.release()
        if status == 200:
            try:
                obj = json.loads(data.decode("utf-8"))
            except (ValueError, UnicodeDecodeError, RecursionError):
                return self._err(502, "upstream_bad_reply")
            return self._send_json(200, obj)
        if 400 <= status < 500 and status not in (401, 407):
            return self._err(status, "upstream_error")
        return self._err(502, "upstream_error")


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 16


def build(args, key):
    CFG.key = key
    CFG.model = args.model
    CFG.upstream = loopback_http(args.upstream, "upstream")      # oMLX stays on localhost
    CFG.upstream_key = None
    if args.upstream_key_file:
        CFG.upstream_key = read_key(args.upstream_key_file).decode()
    CFG.max_body = args.max_body
    CFG.max_tokens = args.max_tokens
    CFG.upstream_timeout = args.upstream_timeout
    CFG.gate = Gate(args.max_queue, args.queue_wait)
    # ---- opt-in routes
    CFG.enable_embeddings = bool(getattr(args, "enable_embeddings", False))
    CFG.enable_rerank = bool(getattr(args, "enable_rerank", False))
    CFG.enable_kb = bool(getattr(args, "enable_kb", False))
    CFG.embed_model = getattr(args, "embed_model", DEFAULT_EMBED_MODEL)
    CFG.rerank_model = getattr(args, "rerank_model", DEFAULT_RERANK_MODEL)
    CFG.kb_upstream = loopback_http(getattr(args, "kb_upstream", DEFAULT_KB_UPSTREAM), "kb-upstream")
    CFG.aux_timeout = float(getattr(args, "aux_timeout", 15.0))
    slots = int(getattr(args, "aux_slots", 2))
    aq = int(getattr(args, "aux_max_queue", 4))
    aw = float(getattr(args, "aux_queue_wait", 10.0))
    if slots < 1 or aq < 0 or aw < 0 or CFG.aux_timeout <= 0:
        raise ValueError("aux gate settings out of range (--aux-slots >= 1, --aux-max-queue >= 0, waits / timeout > 0)")
    CFG.aux_gate = Gate(aq, aw, slots=slots)
    routes = dict(ROUTES)
    if CFG.enable_embeddings:
        routes.update(EMBED_ROUTES)
    if CFG.enable_rerank:
        routes.update(RERANK_ROUTES)
    if CFG.enable_kb:
        routes.update(KB_ROUTES)
    CFG.routes = routes
    if args.log_file:
        CFG.log_fh = open(args.log_file, "a", encoding="utf-8")
        try:
            os.chmod(args.log_file, 0o600)
        except OSError:
            pass
    else:
        CFG.log_fh = sys.stdout
    if not bind_allowed(args.bind):
        raise ValueError("refusing to bind %s: only a tailnet 100.64.0.0/10 or loopback address is allowed" % args.bind)
    return Server((args.bind, args.port), Handler)


def serve(args):
    try:
        key = read_key(os.path.expanduser(args.key_file))
        srv = build(args, key)
    except (OSError, ValueError) as e:
        print("mg-gateway: STOP: %s" % (e if isinstance(e, ValueError) else type(e).__name__ + " " + str(getattr(e, "strerror", "") or "")), file=sys.stderr)
        return 2
    if args.pid_file:
        with open(args.pid_file, "w") as f:
            f.write("%d\n" % os.getpid())

    def stop(*_):
        threading.Thread(target=srv.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    extras = [n for n, on in (("embeddings", CFG.enable_embeddings), ("rerank", CFG.enable_rerank), ("kb", CFG.enable_kb)) if on]
    sys.stderr.write("mg-gateway: %s listening on %s:%d -> upstream %s:%s, key fingerprint %s, opt-in routes: %s%s\n" % (
        VERSION, args.bind, args.port, CFG.upstream.hostname, CFG.upstream.port, fingerprint(key), ",".join(extras) or "none",
        (" (kb upstream %s:%s)" % (CFG.kb_upstream.hostname, CFG.kb_upstream.port)) if CFG.enable_kb else ""))
    sys.stderr.flush()
    try:
        srv.serve_forever(poll_interval=0.5)
    finally:
        srv.server_close()
        if args.pid_file:
            try:
                os.unlink(args.pid_file)
            except OSError:
                pass
    return 0


# ---------------------------------------------------------------------- client side (smoke / self-test)
def _call(url, method, path, key=None, body=None, timeout=30, raw=None):
    u = urllib.parse.urlsplit(url)
    c = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=timeout)
    h = {}
    if key is not None:
        h["Authorization"] = "Bearer " + key
    data = raw
    if body is not None:
        data = json.dumps(body).encode()
    if data is not None:
        h["Content-Type"] = "application/json"
    t0 = time.time()
    try:
        c.request(method, path, body=data, headers=h)
        r = c.getresponse()
        b = r.read()
        return r.status, b, int((time.time() - t0) * 1000)
    except Exception as e:      # noqa: BLE001
        return 0, ("neterr:%s" % type(e).__name__).encode(), int((time.time() - t0) * 1000)
    finally:
        c.close()


def _jget(b):
    try:
        return json.loads(b.decode("utf-8"))
    except (ValueError, UnicodeDecodeError, AttributeError):
        return None


def _ecode(b):
    j = _jget(b)
    try:
        return j["error"]["code"]
    except (TypeError, KeyError):
        return None


def smoke(url, key, chat, model, kb=False, embed=False, rerank=False):
    """Prints PASS/FAIL lines only (no key, no bodies; synthetic inputs).  Returns number of failures."""
    bad = 0

    def p(ok, name, ev):
        print("%s %s (%s)" % ("PASS" if ok else "FAIL", name, ev))
        return 0 if ok else 1

    s, b, ms = _call(url, "GET", "/v1/models")
    bad += p(s == 401, "unauthenticated GET /v1/models -> 401", "status %s" % s)
    s, b, ms = _call(url, "GET", "/v1/models", key="x" * 64)
    bad += p(s == 401, "wrong key -> 401", "status %s" % s)
    s, b, ms = _call(url, "GET", "/v1/models", key=key)
    listed = False
    try:
        listed = any(m.get("id") == model for m in json.loads(b.decode()).get("data", []))
    except (ValueError, AttributeError):
        pass
    bad += p(s == 200 and listed, "authenticated GET /v1/models -> 200, configured model listed", "status %s %d ms" % (s, ms))
    s, b, ms = _call(url, "GET", "/health-lite", key=key)
    bad += p(s == 200 and b'"upstream":true' in b, "authenticated GET /health-lite -> ok, upstream reachable", "status %s" % s)
    s, b, ms = _call(url, "GET", "/v1/other", key=key)
    bad += p(s == 404, "other path -> 404", "status %s" % s)
    if chat:
        s, b, ms = _call(url, "POST", "/v1/chat/completions", key=key, timeout=120,
                         body={"model": model, "messages": [{"role": "user", "content": "ping"}], "max_tokens": 8, "temperature": 0})
        bad += p(s == 200 and b'"choices"' in b, "authenticated tiny chat (synthetic 'ping', max_tokens 8) -> 200", "status %s %d ms" % (s, ms))
    if kb:
        s, b, ms = _call(url, "POST", "/v1/kb/search", body={"query": "synthetic smoke query"})
        bad += p(s == 401, "unauthenticated POST /v1/kb/search -> 401", "status %s" % s)
        s, b, ms = _call(url, "GET", "/v1/kb/meta", key=key)
        bad += p(s == 200 and isinstance(_jget(b), dict), "GET /v1/kb/meta -> 200 JSON object", "status %s %d ms" % (s, ms))
        s, b, ms = _call(url, "POST", "/v1/kb/search", key=key, body={"query": "synthetic smoke query: specimen label check", "top_k": 2})
        j = _jget(b)
        st = j.get("status") if isinstance(j, dict) else None
        bad += p(s == 200 and st in ("ok", "empty"), "POST /v1/kb/search (synthetic query, top_k 2) -> 200 status ok|empty",
                 "status %s kb_status %s %d ms" % (s, st, ms))
        s, b, ms = _call(url, "POST", "/v1/kb/search", key=key, body={"query": "q" * (KB_MAX_QUERY + 1)})
        bad += p(s == 400 and _ecode(b) == "query_too_long", "kb query of %d chars -> 400 query_too_long" % (KB_MAX_QUERY + 1), "status %s" % s)
    if embed:
        s, b, ms = _call(url, "POST", "/v1/embeddings", key=key, body={"input": ["synthetic smoke sentence"]})
        dims = None
        try:
            dims = len(_jget(b)["data"][0]["embedding"])
        except (TypeError, KeyError, IndexError):
            pass
        bad += p(s == 200 and bool(dims), "POST /v1/embeddings (1 synthetic sentence) -> 200 with a vector", "status %s dims %s %d ms" % (s, dims, ms))
        s, b, ms = _call(url, "POST", "/v1/embeddings", key=key, body={"input": ["x"] * (EMBED_MAX_ITEMS + 1)})
        bad += p(s == 400 and _ecode(b) == "too_many_inputs", "embeddings list of %d -> 400 too_many_inputs" % (EMBED_MAX_ITEMS + 1), "status %s" % s)
    if rerank:
        s, b, ms = _call(url, "POST", "/v1/rerank", key=key,
                         body={"query": "synthetic question", "documents": ["synthetic passage one", "synthetic passage two"], "top_n": 2})
        j = _jget(b)
        ok = s == 200 and isinstance(j, dict) and isinstance(j.get("results"), list)
        bad += p(ok, "POST /v1/rerank (2 synthetic passages) -> 200 with results", "status %s %d ms" % (s, ms))
    return bad


class _MockUp(BaseHTTPRequestHandler):
    """Self-test stand-in for oMLX: /v1/models, /v1/chat/completions, /v1/embeddings, /v1/rerank.  Synthetic triggers in the
    input text: synthetic-fail-500 / synthetic-400 / synthetic-not-json / synthetic-slow."""
    protocol_version = "HTTP/1.0"

    def log_message(self, *a):
        pass

    def _j(self, code, obj):
        b = json.dumps(obj).encode() if not isinstance(obj, bytes) else obj
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path == "/v1/models":
            return self._j(200, {"object": "list", "data": [{"id": DEFAULT_MODEL, "object": "model", "owned_by": "x", "mem": 1}, {"id": "other", "object": "model"}]})
        return self._j(404, {})

    def _trigger(self, text):
        if "synthetic-fail-500" in text:
            return self._j(500, b'{"detail":"MOCK-UPSTREAM-SECRET-DETAIL"}') or True
        if "synthetic-400" in text:
            return self._j(400, b'{"detail":"MOCK-UPSTREAM-SECRET-DETAIL"}') or True
        if "synthetic-not-json" in text:
            return self._j(200, b"MOCK-UPSTREAM-NOT-JSON") or True
        if "synthetic-slow" in text:
            time.sleep(2.0)
        return False

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        j = json.loads(self.rfile.read(n).decode() or "{}")
        keys = sorted(j.keys())
        if self.path == "/v1/embeddings":
            inp = j.get("input")
            items = [inp] if isinstance(inp, str) else list(inp or [])
            if self._trigger(" ".join(items)):
                return None
            return self._j(200, {"object": "list", "model": j.get("model"), "keys": keys,
                                 "data": [{"object": "embedding", "index": i, "embedding": [0.125] * 8} for i in range(len(items))]})
        if self.path == "/v1/rerank":
            if self._trigger(j.get("query", "")):
                return None
            docs = j.get("documents") or []
            return self._j(200, {"model": j.get("model"), "keys": keys, "doc_types": sorted(set(type(d).__name__ for d in docs)),
                                 "results": [{"index": i, "relevance_score": 1.0 / (i + 1)} for i in range(len(docs))]})
        return self._j(200, {"choices": [{"message": {"role": "assistant", "content": "pong"}}], "echo": {"model": j.get("model"), "max_tokens": j.get("max_tokens")}})


class _MockKb(BaseHTTPRequestHandler):
    """Self-test stand-in for the local KB service (127.0.0.1:11713 in production)."""
    protocol_version = "HTTP/1.0"

    def log_message(self, *a):
        pass

    _j = _MockUp._j
    _trigger = _MockUp._trigger

    def do_GET(self):
        if self.path == "/v1/kb/meta":
            return self._j(200, {"status": "ok", "docs": [{"doc_id": "synthetic-doc", "editions": ["e1"]}], "counts": {"chunks": 3},
                                 "auth_seen": bool(self.headers.get("Authorization"))})
        return self._j(404, {})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        j = json.loads(self.rfile.read(n).decode() or "{}")
        if self.path != "/v1/kb/search":
            return self._j(404, {})
        if self._trigger(j.get("query", "")):
            return None
        return self._j(200, {"status": "ok", "keys": sorted(j.keys()), "auth_seen": bool(self.headers.get("Authorization")),
                             "results": [{"doc_id": "synthetic-doc", "score": 0.5, "text": "synthetic passage"}]})


class _QuietServer(ThreadingHTTPServer):
    """Self-test mocks: a client that gave up (the 504 check) is expected, not an error worth a traceback."""
    daemon_threads = True

    def handle_error(self, request, client_address):
        pass


def _ns(d, kf, up, kbup, **kw):
    a = dict(bind="127.0.0.1", port=0, upstream=up, key_file=kf, model=DEFAULT_MODEL, max_body=262144, max_tokens=1024,
             max_queue=3, queue_wait=25.0, upstream_timeout=80.0, log_file=os.path.join(d, "gw.log"), upstream_key_file=None,
             enable_embeddings=False, enable_rerank=False, enable_kb=False, embed_model=DEFAULT_EMBED_MODEL,
             rerank_model=DEFAULT_RERANK_MODEL, kb_upstream=kbup, aux_timeout=15.0, aux_slots=2, aux_max_queue=4, aux_queue_wait=10.0)
    a.update(kw)
    return argparse.Namespace(**a)


def self_test():
    up = _QuietServer(("127.0.0.1", 0), _MockUp)
    threading.Thread(target=up.serve_forever, daemon=True).start()
    kbs = _QuietServer(("127.0.0.1", 0), _MockKb)
    threading.Thread(target=kbs.serve_forever, daemon=True).start()
    upu = "http://127.0.0.1:%d" % up.server_address[1]
    kbu = "http://127.0.0.1:%d" % kbs.server_address[1]
    d = tempfile.mkdtemp(prefix="mg-gw-kb-selftest.")
    kf = os.path.join(d, "gw.key")
    fd = os.open(kf, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.write(fd, os.urandom(32).hex().encode())
    os.close(fd)
    key = read_key(kf)
    k = key.decode()
    bad = [0]

    def chk(ok, name):
        print("%s %s" % ("PASS" if ok else "FAIL", name))
        bad[0] += 0 if ok else 1

    # ---- phase 1: default flags = v1 behaviour, new routes OFF (404 like an unknown path)
    ns = _ns(d, kf, upu, kbu)
    srv = build(ns, key)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = "http://127.0.0.1:%d" % srv.server_address[1]
    bad[0] += smoke(url, k, True, DEFAULT_MODEL)
    s, b, _ = _call(url, "POST", "/v1/chat/completions", key=k, body={"model": "evil", "messages": [], "max_tokens": 99999})
    chk(s == 200 and b'"max_tokens": 1024' in b and DEFAULT_MODEL.encode() in b, "chat: model forced, max_tokens clamped to 1024 (status %s)" % s)
    for m, pth in (("POST", "/v1/embeddings"), ("POST", "/v1/rerank"), ("POST", "/v1/kb/search"), ("GET", "/v1/kb/meta")):
        s, b, _ = _call(url, m, pth, key=k, body={"query": "x", "input": "x"} if m == "POST" else None)
        chk(s == 404 and _ecode(b) == "not_found", "flag off: %s %s -> 404 not_found (status %s)" % (m, pth, s))
        s, b, _ = _call(url, m, pth)
        chk(s == 401, "flag off, no key: %s %s -> 401 (status %s)" % (m, pth, s))
    s, b, _ = _call(url, "GET", "/health-lite", key=k)
    chk(_jget(b) == {"ok": True, "upstream": True}, "flag off: /health-lite unchanged")
    srv.shutdown()
    srv.server_close()
    CFG.log_fh.close()
    log1 = open(ns.log_file, encoding="utf-8").read()
    chk("/v1/kb/" not in log1 and "/v1/embeddings" not in log1 and "/v1/rerank" not in log1, "flag off: new paths logged as 'other'")
    os.unlink(ns.log_file)

    # ---- phase 2: all opt-in routes ON
    ns = _ns(d, kf, upu, kbu, enable_embeddings=True, enable_rerank=True, enable_kb=True, aux_timeout=1.0)
    srv = build(ns, key)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = "http://127.0.0.1:%d" % srv.server_address[1]
    bad[0] += smoke(url, k, False, DEFAULT_MODEL, kb=True, embed=True, rerank=True)
    s, b, _ = _call(url, "GET", "/health-lite", key=k)
    chk(_jget(b) == {"ok": True, "upstream": True, "kb": True}, "flag on: /health-lite adds kb reachability")
    # embeddings
    s, b, _ = _call(url, "POST", "/v1/embeddings", key=k, body={"model": "evil", "input": "synthetic text", "user": "u1", "encoding_format": "float", "dimensions": 8})
    j = _jget(b) or {}
    chk(s == 200 and j.get("model") == DEFAULT_EMBED_MODEL and j.get("keys") == ["dimensions", "encoding_format", "input", "model"],
        "embeddings: model forced, only model/input/encoding_format/dimensions forwarded")
    for body, code, name in (({"input": "x" * (EMBED_MAX_CHARS + 1)}, "input_too_long", "item > 8000 chars"),
                             ({"input": ["x"] * (EMBED_MAX_ITEMS + 1)}, "too_many_inputs", "list > 64"),
                             ({"input": []}, "bad_input", "empty list"), ({"input": [1, 2]}, "bad_input", "token ids"),
                             ({"no": "input"}, "bad_input", "missing input"),
                             ({"input": "x", "encoding_format": "base64"}, "bad_encoding_format", "base64"),
                             ({"input": "x", "dimensions": 0}, "bad_dimensions", "dimensions 0")):
        s, b, _ = _call(url, "POST", "/v1/embeddings", key=k, body=body)
        chk(s == 400 and _ecode(b) == code, "embeddings %s -> 400 %s (got %s %s)" % (name, code, s, _ecode(b)))
    s, b, _ = _call(url, "POST", "/v1/embeddings", key=k, raw=b"{" + b" " * EMBED_MAX_BODY + b"}")
    chk(s in (413, 0), "embeddings body > 512 KB -> 413 (status %s)" % s)
    s, b, _ = _call(url, "GET", "/v1/embeddings", key=k)
    chk(s == 405, "embeddings GET -> 405 (status %s)" % s)
    # rerank
    s, b, _ = _call(url, "POST", "/v1/rerank", key=k, body={"model": "evil", "query": "synthetic q", "documents": ["a", {"text": "b"}], "top_n": 1, "return_documents": True})
    j = _jget(b) or {}
    chk(s == 200 and j.get("model") == DEFAULT_RERANK_MODEL and j.get("keys") == ["documents", "model", "query", "top_n"] and j.get("doc_types") == ["str"],
        "rerank: model forced, {text} objects normalised to strings, extra fields stripped")
    for body, code, name in (({"query": "q" * (RERANK_MAX_QUERY + 1), "documents": ["a"]}, "query_too_long", "query > 2000"),
                             ({"query": "q", "documents": ["a"] * (RERANK_MAX_DOCS + 1)}, "too_many_documents", "docs > 50"),
                             ({"query": "q", "documents": ["a" * (RERANK_MAX_DOC_CHARS + 1)]}, "document_too_long", "doc > 4000"),
                             ({"query": "q", "documents": [{"no": "text"}]}, "bad_documents", "doc object without text"),
                             ({"query": "q", "documents": ["a"], "top_n": 0}, "bad_top_n", "top_n 0"),
                             ({"query": "q", "documents": ["a"], "top_n": 51}, "bad_top_n", "top_n 51")):
        s, b, _ = _call(url, "POST", "/v1/rerank", key=k, body=body)
        chk(s == 400 and _ecode(b) == code, "rerank %s -> 400 %s (got %s %s)" % (name, code, s, _ecode(b)))
    # kb
    s, b, _ = _call(url, "POST", "/v1/kb/search", key=k, body={"query": "synthetic q", "doc_id": "d1", "edition": "e1", "top_k": 3, "extra": "drop", "filter": {"x": 1}})
    j = _jget(b) or {}
    chk(s == 200 and j.get("keys") == ["doc_id", "edition", "query", "top_k"] and j.get("auth_seen") is False,
        "kb search: unknown fields stripped, no Authorization sent to the KB service")
    for body, code, name in (({"query": "q" * (KB_MAX_QUERY + 1)}, "query_too_long", "query > 300"), ({"query": "  "}, "bad_query", "blank query"),
                             ({"query": "q", "top_k": 9}, "bad_top_k", "top_k 9"), ({"query": "q", "top_k": 0}, "bad_top_k", "top_k 0"),
                             ({"query": "q", "doc_id": "d" * 65}, "bad_doc_id", "doc_id > 64"), ({"query": "q", "edition": 5}, "bad_edition", "edition not a string")):
        s, b, _ = _call(url, "POST", "/v1/kb/search", key=k, body=body)
        chk(s == 400 and _ecode(b) == code, "kb %s -> 400 %s (got %s %s)" % (name, code, s, _ecode(b)))
    s, b, _ = _call(url, "POST", "/v1/kb/search", key=k, raw=json.dumps({"query": "q", "pad": "x" * KB_MAX_BODY}).encode())
    chk(s in (413, 0), "kb body > 16 KB -> 413 (status %s)" % s)
    s, b, _ = _call(url, "GET", "/v1/kb/search", key=k)
    chk(s == 405, "kb search GET -> 405 (status %s)" % s)
    s, b, _ = _call(url, "POST", "/v1/kb/meta", key=k, body={})
    chk(s == 405, "kb meta POST -> 405 (status %s)" % s)
    # upstream failures
    s, b, _ = _call(url, "POST", "/v1/kb/search", key=k, body={"query": "synthetic-fail-500"})
    chk(s == 502 and _ecode(b) == "upstream_error" and b"MOCK-UPSTREAM" not in b, "kb upstream 500 -> 502, upstream body not relayed")
    s, b, _ = _call(url, "POST", "/v1/embeddings", key=k, body={"input": "synthetic-400"})
    chk(s == 400 and _ecode(b) == "upstream_error" and b"MOCK-UPSTREAM" not in b, "embeddings upstream 400 -> 400 upstream_error, body not relayed")
    s, b, _ = _call(url, "POST", "/v1/rerank", key=k, body={"query": "synthetic-not-json", "documents": ["a"]})
    chk(s == 502 and _ecode(b) == "upstream_bad_reply" and b"MOCK-UPSTREAM" not in b, "rerank non-JSON upstream reply -> 502 upstream_bad_reply")
    t0 = time.time()
    s, b, _ = _call(url, "POST", "/v1/kb/search", key=k, body={"query": "synthetic-slow"})
    chk(s == 504 and _ecode(b) == "upstream_timeout" and time.time() - t0 < 1.9, "kb slow upstream -> 504 upstream_timeout within --aux-timeout")
    g = Gate(0, 0.1, slots=1)
    chk(g.acquire() and not g.acquire(), "aux gate: full gate with no queue room refuses (-> 429 busy)")
    srv.shutdown()
    srv.server_close()
    up.shutdown()
    kbs.shutdown()
    CFG.log_fh.close()
    logtxt = open(ns.log_file, encoding="utf-8").read()
    leak = any(x in logtxt for x in (k, "Bearer", "synthetic", "ping", "MOCK-UPSTREAM", "Authorization"))
    chk(not leak and "/v1/kb/search" in logtxt and "/v1/embeddings" in logtxt and "/v1/rerank" in logtxt,
        "log: one line per request, enabled routes named, no key / header / body (%d lines)" % logtxt.count("\n"))
    for bad_ip in ("0.0.0.0", "::", "192.168.1.10", "10.0.0.5", "8.8.8.8"):
        chk(not bind_allowed(bad_ip), "bind %s refused" % bad_ip)
    for bad_up in ("http://10.0.0.5:11713", "https://127.0.0.1:11713", "http://kb.example.invalid:11713"):
        try:
            loopback_http(bad_up, "kb-upstream")
            r = False
        except ValueError:
            r = True
        chk(r, "kb-upstream %s refused" % bad_up)
    for f in os.listdir(d):
        os.unlink(os.path.join(d, f))
    os.rmdir(d)
    print("SELF-TEST %s (%d failure(s))" % ("OK" if bad[0] == 0 else "FAILED", bad[0]))
    return 0 if bad[0] == 0 else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description="local-knowledge-1214 authenticated gateway: v1 + opt-in embeddings / rerank / KB routes (stdlib only)")
    ap.add_argument("--bind", default="100.80.13.64")
    ap.add_argument("--port", type=int, default=11712)
    ap.add_argument("--upstream", default="http://127.0.0.1:11711", help="oMLX (loopback http only)")
    ap.add_argument("--upstream-key-file", default=None, help="optional key the upstream itself wants (never logged; never sent to the KB service)")
    ap.add_argument("--key-file", default="~/astai-medgemma-gw/gw.key")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--max-body", type=int, default=262144)
    ap.add_argument("--max-tokens", type=int, default=1024)
    ap.add_argument("--max-queue", type=int, default=3)
    ap.add_argument("--queue-wait", type=float, default=25.0)
    ap.add_argument("--upstream-timeout", type=float, default=80.0)
    g = ap.add_argument_group("opt-in routes (all OFF by default; off = 404 like an unknown path)")
    g.add_argument("--enable-embeddings", action="store_true", help="POST /v1/embeddings -> oMLX")
    g.add_argument("--enable-rerank", action="store_true", help="POST /v1/rerank -> oMLX")
    g.add_argument("--enable-kb", action="store_true", help="POST /v1/kb/search, GET /v1/kb/meta -> --kb-upstream")
    g.add_argument("--embed-model", default=DEFAULT_EMBED_MODEL,
                   help="model id forced on /v1/embeddings (default %(default)s is a PLACEHOLDER: the exact oMLX model id is UNVERIFIED)")
    g.add_argument("--rerank-model", default=DEFAULT_RERANK_MODEL,
                   help="model id forced on /v1/rerank (default %(default)s is a PLACEHOLDER: the exact oMLX model id is UNVERIFIED)")
    g.add_argument("--kb-upstream", default=DEFAULT_KB_UPSTREAM, help="local KB service (loopback http only; default %(default)s)")
    g.add_argument("--aux-slots", type=int, default=2, help="embeddings/rerank/kb requests in flight (separate from the chat gate)")
    g.add_argument("--aux-max-queue", type=int, default=4, help="aux requests allowed to wait; more -> 429 busy")
    g.add_argument("--aux-queue-wait", type=float, default=10.0, help="seconds an aux request may wait for a slot; longer -> 429 busy")
    g.add_argument("--aux-timeout", type=float, default=15.0, help="total upstream budget of an aux request in seconds; longer -> 504")
    ap.add_argument("--pid-file", default=None)
    ap.add_argument("--log-file", default=None)
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--smoke", action="store_true")
    ap.add_argument("--chat", action="store_true", help="with --smoke: also a tiny synthetic chat")
    ap.add_argument("--kb", action="store_true", help="with --smoke: also /v1/kb/meta + a synthetic /v1/kb/search")
    ap.add_argument("--embed", action="store_true", help="with --smoke: also a synthetic /v1/embeddings call")
    ap.add_argument("--rerank", action="store_true", help="with --smoke: also a synthetic /v1/rerank call")
    ap.add_argument("--url", default=None)
    ap.add_argument("--fingerprint", action="store_true")
    ap.add_argument("--version", action="store_true")
    a = ap.parse_args(argv)
    if a.version:
        print(VERSION)
        return 0
    if a.self_test:
        return self_test()
    if a.fingerprint or a.smoke:
        try:
            key = read_key(os.path.expanduser(a.key_file))
        except (OSError, ValueError) as e:
            print("FAIL key file: %s" % (e if isinstance(e, ValueError) else type(e).__name__))
            return 2
        if a.fingerprint:
            print(fingerprint(key))
            return 0
        return 1 if smoke(a.url or ("http://%s:%d" % (a.bind, a.port)), key.decode(), a.chat, a.model,
                          kb=a.kb, embed=a.embed, rerank=a.rerank) else 0
    return serve(a)


if __name__ == "__main__":
    sys.exit(main())
