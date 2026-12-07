"""loader 安全閘（SIM-INGEST-13）：在建立任何連線前檢查，全部滿足才放行。"""
import os

from sqlalchemy.engine import make_url

ALLOWED_HOSTS = {"127.0.0.1", "localhost", "db.openelis.org"}
ALLOWED_DBS = {"clinlims", "clinlims_sim"}
ACC_PREFIX = "SIM26-"


class SafetyError(RuntimeError):
    pass


def check_gate(dsn: str) -> None:
    url = make_url(dsn)
    if url.host not in ALLOWED_HOSTS:
        raise SafetyError(f"host {url.host!r} not in allowlist {sorted(ALLOWED_HOSTS)}")
    if url.database not in ALLOWED_DBS:
        raise SafetyError(f"database {url.database!r} not in allowlist {sorted(ALLOWED_DBS)}")
    if os.environ.get("LABSIM_ALLOW_LOAD") != "1":
        raise SafetyError("LABSIM_ALLOW_LOAD=1 is required")
