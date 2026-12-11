"""Session-superseded admin alert (new file; mounted by one include_router line in app/main.py - see deploy/login-audit-package).

  POST /internal/guard/session-alert    machine endpoint for the access-gateway sidecar (header X-Guard-Token, same protection and token as
                                        /internal/guard/status; NOT reachable through the bridge prefix /internal/v1).
The alert is an ordinary guard alert row (category `session_superseded`, strike_no 0): it shows up in GET /internal/v1/admin/guard/alerts - the same place
as the prompt-abuse alerts - and can be cleared the same way.  Content: account, old IP, new IP, time.  Never a session id or cookie.
The gateway treats any failure here as non-fatal (fail-open); nothing in this module changes suspension state.
"""
from __future__ import annotations

import hmac
import re
from datetime import datetime
from typing import Any, Dict

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.errors import AgentError
from app.db.session import get_db
from app.guardrails.deps import get_store
from app.guardrails.models import GuardStrike
from app.guardrails.store import GuardStore

router = APIRouter(prefix="/internal/guard")
CATEGORY = "session_superseded"
KINDS = {"session_superseded", "account_locked", "login_throttle", "mfa_throttle"}          # OWC1-03: the gateway also reports a login lockout here (same admin alert list, no outside delivery)
_CLEAN = re.compile(r"[^0-9A-Za-z:.\-_ T+Z]")


class SessionAlertBody(BaseModel):
    login: str = Field(..., min_length=1, max_length=128)
    old_ip: str = Field(default="", max_length=64)
    new_ip: str = Field(default="", max_length=64)
    ts: str = Field(default="", max_length=40)
    kind: str = Field(default=CATEGORY, max_length=48)
    until: str = Field(default="", max_length=40)


@router.post("/session-alert")
async def session_alert(body: SessionAlertBody, x_guard_token: str = Header(default=""), db: Session = Depends(get_db), settings: Settings = Depends(get_settings),
                        store: GuardStore = Depends(get_store)) -> Dict[str, Any]:
    tok = settings.guard_status_token
    if not tok or not hmac.compare_digest(x_guard_token.encode(), tok.encode()):
        raise AgentError(code="UNAUTHORIZED", status_code=401, message="Invalid guard token.", localized_message="防護狀態查詢憑證無效。")
    old_ip, new_ip, at, until = (_CLEAN.sub("", v)[:64] for v in (body.old_ip, body.new_ip, body.ts, body.until))
    now = store.clock()
    category = body.kind if body.kind in KINDS else CATEGORY
    if category == "account_locked":
        excerpt = f"account locked after repeated failed sign-ins | last_ip={new_ip or '?'} | until={until or '?'} | at={at or now.isoformat()}"[:200]
    elif category == "login_throttle":
        excerpt = f"administrator account under repeated failed sign-ins: progressive delay active | last_ip={new_ip or '?'} | at={at or now.isoformat()}"[:200]
    elif category == "mfa_throttle":
        excerpt = f"repeated wrong second-factor codes: attempts delayed | last_ip={new_ip or '?'} | at={at or now.isoformat()}"[:200]
    else:
        excerpt = f"signed in elsewhere | old_ip={old_ip or '?'} | new_ip={new_ip or '?'} | at={at or now.isoformat()}"[:200]
    row = GuardStrike(created_at=now, login_name=body.login.strip(), user_id="", strike_no=0, category=category, rule_score=0.0, clf_score=0.0, rule_ids=[], msg_hash="",
                      excerpt=excerpt, locale="en", suspension_seconds=0, suspended_until=None, week_rule_triggered=False, week_ban_applied=False, is_demo=store.is_demo(body.login))
    db.add(row)
    db.flush()
    store._event(db, category, body.login.strip(), "access-gateway", {"alert_id": row.id, "old_ip": old_ip, "new_ip": new_ip, "at": at, **({"until": until} if until else {})})
    db.commit()
    return {"ok": True, "id": row.id, "created_at": datetime.fromisoformat(now.isoformat()).isoformat()}
