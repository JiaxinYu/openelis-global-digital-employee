#!/usr/bin/env python3
"""mg_gateway_v1.py - medgemma-switch-1214: authenticated reverse proxy in front of oMLX (32GB Mac mini).

stdlib only; Python 3.7+ (macOS /usr/bin/python3 = 3.9).  Never prints / logs a key, a header or a body.

  serve      mg_gateway_v1.py [--bind 100.80.13.64] [--port 11712] [--upstream http://127.0.0.1:11711]
                             [--key-file ~/astai-medgemma-gw/gw.key] [--model medgemma-2-26B-A4B-it-4bit]
                             [--pid-file F] [--log-file F]
  smoke      mg_gateway_v1.py --smoke --url http://100.80.13.64:11712 --key-file F [--chat]   PASS/FAIL lines (client side)
  self-test  mg_gateway_v1.py --self-test      in-process mock upstream + gateway on 127.0.0.1, temp key; touches nothing else
  print      mg_gateway_v1.py --fingerprint --key-file F                                  first 8 hex of sha256(key)

Forwards ONLY  GET /v1/models, POST /v1/chat/completions  to the upstream (oMLX on 127.0.0.1) and answers
GET /health-lite itself ({"ok": true, "upstream": bool}).  Everything needs "Authorization: Bearer <key>"
(constant-time compare; 401 without detail).  Chat: body <= 256 KB, max_tokens clamped to <= 1024, model forced
to the configured id, ONE request in flight, at most 3 waiting for <= 25 s, otherwise 429 {"error":{"code":"busy"}};
upstream timeout 80 s -> 504.  Bind: tailnet 100.64.0.0/10 or loopback only (0.0.0.0, ::, LAN, public refused).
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

VERSION = "mg-gateway v1 (medgemma-switch-1214)"
DEFAULT_MODEL = "medgemma-2-26B-A4B-it-4bit"
TAILNET = ipaddress.ip_network("100.64.0.0/10")
ROUTES = {"/v1/models": "GET", "/v1/chat/completions": "POST", "/health-lite": "GET"}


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
    """One chat in flight; at most max_queue callers waiting, each for at most wait_s seconds."""

    def __init__(self, max_queue, wait_s):
        self.sem = threading.Semaphore(1)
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


class Cfg(object):
    pass


CFG = Cfg()
LOG_LOCK = threading.Lock()


def log_line(peer, method, path, status, ms, bin_, bout):
    line = "%s peer=%s %s %s status=%s ms=%d in=%d out=%d\n" % (
        time.strftime("%Y-%m-%dT%H:%M:%S%z"), peer, method, path, status, ms, bin_, bout)
    with LOG_LOCK:
        if CFG.log_fh is not None:
            CFG.log_fh.write(line)
            CFG.log_fh.flush()


def safe_path(raw):
    """What is logged as the path: a known route, or 'other' (never a query string, never user text)."""
    p = urllib.parse.urlsplit(raw).path
    return p if p in ROUTES else "other"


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
            if path not in ROUTES:
                return self._err(404, "not_found")
            if ROUTES[path] != self.command:
                return self._err(405, "method_not_allowed", {"Allow": ROUTES[path]})
            if path == "/health-lite":
                return self._health()
            if path == "/v1/models":
                return self._models()
            return self._chat()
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

    # ------------------------------------------------------------------ routes
    def _health(self):
        up = False
        try:
            r, c = self._upstream("GET", "/v1/models", None, 3)
            r.read()
            c.close()
            up = r.status == 200
        except Exception:      # noqa: BLE001 - reachability only
            up = False
        self._send_json(200, {"ok": True, "upstream": up})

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


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 16


def build(args, key):
    CFG.key = key
    CFG.model = args.model
    CFG.upstream = urllib.parse.urlsplit(args.upstream)
    if CFG.upstream.scheme != "http" or CFG.upstream.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("upstream must be http://127.0.0.1:<port> (oMLX stays on localhost)")
    CFG.upstream_key = None
    if args.upstream_key_file:
        CFG.upstream_key = read_key(args.upstream_key_file).decode()
    CFG.max_body = args.max_body
    CFG.max_tokens = args.max_tokens
    CFG.upstream_timeout = args.upstream_timeout
    CFG.gate = Gate(args.max_queue, args.queue_wait)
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
    sys.stderr.write("mg-gateway: %s listening on %s:%d -> upstream %s:%s, key fingerprint %s\n" % (
        VERSION, args.bind, args.port, CFG.upstream.hostname, CFG.upstream.port, fingerprint(key)))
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
def _call(url, method, path, key=None, body=None, timeout=30):
    u = urllib.parse.urlsplit(url)
    c = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=timeout)
    h = {}
    if key is not None:
        h["Authorization"] = "Bearer " + key
    data = None
    if body is not None:
        data = json.dumps(body).encode()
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


def smoke(url, key, chat, model):
    """Prints PASS/FAIL lines only (no key, no bodies).  Returns number of failures."""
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
    return bad


class _MockUp(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, *a):
        pass

    def _j(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path == "/v1/models":
            return self._j(200, {"object": "list", "data": [{"id": DEFAULT_MODEL, "object": "model", "owned_by": "x", "mem": 1}, {"id": "other", "object": "model"}]})
        return self._j(404, {})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        j = json.loads(self.rfile.read(n).decode() or "{}")
        return self._j(200, {"choices": [{"message": {"role": "assistant", "content": "pong"}}], "echo": {"model": j.get("model"), "max_tokens": j.get("max_tokens")}})


def self_test():
    up = ThreadingHTTPServer(("127.0.0.1", 0), _MockUp)
    threading.Thread(target=up.serve_forever, daemon=True).start()
    d = tempfile.mkdtemp(prefix="mg-gw-selftest.")
    kf = os.path.join(d, "gw.key")
    fd = os.open(kf, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.write(fd, os.urandom(32).hex().encode())
    os.close(fd)
    key = read_key(kf)
    ns = argparse.Namespace(bind="127.0.0.1", port=0, upstream="http://127.0.0.1:%d" % up.server_address[1], key_file=kf,
                            model=DEFAULT_MODEL, max_body=262144, max_tokens=1024, max_queue=3, queue_wait=25.0,
                            upstream_timeout=80.0, log_file=os.path.join(d, "gw.log"), upstream_key_file=None)
    srv = build(ns, key)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = "http://127.0.0.1:%d" % srv.server_address[1]
    bad = smoke(url, key.decode(), True, DEFAULT_MODEL)
    s, b, _ = _call(url, "POST", "/v1/chat/completions", key=key.decode(), body={"model": "evil", "messages": [], "max_tokens": 99999})
    ok = s == 200 and b'"max_tokens": 1024' in b and DEFAULT_MODEL.encode() in b
    print("%s chat: model forced, max_tokens clamped to 1024 (status %s)" % ("PASS" if ok else "FAIL", s))
    bad += 0 if ok else 1
    for bad_ip in ("0.0.0.0", "::", "192.168.1.10", "10.0.0.5", "8.8.8.8"):
        r = bind_allowed(bad_ip)
        print("%s bind %s refused" % ("FAIL" if r else "PASS", bad_ip))
        bad += 1 if r else 0
    srv.shutdown()
    up.shutdown()
    CFG.log_fh.close()
    logtxt = open(ns.log_file, encoding="utf-8").read()
    leak = key.decode() in logtxt or "ping" in logtxt or "Bearer" in logtxt
    print("%s log has one line per request, no key / header / body (%d lines)" % ("FAIL" if leak else "PASS", logtxt.count("\n")))
    bad += 1 if leak else 0
    for f in os.listdir(d):
        os.unlink(os.path.join(d, f))
    os.rmdir(d)
    print("SELF-TEST %s (%d failure(s))" % ("OK" if bad == 0 else "FAILED", bad))
    return 0 if bad == 0 else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description="medgemma-switch-1214 authenticated gateway (stdlib only)")
    ap.add_argument("--bind", default="100.80.13.64")
    ap.add_argument("--port", type=int, default=11712)
    ap.add_argument("--upstream", default="http://127.0.0.1:11711")
    ap.add_argument("--upstream-key-file", default=None, help="optional key the upstream itself wants (never logged)")
    ap.add_argument("--key-file", default="~/astai-medgemma-gw/gw.key")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--max-body", type=int, default=262144)
    ap.add_argument("--max-tokens", type=int, default=1024)
    ap.add_argument("--max-queue", type=int, default=3)
    ap.add_argument("--queue-wait", type=float, default=25.0)
    ap.add_argument("--upstream-timeout", type=float, default=80.0)
    ap.add_argument("--pid-file", default=None)
    ap.add_argument("--log-file", default=None)
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--smoke", action="store_true")
    ap.add_argument("--chat", action="store_true", help="with --smoke: also a tiny synthetic chat")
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
        return 1 if smoke(a.url or ("http://%s:%d" % (a.bind, a.port)), key.decode(), a.chat, a.model) else 0
    return serve(a)


if __name__ == "__main__":
    sys.exit(main())
