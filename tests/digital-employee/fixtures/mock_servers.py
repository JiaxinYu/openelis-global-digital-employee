"""Independent local Mock HTTP servers for deterministic QA verification.

Provides:
  - MockWebhookReceiver: real HTTP server capturing headers/raw_body, verifying
    HMAC-SHA256 signatures, and switching modes: '200', '500', '302', 'timeout'.
  - InternalCanaryServer: local server on 127.0.0.1 that counts any hit so SSRF
    tests can prove zero connections ever reach internal ports.
  - MockOpenAICompatibleServer: simulates local Ollama / vLLM `/v1/chat/completions`
    (including tool_calls, 503 error, and timeout) while recording raw request bodies
    for PHI redaction auditing.
"""

from __future__ import annotations

import hashlib
import hmac
import http.server
import json
import socketserver
import threading
import time
from typing import Any, Dict, List, Optional


class _ReusableTCPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    allow_reuse_address = True
    daemon_threads = True


class MockWebhookReceiver:
    def __init__(self, host: str = "127.0.0.1", port: int = 0) -> None:
        self.host = host
        self.mode: str = "200"  # '200' | '500' | '302' | 'timeout'
        self.redirect_target: str = "http://127.0.0.1:55432/"
        self.timeout_sleep: float = 3.0
        self.requests: List[Dict[str, Any]] = []
        self._lock = threading.Lock()

        parent = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                raw_body = self.rfile.read(length) if length > 0 else b""
                headers_lower = {k.lower(): v for k, v in self.headers.items()}
                try:
                    parsed_json = json.loads(raw_body.decode("utf-8"))
                except Exception:
                    parsed_json = None

                with parent._lock:
                    parent.requests.append(
                        {
                            "path": self.path,
                            "headers": headers_lower,
                            "raw_body": raw_body,
                            "json": parsed_json,
                            "received_at": time.time(),
                        }
                    )
                    mode = parent.mode
                    redirect_target = parent.redirect_target
                    sleep_sec = parent.timeout_sleep

                if mode == "timeout":
                    time.sleep(sleep_sec)
                    self.send_response(200)
                    self.end_headers()
                    return

                if mode == "302":
                    self.send_response(302)
                    self.send_header("Location", redirect_target)
                    self.end_headers()
                    return

                if mode == "500":
                    self.send_response(500)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(b'{"error":"simulated downstream failure"}')
                    return

                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"ok":true}')

        self._server = _ReusableTCPServer((host, port), Handler)
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}/hook"

    @property
    def host_port(self) -> str:
        return f"{self.host}:{self.port}"

    def start(self) -> "MockWebhookReceiver":
        self._thread.start()
        return self

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    def clear(self) -> None:
        with self._lock:
            self.requests.clear()

    @staticmethod
    def verify_hmac(secret: str, request_record: Dict[str, Any]) -> bool:
        ts = request_record["headers"].get("x-oe-webhook-timestamp", "")
        sig = request_record["headers"].get("x-oe-webhook-signature", "")
        raw_body: bytes = request_record["raw_body"]
        expected_hex = hmac.new(
            secret.encode("utf-8"),
            f"{ts}.".encode("utf-8") + raw_body,
            hashlib.sha256,
        ).hexdigest()
        return hmac.compare_digest(sig, f"sha256={expected_hex}")


class InternalCanaryServer:
    """Listens on 127.0.0.1 to detect whether any SSRF request ever touches it."""

    def __init__(self, host: str = "127.0.0.1", port: int = 0) -> None:
        self.host = host
        self.hit_count = 0
        self._lock = threading.Lock()
        parent = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def _hit(self) -> None:
                with parent._lock:
                    parent.hit_count += 1
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"CANARY_HIT")

            def do_GET(self) -> None:
                self._hit()

            def do_POST(self) -> None:
                self._hit()

        self._server = _ReusableTCPServer((host, port), Handler)
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}/internal-secret"

    def start(self) -> "InternalCanaryServer":
        self._thread.start()
        return self

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    def reset(self) -> None:
        with self._lock:
            self.hit_count = 0


class MockOpenAICompatibleServer:
    """Simulates local Ollama / vLLM `/v1/chat/completions` with tool calling."""

    def __init__(self, host: str = "127.0.0.1", port: int = 0) -> None:
        self.host = host
        self.mode: str = "ok"  # 'ok' | 'tool_call_volume' | 'tool_call_schedule' | '503' | 'timeout'
        self.timeout_sleep: float = 3.0
        self.custom_content: Optional[str] = None
        self.requests: List[Dict[str, Any]] = []
        self._lock = threading.Lock()
        parent = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                raw_body = self.rfile.read(length) if length > 0 else b""
                raw_text = raw_body.decode("utf-8", errors="replace")
                try:
                    payload = json.loads(raw_text)
                except Exception:
                    payload = {}

                with parent._lock:
                    parent.requests.append(
                        {
                            "path": self.path,
                            "headers": {k.lower(): v for k, v in self.headers.items()},
                            "raw_text": raw_text,
                            "json": payload,
                        }
                    )
                    mode = parent.mode
                    sleep_sec = parent.timeout_sleep
                    custom_content = parent.custom_content

                if mode == "timeout":
                    time.sleep(sleep_sec)
                    self.send_response(504)
                    self.end_headers()
                    return

                if mode == "503":
                    self.send_response(503)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(b'{"error":{"message":"Model backend overloaded"}}')
                    return

                if mode == "tool_call_volume":
                    resp = {
                        "id": "chatcmpl-qa-tool-1",
                        "object": "chat.completion",
                        "model": payload.get("model", "llama3.1:8b"),
                        "choices": [
                            {
                                "index": 0,
                                "finish_reason": "tool_calls",
                                "message": {
                                    "role": "assistant",
                                    "content": "Executing lab volume template via local Ollama tool call.",
                                    "tool_calls": [
                                        {
                                            "id": "call_qa_vol_1",
                                            "type": "function",
                                            "function": {
                                                "name": "run_analytics_template",
                                                "arguments": json.dumps(
                                                    {"template_code": "REPORT_LAB_VOLUME", "params": {"days": 30}}
                                                ),
                                            },
                                        }
                                    ],
                                },
                            }
                        ],
                    }
                elif mode == "tool_call_schedule":
                    resp = {
                        "id": "chatcmpl-qa-tool-2",
                        "object": "chat.completion",
                        "model": payload.get("model", "llama3.1:8b"),
                        "choices": [
                            {
                                "index": 0,
                                "finish_reason": "tool_calls",
                                "message": {
                                    "role": "assistant",
                                    "content": "Drafting schedule via Ollama tool call.",
                                    "tool_calls": [
                                        {
                                            "id": "call_qa_sch_1",
                                            "type": "function",
                                            "function": {
                                                "name": "propose_schedule",
                                                "arguments": json.dumps(
                                                    {
                                                        "name": "Ollama Weekly TAT",
                                                        "template_code": "REPORT_TAT_SUMMARY",
                                                        "cron_expr": "0 8 * * 1",
                                                        "timezone": "UTC",
                                                    }
                                                ),
                                            },
                                        }
                                    ],
                                },
                            }
                        ],
                    }
                else:
                    resp = {
                        "id": "chatcmpl-qa-ok",
                        "object": "chat.completion",
                        "model": payload.get("model", "llama3.1:8b"),
                        "choices": [
                            {
                                "index": 0,
                                "finish_reason": "stop",
                                "message": {
                                    "role": "assistant",
                                    "content": custom_content or "Acknowledged by Mock OpenAI-compatible Server.",
                                },
                            }
                        ],
                    }

                encoded = json.dumps(resp).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

        self._server = _ReusableTCPServer((host, port), Handler)
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}/v1"

    def start(self) -> "MockOpenAICompatibleServer":
        self._thread.start()
        return self

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    def clear(self) -> None:
        with self._lock:
            self.requests.clear()
