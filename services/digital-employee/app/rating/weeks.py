"""ISO week in Asia/Taipei.  The week starts Monday 00:00 Taipei time; the label is ISO year-week, e.g. 2026-W50.  Always computed on the server."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Tuple

_FALLBACK = timezone(timedelta(hours=8))          # Asia/Taipei has had no DST since 1979, so a fixed +08:00 is exact if tzdata is missing
_WEEK_RE = re.compile(r"^(\d{4})-W(0[1-9]|[1-4]\d|5[0-3])$")


def tzinfo(name: str = "Asia/Taipei"):
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception:                              # noqa: BLE001
        return _FALLBACK


def iso_week(now: datetime, tz: str = "Asia/Taipei") -> str:
    """now (timezone-aware, any zone; naive is taken as UTC) -> '2026-W50' in the given zone."""
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    y, w, _ = now.astimezone(tzinfo(tz)).isocalendar()
    return f"{y}-W{w:02d}"


def week_bounds(week: str, tz: str = "Asia/Taipei") -> Tuple[datetime, datetime]:
    """(Monday 00:00 inclusive, next Monday 00:00 exclusive) of the week, in the zone."""
    m = _WEEK_RE.match(week)
    if not m:
        raise ValueError("bad week label")
    start = datetime.fromisocalendar(int(m.group(1)), int(m.group(2)), 1).replace(tzinfo=tzinfo(tz))
    return start, start + timedelta(days=7)


def valid_week(week: str) -> bool:
    if not isinstance(week, str) or not _WEEK_RE.match(week):
        return False
    try:
        week_bounds(week)
        return True
    except ValueError:
        return False


def week_range(a: str, b: str) -> list:
    """Inclusive list of week labels a..b (max 106 weeks)."""
    s, _ = week_bounds(a)
    e, _ = week_bounds(b)
    out, cur = [], s
    while cur <= e and len(out) < 106:
        out.append(iso_week(cur))
        cur += timedelta(days=7)
    return out
