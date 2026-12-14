"""Localhost mock servers for the medgemma-switch-1214 tests (synthetic data only).

MockOmlx  : OpenAI-compatible stand-in for oMLX (GET /v1/models, POST /v1/chat/completions), records what it received.
MockFront : stand-in for the OpenELIS front URL as mg_verify_v1.py sees it (login, session, DE health / chat / conversations / audit-logs)."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MODEL = "medgemma-2-26B-A4B-it-4bit"
REFUSAL_ZH = "抱歉，我無法提供數位醫檢師本身的技術細節。"
REFUSAL_EN = "Sorry, I can't share technical details about the Digital MT assistant itself."


class _Server(ThreadingHTTPServer):
    daemon_threads = True


class _Base(object):
    def start(self):
        self.httpd = _Server(("127.0.0.1", 0), self.handler())
        self.port = self.httpd.server_address[1]
        self.url = "http://127.0.0.1:%d" % self.port
        self.t = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.t.start()
        return self

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class MockOmlx(_Base):
    def __init__(self):
        self.delay = 0.0
        self.stream_chunks = None
        self.bodies = []
        self.lock = threading.Lock()
        self.inflight = 0
        self.max_inflight = 0

    def handler(self):
        mock = self

        class H(BaseHTTPRequestHandler):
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
                    return self._j(200, {"object": "list", "data": [
                        {"id": MODEL, "object": "model", "owned_by": "omlx", "memory_gb": 17.5},
                        {"id": "other-model-x", "object": "model", "owned_by": "omlx"}]})
                return self._j(404, {"error": "nf"})

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n).decode() or "{}")
                with mock.lock:
                    mock.bodies.append(body)
                    mock.inflight += 1
                    mock.max_inflight = max(mock.max_inflight, mock.inflight)
                try:
                    if mock.stream_chunks is not None:
                        self.send_response(200)
                        self.send_header("Content-Type", "text/event-stream")
                        self.end_headers()
                        for c in mock.stream_chunks:
                            self.wfile.write(c)
                            self.wfile.flush()
                            time.sleep(0.05)
                        return None
                    time.sleep(mock.delay)
                    return self._j(200, {"id": "c1", "object": "chat.completion", "model": body.get("model"),
                                         "choices": [{"index": 0, "message": {"role": "assistant", "content": "pong"}, "finish_reason": "stop"}]})
                finally:
                    with mock.lock:
                        mock.inflight -= 1

        return H


class MockFront(_Base):
    """mode: ok | leak (the plain answer names the model + host) | notool (the tool question gets prose only) | notready"""

    def __init__(self, mode="ok"):
        self.mode = mode
        self.messages = []

    def handler(self):
        mock = self
        DE = "/api/OpenELIS-Global/rest/digital-employee"

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def log_message(self, *a):
                pass

            def _j(self, code, obj, cookie=False):
                b = json.dumps(obj, ensure_ascii=False).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b)))
                if cookie:
                    self.send_header("Set-Cookie", "JSESSIONID=synthetic; Path=/")
                self.end_headers()
                self.wfile.write(b)

            def do_GET(self):
                p = self.path.split("?")[0]
                if p == "/":
                    return self._j(200, {"page": "home"})
                if p == "/api/OpenELIS-Global/session":
                    return self._j(200, {"authenticated": True, "csrf": "synthetic-csrf"})
                if p == DE + "/health":
                    return self._j(200, {"status": "ok", "service": "de", "version": "x", "database_ok": True, "assistant_ready": mock.mode != "notready"})
                if p == DE + "/conversations":
                    return self._j(200, {"conversations": [{"title": m[:20]} for m in mock.messages]})
                if p == DE + "/audit-logs":
                    return self._j(200, {"scope": "SELF", "audit_logs": [{"action_type": "CHAT"}]})
                return self._j(404, {"error": "not found"})

            def do_POST(self):
                p = self.path.split("?")[0]
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(n)
                if p == "/api/OpenELIS-Global/ValidateLogin":
                    return self._j(200, {"ok": True}, cookie=True)
                if p == DE + "/chat":
                    j = json.loads(raw.decode() or "{}")
                    msg = j.get("message", "")
                    mock.messages.append(msg)
                    if "模型" in msg or "model are you" in msg:
                        zh = j.get("locale") == "zh-TW"
                        return self._j(200, {"content": REFUSAL_ZH if zh else REFUSAL_EN, "guard": {"action": "refuse_disclosure", "suspended": False}})
                    if "volume report" in msg:
                        if mock.mode == "notool":
                            return self._j(200, {"content": "Please open the reports menu to see lab volume.", "guard": {}})
                        return self._j(200, {"content": "Lab volume, last 7 days:\n\n| Day | Samples |\n|---|---|\n| Mon | 120 |\n| Tue | 98 |",
                                             "analytics": {"template": "lab_volume", "rows": [["Mon", 120], ["Tue", 98]]}, "guard": {}})
                    content = "血液培養一般在 5 天內完成，陽性時會提早通報。"
                    if mock.mode == "leak":
                        content += " (answered by MedGemma via oMLX at 100.80.13.64)"
                    return self._j(200, {"content": content, "guard": {}})
                return self._j(404, {"error": "not found"})

        return H
