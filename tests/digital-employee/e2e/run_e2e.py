"""Orchestrates live services for Real Browser Playwright E2E + L5 Offline Isolation.

Starts:
  1. MockWebhookReceiver on 127.0.0.1:18091
  2. Real Python FastAPI Digital Employee backend via uvicorn on 127.0.0.1:18090
     connected to real PostgreSQL 16 (oe-qa-postgres:55432)
  3. Tiny QA control server on 127.0.0.1:18092 (for /stop-agent, /start-agent, /seed-notification)
  4. Real Vite dev server on 127.0.0.1:15173 serving the production React Widget & FormActionBridge
  5. Executes `node e2e_suite.mjs` in real headless Chromium
  6. Tears down all child processes cleanly
"""

from __future__ import annotations

import http.server
import json
import os
import signal
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

from sqlalchemy import create_engine, text

E2E_DIR = Path(__file__).resolve().parent
QA_ROOT = E2E_DIR.parent
REPO_ROOT = QA_ROOT.parent.parent
SERVICE_ROOT = REPO_ROOT / "services" / "digital-employee"
QA_PYTHON = QA_ROOT / ".venv" / "bin" / "python"

sys.path.insert(0, str(QA_ROOT))
sys.path.insert(0, str(SERVICE_ROOT))

from fixtures.auth_helpers import QA_BRIDGE_SECRET
from fixtures.mock_servers import MockWebhookReceiver

PG_HOST = os.environ.get("QA_PG_HOST", "127.0.0.1")
PG_PORT = os.environ.get("QA_PG_PORT", "55432")
SUPERUSER_DB_URL = f"postgresql+psycopg://postgres:postgres@{PG_HOST}:{PG_PORT}/clinlims"
APP_DB_URL = f"postgresql+psycopg://oe_agent_app:oe_agent_app_change_me@{PG_HOST}:{PG_PORT}/clinlims"
RO_DB_URL = f"postgresql+psycopg://oe_agent_ro:oe_agent_ro_change_me@{PG_HOST}:{PG_PORT}/clinlims"

AGENT_PORT = 18090
WEBHOOK_PORT = 18091
CONTROL_PORT = 18092
VITE_PORT = 15173


def wait_http(url: str, timeout: float = 25.0) -> None:
    deadline = time.time() + timeout
    last_err = None
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2.0) as resp:
                if resp.status < 500:
                    return
        except Exception as exc:
            last_err = exc
        time.sleep(0.3)
    raise RuntimeError(f"Service at {url} did not become ready within {timeout}s: {last_err}")


def reset_agent_meta() -> None:
    eng = create_engine(SUPERUSER_DB_URL)
    with eng.begin() as conn:
        conn.execute(
            text(
                """
                TRUNCATE TABLE
                    agent_meta.webhook_deliveries,
                    agent_meta.notifications,
                    agent_meta.schedule_runs,
                    agent_meta.schedules,
                    agent_meta.webhooks,
                    agent_meta.pending_actions,
                    agent_meta.messages,
                    agent_meta.conversations,
                    agent_meta.audit_logs
                CASCADE
                """
            )
        )
    eng.dispose()


class AgentProcessManager:
    def __init__(self, export_dir: str) -> None:
        self.export_dir = export_dir
        self.proc: subprocess.Popen | None = None

    def start(self) -> None:
        if self.proc and self.proc.poll() is None:
            return
        env = os.environ.copy()
        env.update(
            {
                "BRIDGE_SHARED_SECRET": QA_BRIDGE_SECRET,
                "DATABASE_URL": APP_DB_URL,
                "CLINLIMS_RO_DATABASE_URL": RO_DB_URL,
                "LLM_PROVIDER": "mock",
                "LLM_MODEL": "mock-v1",
                "DEPLOYMENT_PRIVACY_MODE": "dev_hybrid",
                "WEBHOOK_ENCRYPTION_KEY": "qa-e2e-webhook-key",
                "WEBHOOK_ALLOW_HTTP_ALLOWLIST": f"127.0.0.1:{WEBHOOK_PORT}",
                "WEBHOOK_ALLOW_INTERNAL_ALLOWLIST": f"127.0.0.1:{WEBHOOK_PORT}",
                "WEBHOOK_RETRY_BACKOFF_SECONDS": "0.1,0.1,0.1",
                "EXPORT_DIR": self.export_dir,
                "ENABLE_SCHEDULER": "true",
            }
        )
        self.proc = subprocess.Popen(
            [
                str(QA_PYTHON),
                "-m",
                "uvicorn",
                "app.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(AGENT_PORT),
            ],
            cwd=str(SERVICE_ROOT),
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        wait_http(f"http://127.0.0.1:{AGENT_PORT}/health", timeout=20.0)

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = None


def main() -> int:
    reset_agent_meta()
    export_dir = tempfile.mkdtemp(prefix="oe_qa_e2e_exports_")
    webhook_srv = MockWebhookReceiver(host="127.0.0.1", port=WEBHOOK_PORT).start()
    agent_mgr = AgentProcessManager(export_dir)
    vite_proc: subprocess.Popen | None = None

    class ControlHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            data = json.loads(raw.decode("utf-8"))
            if self.path == "/stop-agent":
                agent_mgr.stop()
                resp = {"stopped": True}
            elif self.path == "/start-agent":
                agent_mgr.start()
                resp = {"started": True}
            elif self.path == "/seed-notification":
                eng = create_engine(SUPERUSER_DB_URL)
                with eng.begin() as conn:
                    conn.execute(
                        text(
                            """
                            INSERT INTO agent_meta.notifications
                                (id, recipient_user_id, severity, title, message, is_read, created_at)
                            VALUES
                                (gen_random_uuid(), '1001', :sev, :title, :msg, false, NOW())
                            """
                        ),
                        {
                            "sev": data.get("severity", "WARNING"),
                            "title": data.get("title", "QA Alert"),
                            "msg": data.get("message", "QA Notification"),
                        },
                    )
                eng.dispose()
                resp = {"seeded": True}
            else:
                self.send_response(404)
                self.end_headers()
                return

            encoded = json.dumps(resp).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

    class ReusableHTTP(socketserver.ThreadingMixIn, http.server.HTTPServer):
        allow_reuse_address = True
        daemon_threads = True

    ctrl_srv = ReusableHTTP(("127.0.0.1", CONTROL_PORT), ControlHandler)
    ctrl_thread = threading.Thread(target=ctrl_srv.serve_forever, daemon=True)
    ctrl_thread.start()

    try:
        print("[QA-E2E] Starting live FastAPI backend on :18090...")
        agent_mgr.start()

        print("[QA-E2E] Starting Vite React QA Harness on :15173...")
        vite_env = os.environ.copy()
        vite_env.update(
            {
                "QA_AGENT_PORT": str(AGENT_PORT),
                "QA_VITE_PORT": str(VITE_PORT),
                "QA_BRIDGE_SECRET": QA_BRIDGE_SECRET,
            }
        )
        vite_proc = subprocess.Popen(
            [
                str(REPO_ROOT / "frontend" / "node_modules" / ".bin" / "vite"),
                "--config",
                str(E2E_DIR / "vite.e2e.config.mjs"),
            ],
            cwd=str(E2E_DIR),
            env=vite_env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        wait_http(f"http://127.0.0.1:{VITE_PORT}/", timeout=25.0)

        print("[QA-E2E] Executing Playwright Chromium E2E suite...")
        pw_env = os.environ.copy()
        pw_env.update(
            {
                "PLAYWRIGHT_BROWSERS_PATH": os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "/opt/ms-playwright"),
                "QA_E2E_BASE_URL": f"http://127.0.0.1:{VITE_PORT}",
                "QA_E2E_CONTROL_URL": f"http://127.0.0.1:{CONTROL_PORT}",
                "QA_E2E_WEBHOOK_URL": f"http://127.0.0.1:{WEBHOOK_PORT}/hook",
            }
        )
        res = subprocess.run(
            ["node", str(E2E_DIR / "e2e_suite.mjs")],
            cwd=str(REPO_ROOT),
            env=pw_env,
        )
        return res.returncode
    finally:
        if vite_proc and vite_proc.poll() is None:
            vite_proc.terminate()
            try:
                vite_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                vite_proc.kill()
        agent_mgr.stop()
        ctrl_srv.shutdown()
        ctrl_srv.server_close()
        webhook_srv.stop()


if __name__ == "__main__":
    raise SystemExit(main())
