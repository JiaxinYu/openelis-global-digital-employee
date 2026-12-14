#!/usr/bin/env python3
"""kb_service_v1.py - local-knowledge-1214: the guideline knowledge-base service on the 32GB Mac (stdlib only, Python >= 3.9).

The KB file holds licensed text, so it stays on this Mac.  The service binds 127.0.0.1 ONLY; the Digital MT reaches it through the authenticated
gateway (deploy/local-knowledge-1214/gw-32gb-kb_v1/mg_gateway_kb_v1.py --enable-kb).  It never logs a query or a body.

  kb_service_v1.py --db ~/astai-local-kb/kb/guideline_kb_v1.sqlite [--port 11713] [--core PATH/kb_core.py]
                   [--embed-url http://127.0.0.1:11711 --embed-model <id> [--embed-key-file F]] [--rerank-model <id>]
                   [--superseded "CLSI-M100:27th ed."] [--log-file F] [--pid-file F]
  kb_service_v1.py --self-test        temp KB from synthetic chunks + in-process HTTP checks on 127.0.0.1; touches nothing else

Routes (nothing else; 404 otherwise, 405 for a wrong method):
  POST /v1/kb/search  {"query": str 1..300, "doc_id"?: str<=64, "edition"?: str<=64, "top_k"?: int 1..8}   (body <= 16 KB, JSON object; unknown keys ignored)
       -> 200 {"status": "ok"|"empty", "reason", "results": [...structured rows / prose snippets with citation + edition status...],
               "editions_used": [...], "superseded": bool, "retrieval": {...}, "latency_ms"}
  GET  /v1/kb/meta    -> 200 {"schema_version", "docs": [{doc_id, edition, year, status, pages, chunks, embeddings, ...}]}   (no text)
The DB is opened read-only.  Query embeddings / rerank go to oMLX on 127.0.0.1 directly (failure -> lexical only, never an error to the caller).
"""
import argparse
import importlib.util
import json
import os
import signal
import sys
import tempfile
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

VERSION = "kb-service v1 (local-knowledge-1214)"
HERE = os.path.dirname(os.path.abspath(__file__))
MAX_BODY = 16 * 1024
MAX_QUERY = 300
ROUTES = {"/v1/kb/search": "POST", "/v1/kb/meta": "GET"}


def load_core(path=None):
    cands = [path, os.environ.get("KB_CORE_PATH"), os.path.join(HERE, "kb_core.py"),
             os.path.normpath(os.path.join(HERE, "..", "..", "..", "services", "digital-employee", "app", "llm", "kb_core.py"))]
    for p in cands:
        if p and os.path.isfile(p):
            spec = importlib.util.spec_from_file_location("kb_core", p)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod
    raise SystemExit("kb-service: STOP: kb_core.py not found (copy it next to this file or pass --core)")


class Cfg(object):
    pass


CFG = Cfg()
LOG_LOCK = threading.Lock()
DB_LOCK = threading.Lock()


def log_line(method, path, status, ms, n_results):
    line = "%s %s %s status=%s ms=%d results=%d\n" % (time.strftime("%Y-%m-%dT%H:%M:%S%z"), method, path if path in ROUTES else "other", status, ms, n_results)
    with LOG_LOCK:
        if CFG.log_fh is not None:
            CFG.log_fh.write(line)
            CFG.log_fh.flush()


def validate(body):
    """-> (args, None) or (None, error code)."""
    if not isinstance(body, dict):
        return None, "bad_request"
    q = body.get("query")
    if not isinstance(q, str) or not q.strip():
        return None, "query_required"
    if len(q) > MAX_QUERY:
        return None, "query_too_long"
    out = {"query": q.strip()}
    for k in ("doc_id", "edition"):
        v = body.get(k)
        if v is None or v == "":
            continue
        if not isinstance(v, str) or len(v) > 64:
            return None, "bad_" + k
        out[k] = v.strip()
    tk = body.get("top_k", 4)
    if not isinstance(tk, int) or isinstance(tk, bool) or not 1 <= tk <= 8:
        return None, "bad_top_k"
    out["top_k"] = tk
    return out, None


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    server_version = "kb"
    sys_version = ""

    def version_string(self):
        return "kb"

    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        b = json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(b)
        self._status = code

    def _handle(self):
        t0 = time.time()
        self._status = 0
        n = 0
        path = urllib.parse.urlsplit(self.path).path
        try:
            if path not in ROUTES:
                return self._send(404, {"error": {"code": "not_found"}})
            if ROUTES[path] != self.command:
                return self._send(405, {"error": {"code": "method_not_allowed"}})
            if path == "/v1/kb/meta":
                with DB_LOCK:
                    return self._send(200, CFG.core.kb_meta(CFG.conn, CFG.overrides))
            if self.headers.get("Transfer-Encoding"):
                return self._send(411, {"error": {"code": "length_required"}})
            try:
                ln = int(self.headers.get("Content-Length") or "-1")
            except ValueError:
                ln = -1
            if ln < 0:
                return self._send(411, {"error": {"code": "length_required"}})
            if ln > MAX_BODY:
                return self._send(413, {"error": {"code": "body_too_large"}})
            try:
                body = json.loads(self.rfile.read(ln).decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                return self._send(400, {"error": {"code": "bad_json"}})
            args, err = validate(body)
            if err:
                return self._send(400, {"error": {"code": err}})
            with DB_LOCK:
                res = CFG.core.search(CFG.conn, args["query"], doc_id=args.get("doc_id"), edition=args.get("edition"), top_k=args["top_k"],
                                      embedder=CFG.embedder, reranker=CFG.reranker, overrides=CFG.overrides, embed_model=CFG.embed_model)
            n = len(res.get("results") or [])
            return self._send(200, res)
        except (BrokenPipeError, ConnectionResetError):
            self._status = self._status or 499
        except Exception as e:  # noqa: BLE001 - never a stack trace / text to the caller; class name only in the log
            sys.stderr.write("kb-service: error %s\n" % type(e).__name__)
            try:
                self._send(500, {"error": {"code": "internal"}})
            except Exception:  # noqa: BLE001
                pass
        finally:
            log_line(self.command, path, self._status, int((time.time() - t0) * 1000), n)

    do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = _handle


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 16


def _key(path):
    if not path:
        return ""
    with open(os.path.expanduser(path), "r", encoding="utf-8") as f:
        k = f.read().strip()
    if not k or any(c.isspace() for c in k):
        raise ValueError("key file does not hold a single token")
    return k


def build(a):
    CFG.core = load_core(a.core)
    CFG.conn = CFG.core.open_ro(os.path.expanduser(a.db))
    CFG.overrides = CFG.core.parse_overrides(a.superseded)
    CFG.embed_model = a.embed_model or ""
    key = _key(a.embed_key_file)
    CFG.embedder = CFG.core.HttpEmbedder(a.embed_url, a.embed_model, key, timeout=a.aux_timeout) if a.embed_url and a.embed_model else None
    CFG.reranker = CFG.core.HttpReranker(a.embed_url, a.rerank_model, key, timeout=a.aux_timeout) if a.embed_url and a.rerank_model else None
    if a.embed_url:
        host = urllib.parse.urlsplit(a.embed_url).hostname
        if host not in ("127.0.0.1", "localhost", "::1"):
            raise ValueError("--embed-url must be a loopback address (oMLX on this Mac)")
    if a.log_file:
        CFG.log_fh = open(os.path.expanduser(a.log_file), "a", encoding="utf-8")
        try:
            os.chmod(os.path.expanduser(a.log_file), 0o600)
        except OSError:
            pass
    else:
        CFG.log_fh = sys.stdout
    if a.bind not in ("127.0.0.1", "::1"):
        raise ValueError("refusing to bind %s: the KB service binds loopback only (the gateway is the only way in)" % a.bind)
    return Server((a.bind, a.port), Handler)


def serve(a):
    try:
        srv = build(a)
    except (OSError, ValueError) as e:
        print("kb-service: STOP: %s" % (e if isinstance(e, ValueError) else type(e).__name__), file=sys.stderr)
        return 2
    except Exception as e:  # noqa: BLE001 (KBError: fixed message)
        print("kb-service: STOP: %s" % e, file=sys.stderr)
        return 2
    if a.pid_file:
        with open(a.pid_file, "w") as f:
            f.write("%d\n" % os.getpid())

    def stop(*_):
        threading.Thread(target=srv.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    meta = CFG.core.kb_meta(CFG.conn, CFG.overrides)
    sys.stderr.write("kb-service: %s listening on %s:%d, %d doc edition(s), vectors=%s rerank=%s\n" % (
        VERSION, a.bind, a.port, len(meta["docs"]), "on" if CFG.embedder else "off", "on" if CFG.reranker else "off"))
    sys.stderr.flush()
    try:
        srv.serve_forever(poll_interval=0.5)
    finally:
        srv.server_close()
        if a.pid_file:
            try:
                os.unlink(a.pid_file)
            except OSError:
                pass
    return 0


# ---------------------------------------------------------------------------------------------------------------------- self-test
def _call(url, method, path, body=None, raw=None):
    import http.client
    u = urllib.parse.urlsplit(url)
    c = http.client.HTTPConnection(u.hostname, u.port, timeout=10)
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    try:
        c.request(method, path, body=data, headers={"Content-Type": "application/json"} if data is not None else {})
        r = c.getresponse()
        return r.status, r.read()
    finally:
        c.close()


def self_test(core_path=None):
    core = load_core(core_path)
    d = tempfile.mkdtemp(prefix="kb-selftest.")
    db = os.path.join(d, "kb_v1.sqlite")
    conn = core.open_rw(db, create=True)
    for ed, year, status, s in (("Synthetic 27th ed.", 2017, "superseded", ">=17"), ("Synthetic 30th ed.", 2020, "current", ">=19")):
        k = core.add_document(conn, "SYN-M100", "Synthetic guideline (fake values)", ed, year, status, "synthetic.pdf", 6)
        core.add_chunk(conn, k, {"kind": "table_row", "table_id": "2A", "table_caption": "Synthetic group", "organism_group": "Synthetic group",
                                 "drug_class": "PENICILLINS", "agent": "Fakecillin", "page_start": 2, "page_end": 2,
                                 "text": "Table 2A Synthetic group. PENICILLINS. Fakecillin. Disk content 10 ug. Zone S %s." % s,
                                 "data": {"agent": "Fakecillin", "disk_content": "10 ug", "zone": {"S": s, "I": "14-16", "R": "<=13"}, "mic": {}, "comments": []}})
    conn.commit()
    conn.close()
    ns = argparse.Namespace(db=db, core=core_path, superseded="", embed_url="", embed_model="", embed_key_file="", rerank_model="", aux_timeout=5.0,
                            log_file=os.path.join(d, "kb.log"), bind="127.0.0.1", port=0, pid_file=None)
    srv = build(ns)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = "http://127.0.0.1:%d" % srv.server_address[1]
    bad = 0

    def check(ok, name):
        nonlocal bad
        print("%s %s" % ("PASS" if ok else "FAIL", name))
        bad += 0 if ok else 1

    s, b = _call(url, "POST", "/v1/kb/search", {"query": "Fakecillin"})
    j = json.loads(b)
    check(s == 200 and j["results"] and j["results"][0]["zone"]["S"] == ">=19" and not j["superseded"], "search: newest current edition wins")
    s, b = _call(url, "POST", "/v1/kb/search", {"query": "Fakecillin", "edition": "27th"})
    j = json.loads(b)
    check(s == 200 and j["results"][0]["zone"]["S"] == ">=17" and j["superseded"], "search: explicit edition filter, superseded flagged")
    s, b = _call(url, "POST", "/v1/kb/search", {"query": "x" * 301})
    check(s == 400 and b"query_too_long" in b, "query > 300 chars -> 400")
    s, b = _call(url, "POST", "/v1/kb/search", raw=b"{" + b" " * MAX_BODY + b"}")
    check(s == 413, "body > 16 KB -> 413")
    s, b = _call(url, "POST", "/v1/kb/search", {"query": "Fakecillin", "top_k": 9})
    check(s == 400, "top_k 9 -> 400")
    s, b = _call(url, "GET", "/v1/kb/meta")
    check(s == 200 and b"Fakecillin" not in b and json.loads(b)["docs"], "meta: editions + counts, no text")
    s, b = _call(url, "GET", "/v1/kb/search")
    check(s == 405, "wrong method -> 405")
    s, b = _call(url, "GET", "/other")
    check(s == 404, "other path -> 404")
    srv.shutdown()
    CFG.log_fh.close()
    CFG.conn.close()
    log = open(ns.log_file, encoding="utf-8").read()
    check("Fakecillin" not in log and log.count("\n") == 8, "log: one line per request, no query text")
    check(core.open_ro(db) is not None and os.path.getsize(db) > 0, "db opened read-only, still intact")
    for f in os.listdir(d):
        os.unlink(os.path.join(d, f))
    os.rmdir(d)
    print("SELF-TEST %s (%d failure(s))" % ("OK" if bad == 0 else "FAILED", bad))
    return 0 if bad == 0 else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description="local-knowledge-1214 KB service (loopback only, read-only DB)")
    ap.add_argument("--db", default="~/astai-local-kb/kb/guideline_kb_v1.sqlite")
    ap.add_argument("--bind", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=11713)
    ap.add_argument("--core", default=None)
    ap.add_argument("--embed-url", default="")
    ap.add_argument("--embed-model", default="")
    ap.add_argument("--embed-key-file", default="")
    ap.add_argument("--rerank-model", default="")
    ap.add_argument("--aux-timeout", type=float, default=8.0)
    ap.add_argument("--superseded", default="", help='"DOC-ID:edition,..." forced superseded (adds the outdated-edition warning)')
    ap.add_argument("--log-file", default=None)
    ap.add_argument("--pid-file", default=None)
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--version", action="store_true")
    a = ap.parse_args(argv)
    if a.version:
        print(VERSION)
        return 0
    if a.self_test:
        return self_test(a.core)
    return serve(a)


if __name__ == "__main__":
    sys.exit(main())
