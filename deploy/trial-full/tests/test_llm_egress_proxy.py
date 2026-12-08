"""llm_egress_proxy.py 的白名單行為測試（不連外網）。執行：python deploy/trial-full/tests/test_llm_egress_proxy.py"""
import os, socket, subprocess, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
os.environ["EGRESS_ALLOW_HOSTS"] = "example-res.services.ai.azure.com,.openai.azure.com"
import llm_egress_proxy as m  # noqa: E402
res = {
    "exact host:443 allowed": m.allowed("example-res.services.ai.azure.com", 443),
    "suffix host:443 allowed": m.allowed("x.openai.azure.com", 443),
    "trailing dot normalised": m.allowed("example-res.services.ai.azure.com.", 443),
    "other host denied": not m.allowed("evil.example.com", 443),
    "lookalike denied": not m.allowed("example-res.services.ai.azure.com.evil.com", 443),
    "bare suffix domain denied": not m.allowed("openai.azure.com", 443),
    "non-443 denied": not m.allowed("example-res.services.ai.azure.com", 80),
}
env = dict(os.environ, EGRESS_LISTEN="127.0.0.1:18731")
p = subprocess.Popen([sys.executable, os.path.join(HERE, "..", "llm_egress_proxy.py")], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
time.sleep(1.5)
def send(raw):
    c = socket.create_connection(("127.0.0.1", 18731), 5); c.sendall(raw); r = c.recv(100); c.close(); return r.split(b"\r\n")[0]
try:
    res["CONNECT denied host -> 403"] = b" 403 " in send(b"CONNECT evil.example.com:443 HTTP/1.1\r\nHost: x\r\n\r\n")
    res["CONNECT allowed host wrong port -> 403"] = b" 403 " in send(b"CONNECT x.openai.azure.com:22 HTTP/1.1\r\n\r\n")
    res["plain GET -> 405"] = b" 405 " in send(b"GET http://example.com/ HTTP/1.1\r\n\r\n")
finally:
    p.terminate()
for k, v in res.items(): print("PASS" if v else "FAIL", k)
sys.exit(0 if all(res.values()) else 1)
