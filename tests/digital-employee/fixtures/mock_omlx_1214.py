"""medgemma-switch 1214: a localhost stand-in for an oMLX OpenAI-compatible server (and, with ``azure=True`` replies, for the Azure Responses API).

Scriptable per request: status, JSON body, delay, "hold until released".  Records every request (path, headers, JSON body) for assertions.
Binds 127.0.0.1 only, random port; synthetic data only.
"""
from __future__ import annotations

import http.server
import json
import socket
import socketserver
import threading
import time
from typing import Any, Dict, List, Optional


def chat_reply(content: Optional[str] = "ok", tool_calls: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    msg: Dict[str, Any] = {"role": "assistant", "content": content}
    if tool_calls is not None:
        msg["tool_calls"] = tool_calls
    return {"id": "chatcmpl-syn", "object": "chat.completion", "choices": [{"index": 0, "message": msg, "finish_reason": "stop"}]}


def native_call(name: str, arguments: Any) -> Dict[str, Any]:
    return {"id": "call_syn", "type": "function", "function": {"name": name, "arguments": arguments if isinstance(arguments, str) else json.dumps(arguments)}}


def responses_reply(text: str) -> Dict[str, Any]:
    return {"output": [{"type": "message", "content": [{"type": "output_text", "text": text}]}], "status": "completed"}


def closed_port() -> int:
    """A localhost port with nothing listening (connection refused)."""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class _Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address):     # a client that timed out closes the socket: not a test failure
        pass


class MockOMLX:
    def __init__(self, model_id: str = "syn-local-model") -> None:
        self.model_id = model_id
        self.requests: List[Dict[str, Any]] = []
        self.script: List[Dict[str, Any]] = []
        self.default: Dict[str, Any] = {"status": 200, "json": chat_reply("ok")}
        self.models_status = 200
        self.release = threading.Event()
        self.in_flight = 0
        self.max_in_flight = 0
        self._lock = threading.Lock()
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def _send(self, status: int, body: Any) -> None:
                raw = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                try:
                    self.wfile.write(raw)
                except OSError:
                    pass

            def do_GET(self) -> None:
                with outer._lock:
                    outer.requests.append({"method": "GET", "path": self.path, "headers": outer._hdrs(self.headers), "body": None})
                if self.path.rstrip("/").endswith("/models"):
                    self._send(outer.models_status, {"object": "list", "data": [{"id": outer.model_id, "object": "model"}]})
                else:
                    self._send(404, {"error": {"message": "not found"}})

            def do_POST(self) -> None:
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(n) if n else b""
                try:
                    body = json.loads(raw.decode("utf-8") or "null")
                except ValueError:
                    body = None
                with outer._lock:
                    outer.requests.append({"method": "POST", "path": self.path, "headers": outer._hdrs(self.headers), "body": body})
                    action = outer.script.pop(0) if outer.script else dict(outer.default)
                    outer.in_flight += 1
                    outer.max_in_flight = max(outer.max_in_flight, outer.in_flight)
                try:
                    if action.get("hold"):
                        outer.release.wait(timeout=float(action.get("hold_max", 15)))
                    if action.get("sleep"):
                        time.sleep(float(action["sleep"]))
                    self._send(int(action.get("status", 200)), action.get("raw") if "raw" in action else action.get("json", {}))
                finally:
                    with outer._lock:
                        outer.in_flight -= 1

        self._srv = _Server(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._srv.serve_forever, daemon=True)

    @staticmethod
    def _hdrs(headers: Any) -> Dict[str, str]:
        """Header names lower-cased (clients differ in the casing they send)."""
        return {str(k).lower(): str(v) for k, v in headers.items()}

    @property
    def port(self) -> int:
        return self._srv.server_address[1]

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"

    def posts(self) -> List[Dict[str, Any]]:
        return [r for r in self.requests if r["method"] == "POST"]

    def start(self) -> "MockOMLX":
        self._thread.start()
        return self

    def stop(self) -> None:
        self.release.set()
        self._srv.shutdown()
        self._srv.server_close()
