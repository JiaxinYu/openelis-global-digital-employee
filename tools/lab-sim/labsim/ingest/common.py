"""解析器共用：結果容器、時間解析、通用檢查。"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from ..catalog import ALL_CODES, CULTURES

FUTURE_TOL = timedelta(seconds=60)
MICRO_CODES = {c[0] for c in CULTURES}


@dataclass
class ParseResult:
    accepted: list = field(default_factory=list)
    issues: list = field(default_factory=list)
    duplicates: int = 0

    def issue(self, reason, disposition, source, ordinal, accession=None, test=None, detail=""):
        self.issues.append(dict(reason=reason, disposition=disposition, file=source, ordinal=ordinal,
                                accession=accession, test=test, detail=detail, error_code=reason))

    def extend(self, other):
        self.accepted += other.accepted
        self.issues += other.issues
        self.duplicates += other.duplicates


def tzinfo(tz: str):
    sign = -1 if tz.startswith("-") else 1
    hh, mm = tz.lstrip("+-").split(":")
    return timezone(sign * timedelta(hours=int(hh), minutes=int(mm)))


def iso(dt):
    return dt.isoformat(timespec="seconds") if dt else None


def parse_compact(s: str, tz: str):
    """YYYYMMDDHHMMSS[±HHMM]；無偏移時採宣告 tz。"""
    if not s:
        return None
    off = None
    if len(s) > 14:
        off = s[14:]
        s = s[:14]
    dt = datetime.strptime(s, "%Y%m%d%H%M%S")
    if off:
        tzo = tzinfo(off[:3] + ":" + off[3:])
    else:
        tzo = tzinfo(tz)
    return dt.replace(tzinfo=tzo)


def expected_unit(code):
    ent = ALL_CODES.get(code)
    return ent[1]["unit"] if ent else None


def time_problem(collected, received, analyzed, reported, header_ts):
    """回傳 TZ_SKEW / TIME_INVERSION / None。"""
    ts = [x for x in (collected, received, analyzed, reported) if x]
    if header_ts and any(x > header_ts + FUTURE_TOL for x in ts):
        return "TZ_SKEW"
    if collected and received and received < collected:
        return "TIME_INVERSION"
    if received and analyzed and analyzed < received:
        return "TIME_INVERSION"
    if reported and received and reported < received:
        return "TIME_INVERSION"
    if analyzed and reported and reported < analyzed:
        return "TIME_INVERSION"
    return None


def state_of(value, reported):
    if value is None or value == "":
        return "pending_analysis"
    return "reported" if reported else "validating"
