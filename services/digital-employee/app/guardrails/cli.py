"""Host emergency CLI for the guardrails (run inside the DE api container by ~/astai-trial/guard-admin.sh):

    python -m app.guardrails.cli status
    python -m app.guardrails.cli unsuspend <login>       lift the current suspension (strike count kept)
    python -m app.guardrails.cli reset <login>           lift the suspension AND zero the strike count
    python -m app.guardrails.cli unsuspend-demo          lift + zero every DEMO login

It talks to the database directly through GuardStore, so every change writes the hash-chained guard_event row (and the oe_audit mirror when configured),
exactly like the admin API.  The actor is recorded as "cli:<host user>" (GUARD_CLI_ACTOR).  Login names are matched ignoring case.  No secrets are printed.
"""
from __future__ import annotations

import json
import os
import re
import sys
from typing import Any, Dict, List, Optional

from app.core.auth import AgentUserContext
from app.core.config import Settings, get_settings

_LOGIN_RE = re.compile(r"^[A-Za-z0-9_.@\-]{1,128}$")
USAGE = "usage: guard-admin.sh unsuspend <user> | reset <user> | unsuspend-demo | status"


class CliError(Exception):
    pass


def _admin_ctx() -> AgentUserContext:
    actor = re.sub(r"[^A-Za-z0-9_.@\-]", "", os.environ.get("GUARD_CLI_ACTOR", "") or "host")[:60] or "host"
    return AgentUserContext(user_id="cli", login_name=f"cli:{actor}", roles=["Global Administrator"], lab_units=[], locale="en")


def run(argv: List[str], settings: Optional[Settings] = None, db=None) -> Dict[str, Any]:
    from app.guardrails.store import GuardStore
    if not argv:
        raise CliError(USAGE)
    cmd, args = argv[0], argv[1:]
    s = settings or get_settings()
    own = db is None
    if own:
        from app.audit.oe_audit import init_oe_audit
        from app.db.session import init_db_manager
        mgr = init_db_manager(s)
        init_oe_audit(s)
        db = mgr.create_session()
    try:
        store, ctx = GuardStore(s), _admin_ctx()
        if cmd == "status":
            if args:
                raise CliError(USAGE)
            on = bool(s.guard_llm_judge)
            return {"judge": {"enabled": on, "active": on and s.llm_provider == "azure_openai", "model": (s.guard_llm_judge_model or s.llm_model) if on else ""},
                    "suspensions": store.list_suspensions(db, active_only=False)}
        if cmd == "unsuspend-demo":
            if args:
                raise CliError(USAGE)
            return store.unlock_demo(db, ctx)
        if cmd in ("unsuspend", "reset"):
            if len(args) != 1 or not _LOGIN_RE.match(args[0]):
                raise CliError(USAGE + "  (login: letters, digits, _ . @ - only)")
            row = store._row(db, args[0])
            login = row.login_name if row is not None else args[0]
            res = store.unsuspend(db, ctx, login, reset=(cmd == "reset"), reason="host CLI emergency " + cmd)
            if cmd == "reset" and res.get("found"):
                res["strike_count"] = 0
            return res
        raise CliError(USAGE)
    finally:
        if own:
            db.close()


def main(argv: Optional[List[str]] = None) -> int:
    try:
        out = run(list(sys.argv[1:] if argv is None else argv))
    except CliError as e:
        print(str(e), file=sys.stderr)
        return 2
    print(json.dumps(out, ensure_ascii=False, default=str, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
