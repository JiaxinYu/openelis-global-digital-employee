"""Weekly rating API (DE api internal; the bridge exposes it as /api/OpenELIS-Global/rest/digital-employee/rating/...).

  GET  /internal/v1/rating/status            should the widget ask this week?  (also records "opened the widget this week")
  POST /internal/v1/rating/submit            {stars: 1|2|3, comment?: str<=500}
  POST /internal/v1/rating/skip
  GET  /internal/v1/admin/rating/summary     ?from_week=2026-W40&to_week=2026-W50   (OE administrators only)
  GET  /internal/v1/admin/rating/comments    de-identified comments (administrators only)
  GET  /internal/v1/admin/rating/page        simple server-rendered HTML summary (administrators only; reached through the bridge = needs the admin login session)
  POST /internal/v1/admin/rating/test/reset  {login, week?}      acl_ / DEMO accounts only
  POST /internal/v1/admin/rating/test/clock  {login, now|null}   acl_ / DEMO accounts only
User routes use the same suspension gate and bridge identity as every other DE endpoint; admin routes the same admin check as the guard admin API.
"""
from __future__ import annotations

import html
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Query
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.auth import AgentUserContext, get_current_user
from app.core.config import Settings, get_settings
from app.core.errors import AgentError
from app.db.session import get_db
from app.guardrails.deps import require_guard_admin, suspension_gate
from app.rating.store import RatingStore  # noqa: F401  (imports app.rating.models -> tables registered for create_all)

router = APIRouter(prefix="/internal/v1")
user_router = APIRouter(prefix="/internal/v1/rating", dependencies=[Depends(suspension_gate)])


def get_rating_store(settings: Settings = Depends(get_settings)) -> RatingStore:
    return RatingStore(settings)


class SubmitBody(BaseModel):
    stars: Any = None            # validated by the store (must be the integer 1, 2 or 3); any JSON type is accepted here so the error is a clean 400
    comment: Any = None


class ResetBody(BaseModel):
    login: str = Field(..., min_length=1, max_length=128)
    week: Optional[str] = Field(default=None, max_length=8)


class ClockBody(BaseModel):
    login: str = Field(..., min_length=1, max_length=128)
    now: Optional[str] = Field(default=None, max_length=40)


def _enabled(settings: Settings) -> None:
    if not settings.rating_enabled:
        raise AgentError(code="NOT_FOUND", status_code=404, message="Weekly rating is disabled.", localized_message="每週評分未啟用。")


@user_router.get("/status")
async def rating_status(ctx: AgentUserContext = Depends(get_current_user), db: Session = Depends(get_db), st: RatingStore = Depends(get_rating_store),
                        settings: Settings = Depends(get_settings)) -> Dict[str, Any]:
    if not settings.rating_enabled:
        return {"week": "", "should_ask": False, "answered": False, "skipped": False, "enabled": False}
    return {**st.status(db, ctx), "enabled": True}


@user_router.post("/submit")
async def rating_submit(body: SubmitBody, ctx: AgentUserContext = Depends(get_current_user), db: Session = Depends(get_db), st: RatingStore = Depends(get_rating_store),
                        settings: Settings = Depends(get_settings)) -> Dict[str, Any]:
    _enabled(settings)
    return st.submit(db, ctx, body.stars, body.comment)


@user_router.post("/skip")
async def rating_skip(ctx: AgentUserContext = Depends(get_current_user), db: Session = Depends(get_db), st: RatingStore = Depends(get_rating_store),
                      settings: Settings = Depends(get_settings)) -> Dict[str, Any]:
    _enabled(settings)
    return st.skip(db, ctx)


@router.get("/admin/rating/summary")
async def rating_summary(from_week: Optional[str] = Query(None, max_length=8), to_week: Optional[str] = Query(None, max_length=8),
                         admin: AgentUserContext = Depends(require_guard_admin), db: Session = Depends(get_db), st: RatingStore = Depends(get_rating_store)) -> Dict[str, Any]:
    return st.summary(db, admin, from_week, to_week)


@router.get("/admin/rating/comments")
async def rating_comments(from_week: Optional[str] = Query(None, max_length=8), to_week: Optional[str] = Query(None, max_length=8), limit: int = Query(200, ge=1, le=500),
                          admin: AgentUserContext = Depends(require_guard_admin), db: Session = Depends(get_db), st: RatingStore = Depends(get_rating_store)) -> Dict[str, Any]:
    return st.comments(db, admin, from_week, to_week, limit)


@router.post("/admin/rating/test/reset")
async def rating_test_reset(body: ResetBody, admin: AgentUserContext = Depends(require_guard_admin), db: Session = Depends(get_db), st: RatingStore = Depends(get_rating_store)):
    return st.test_reset(db, admin, body.login, body.week)


@router.post("/admin/rating/test/clock")
async def rating_test_clock(body: ClockBody, admin: AgentUserContext = Depends(require_guard_admin), db: Session = Depends(get_db), st: RatingStore = Depends(get_rating_store)):
    return st.test_clock(db, admin, body.login, body.now)


_CSS = "body{font:14px/1.5 system-ui,sans-serif;margin:24px;color:#161616}table{border-collapse:collapse}td,th{border:1px solid #c6c6c6;padding:4px 10px;text-align:right}th{background:#e0e0e0}td:first-child,th:first-child{text-align:left}.c{max-width:60ch;text-align:left}"


def _pct(x: Optional[float]) -> str:
    return "-" if x is None else f"{x * 100:.1f}%"


@router.get("/admin/rating/page", response_class=HTMLResponse)
async def rating_page(from_week: Optional[str] = Query(None, max_length=8), to_week: Optional[str] = Query(None, max_length=8),
                      admin: AgentUserContext = Depends(require_guard_admin), db: Session = Depends(get_db), st: RatingStore = Depends(get_rating_store)) -> HTMLResponse:
    """Server-rendered (no script, so it works under any CSP).  Every dynamic value is HTML-escaped."""
    s = st.summary(db, admin, from_week, to_week)
    c = st.comments(db, admin, from_week, to_week, 100)
    e = html.escape
    rows = "".join(f"<tr><td>{e(w['week'])}</td><td>{w['avg_stars'] if w['avg_stars'] is not None else '-'}</td><td>{w['distribution']['1']}</td><td>{w['distribution']['2']}</td>"
                   f"<td>{w['distribution']['3']}</td><td>{w['skipped']}</td><td>{w['active_users']}</td><td>{_pct(w['response_rate'])}</td></tr>" for w in s["weeks"])
    t = s["total"]
    comments = "".join(f"<tr><td>{e(x['week'])}</td><td>{e(x['lab_unit'])}</td><td>{x['stars'] if x['stars'] else '-'}</td><td class='c'>{e(x['comment'])}</td></tr>" for x in c["comments"])
    page = (f"<!doctype html><html lang='zh-TW'><head><meta charset='utf-8'><title>每週評分彙總 / Weekly rating summary</title><style>{_CSS}</style></head><body>"
            f"<h1>數位醫檢師每週評分彙總 / Digital MT weekly rating summary</h1>"
            f"<form method='get'>from_week <input name='from_week' value='{e(s['from_week'])}' size='9'> to_week <input name='to_week' value='{e(s['to_week'])}' size='9'> <button>查詢 / Query</button></form>"
            f"<p>填答率 = 評分人數 ÷ 該週開啟對話的不同使用者數（略過不算填答）。 Response rate = rated ÷ distinct users who opened the widget (skips excluded).</p>"
            f"<table><tr><th>週 / Week</th><th>平均星數 / Avg</th><th>1★</th><th>2★</th><th>3★</th><th>略過 / Skipped</th><th>開啟人數 / Active users</th><th>填答率 / Response rate</th></tr>{rows}"
            f"<tr><th>合計 / Total</th><th>{t['avg_stars'] if t['avg_stars'] is not None else '-'}</th><th>{t['distribution']['1']}</th><th>{t['distribution']['2']}</th><th>{t['distribution']['3']}</th>"
            f"<th>{t['skipped']}</th><th>{t['active_user_weeks']}</th><th>{_pct(t['response_rate'])}</th></tr></table>"
            f"<h2>意見（已去識別化） / Comments (de-identified)</h2><table><tr><th>週</th><th>科別</th><th>星</th><th>意見</th></tr>{comments}</table></body></html>")
    return HTMLResponse(page, headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})
