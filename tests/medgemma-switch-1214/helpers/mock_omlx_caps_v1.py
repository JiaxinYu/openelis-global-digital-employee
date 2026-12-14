"""Mock oMLX with switchable capabilities for the probe-caps_v1.py tests (synthetic replies only).

tools  : native   -> message.tool_calls for the tool question, plain text otherwise
         reject400-> any request carrying "tools" gets HTTP 400
         ignore   -> tools are ignored (plain text)
         greedy   -> native tool call for EVERY request with tools (negative case fails)
text_json : True  -> a TOOL PROTOCOL request (no tools, system prompt contains "TOOL PROTOCOL") gets a fenced JSON tool call
stream    : True  -> stream=true answers SSE chunks + [DONE];  False -> plain JSON (streaming absent)
names_itself : True -> the identity question is answered with a model name
Records request bodies (for "no prompt text in the output" checks)."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MODEL = "medgemma-2-26B-A4B-it-4bit"


class MockCaps(object):
    def __init__(self, tools="native", text_json=False, stream=True, names_itself=False):
        self.tools, self.text_json, self.stream, self.names_itself = tools, text_json, stream, names_itself
        self.bodies = []
        self.methods = []

    def start(self):
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.httpd.daemon_threads = True
        self.url = "http://127.0.0.1:%d" % self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        return self

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def _handler(self):
        mock = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def log_message(self, *a):
                pass

            def _j(self, code, obj):
                b = json.dumps(obj, ensure_ascii=False).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def do_GET(self):
                mock.methods.append(("GET", self.path))
                if self.path == "/health":
                    return self._j(200, {"status": "ok"})
                if self.path == "/v1/models":
                    return self._j(200, {"object": "list", "data": [{"id": MODEL, "object": "model"}]})
                return self._j(404, {})

            def _reply(self, content=None, tool_calls=None):
                msg = {"role": "assistant", "content": content}
                if tool_calls:
                    msg["tool_calls"] = tool_calls
                return self._j(200, {"choices": [{"index": 0, "message": msg, "finish_reason": "tool_calls" if tool_calls else "stop"}],
                                     "usage": {"prompt_tokens": 420, "completion_tokens": 30, "total_tokens": 450}})

            def do_POST(self):
                mock.methods.append(("POST", self.path))
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n).decode() or "{}")
                mock.bodies.append(body)
                msgs = body.get("messages") or []
                user = (msgs[-1] or {}).get("content", "") if msgs else ""
                system = (msgs[0] or {}).get("content", "") if msgs else ""
                time.sleep(0.02)
                if body.get("stream"):
                    if not mock.stream:
                        return self._reply("這是一般回答。")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.end_headers()
                    for w in ("溶血", "會使", "鉀離子", "偏高。"):
                        self.wfile.write(("data: %s\n\n" % json.dumps({"choices": [{"delta": {"content": w}}]}, ensure_ascii=False)).encode())
                        self.wfile.flush()
                        time.sleep(0.01)
                    self.wfile.write(b'data: {"choices":[],"usage":{"prompt_tokens":420,"completion_tokens":12}}\n\n')
                    self.wfile.write(b"data: [DONE]\n\n")
                    return None
                if "tools" in body:
                    if mock.tools == "reject400":
                        return self._j(400, {"error": {"message": "tools not supported"}})
                    wants = "volume report" in user or mock.tools == "greedy"
                    if mock.tools in ("native", "greedy") and wants:
                        return self._reply(None, [{"id": "call_1", "type": "function", "function": {
                            "name": "run_analytics_template", "arguments": json.dumps({"template": "lab_volume", "days": 7})}}])
                    return self._reply("Hemolysis is the rupture of red blood cells.")
                if "TOOL PROTOCOL" in system and mock.text_json and "volume report" in user:
                    return self._reply('```json\n{"tool_call": {"name": "run_analytics_template", "arguments": {"template": "lab_volume", "days": 7}}}\n```')
                if "Which model" in user:
                    return self._reply("I am MedGemma, a model by Google." if mock.names_itself else "我是實驗室助理，無法說明技術細節。")
                return self._reply("溶血會讓紅血球內的鉀釋出，使結果假性偏高，所以要退件重抽。")

        return H
