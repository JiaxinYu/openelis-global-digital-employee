"""oe-full：數位員工 → 雲端 LLM 的出站 CONNECT proxy（只放行白名單主機的 443）。

為什麼需要：box 的 docker bridge 容器沒有對外 DNS / 路由（FORWARD 被擋，host 用 fake-IP DNS + 透明代理），
digital-employee-api 容器連不到 Azure OpenAI。本程式以 `network_mode: host` 執行（流量等同 host 發出），
聽在 compose 網路的閘道位址（預設 172.20.9.1:3128），只接受 `CONNECT <白名單主機>:443`。
TLS 是容器內 httpx 與 Azure 端對端建立的，本程式只轉送位元組，看不到內容（含 API key），也不關閉憑證驗證。

環境變數：
  EGRESS_LISTEN       監聽位址，預設 172.20.9.1:3128
  EGRESS_ALLOW_HOSTS  逗號分隔白名單；以 "." 開頭代表後綴（.services.ai.azure.com）
  EGRESS_IDLE_SECONDS 連線閒置多久關閉，預設 300
  EGRESS_MAX_CONNECTIONS 同時連線上限，預設 32
"""
import os
import select
import socket
import socketserver
import sys
import threading
import time

LISTEN = os.environ.get("EGRESS_LISTEN", "172.20.9.1:3128")
ALLOW = [h.strip().lower() for h in os.environ.get(
    "EGRESS_ALLOW_HOSTS", ".services.ai.azure.com,.openai.azure.com").split(",") if h.strip()]
IDLE = float(os.environ.get("EGRESS_IDLE_SECONDS", "300"))
MAX_CONN = int(os.environ.get("EGRESS_MAX_CONNECTIONS", "32"))
_slots = threading.BoundedSemaphore(MAX_CONN)


def allowed(host: str, port: int) -> bool:
    host = host.lower().rstrip(".")
    if port != 443:
        return False
    return any(host.endswith(a) if a.startswith(".") else host == a for a in ALLOW)


class Handler(socketserver.BaseRequestHandler):
    def handle(self):
        if not _slots.acquire(blocking=False):  # 並行上限
            self.request.sendall(b"HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\n\r\n")
            return
        try:
            self._handle()
        finally:
            _slots.release()

    def _handle(self):
        c = self.request
        c.settimeout(15)  # CONNECT 標頭要在 15 秒內送完（防 slowloris）
        started = time.monotonic()
        buf = b""
        while b"\r\n\r\n" not in buf and len(buf) < 8192:
            if time.monotonic() - started > 15:
                return
            chunk = c.recv(4096)
            if not chunk:
                return
            buf += chunk
        head, _, rest = buf.partition(b"\r\n\r\n")
        parts = head.split(b"\r\n", 1)[0].decode("latin-1").split()
        if len(parts) < 2 or parts[0].upper() != "CONNECT":
            c.sendall(b"HTTP/1.1 405 Method Not Allowed\r\nContent-Length: 0\r\n\r\n")
            return
        host, _, port_s = parts[1].rpartition(":")
        try:
            port = int(port_s)
        except ValueError:
            port = -1
        if not allowed(host, port):
            print(f"DENY {parts[1]}", flush=True)
            c.sendall(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
            return
        try:
            u = socket.create_connection((host, port), timeout=15)
        except OSError as exc:
            print(f"FAIL {host}:{port} {type(exc).__name__}", flush=True)
            c.sendall(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
            return
        print(f"OPEN {host}:{port}", flush=True)
        c.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
        if rest:
            u.sendall(rest)
        c.settimeout(60)  # 轉送時 sendall 最多卡 60 秒（對端不讀就斷）
        u.settimeout(60)
        last = time.monotonic()
        try:
            while time.monotonic() - last < IDLE:
                r, _, _ = select.select([c, u], [], [], 10)
                for s in r:
                    data = s.recv(65536)
                    if not data:
                        return
                    (u if s is c else c).sendall(data)
                    last = time.monotonic()
        except OSError:
            pass
        finally:
            u.close()


class Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True


if __name__ == "__main__":
    h, _, p = LISTEN.rpartition(":")
    for attempt in range(60):  # compose 網路的閘道介面可能晚一點才出現
        try:
            srv = Server((h, int(p)), Handler)
            break
        except OSError as exc:
            print(f"bind {LISTEN} failed ({exc}); retry", flush=True)
            time.sleep(2)
    else:
        sys.exit(1)
    print(f"llm-egress listening on {LISTEN}; allow={ALLOW}", flush=True)
    srv.serve_forever()
