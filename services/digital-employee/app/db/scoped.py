"""M3: run clinlims reads as the logged-in user.

Inside ONE transaction: SET TRANSACTION READ ONLY; SET LOCAL statement_timeout; SET LOCAL ROLE <scoped role>;
SELECT set_config('app.user_id'|'app.lab_units'|'app.login_name', ..., true).  The de_scope views read app.user_id (fail-closed when empty)
and the login role itself (oe_agent_ro, NOINHERIT) has no table privilege, so a query issued without the role switch simply fails.
"""
from __future__ import annotations

import re
from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import Engine, text
from sqlalchemy.engine import Connection

from app.core.auth import AgentUserContext
from app.core.config import Settings

_ROLE_RE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")


def scope_all_flag(user_ctx: AgentUserContext) -> str:
    """'ALL' = request the whole-hospital view.  The DATABASE decides whether it is honoured (admin / de_scope.all_scope_logins)."""
    return "ALL" if user_ctx.scope_all else ""


@contextmanager
def scoped_connection(engine: Engine, user_ctx: AgentUserContext, settings: Settings, timeout_ms: int) -> Iterator[Connection]:
    with engine.connect() as conn:
        with conn.begin():
            if engine.dialect.name == "postgresql":
                role = (settings.de_scoped_role or "").strip()
                conn.execute(text("SET TRANSACTION READ ONLY"))
                conn.execute(text(f"SET LOCAL statement_timeout = '{int(timeout_ms)}ms'"))
                if role:
                    if not _ROLE_RE.match(role):
                        raise ValueError("invalid DE_SCOPED_ROLE")
                    conn.execute(text(f'SET LOCAL ROLE "{role}"'))
                conn.execute(
                    text("SELECT set_config('app.user_id', :u, true), set_config('app.lab_units', :l, true), "
                         "set_config('app.login_name', :n, true)"),
                    {"u": str(user_ctx.user_id or ""), "l": scope_all_flag(user_ctx), "n": str(user_ctx.login_name or "")[:80]},
                )
            yield conn
