"""時序模型：lognormal 各階段、尖峰、夜班、批次收件、停機窗、離群。"""
import math
from datetime import datetime, timedelta, timezone

from .catalog import HOUR_WEIGHTS

TZ = timezone(timedelta(hours=8))  # Asia/Taipei 本地時間（無 DST）


def is_night(dt: datetime) -> bool:
    return dt.hour >= 22 or dt.hour < 6


def lognormal_minutes(r, median: float, sigma: float) -> float:
    return median * math.exp(sigma * r.gauss(0.0, 1.0))


def sec(minutes: float) -> timedelta:
    return timedelta(seconds=max(1.0, minutes * 60.0))


def draw_arrival(r, anchor: datetime, days: int, flat: bool, tail: timedelta = timedelta(0)) -> datetime:
    """非齊次泊松：先選日（週末 ×0.5），再選時（尖峰權重；血氣平坦），分秒均勻。
    tail>0 時多一個「尾日」（第 days 天，只到 tail 為止），使快照時點之前持續有進件（拒絕抽樣，自然形成較少的尾日權重）。"""
    n = days + (1 if tail else 0)
    day_w = []
    for d in range(n):
        wd = (anchor + timedelta(days=d)).weekday()
        day_w.append(0.5 if wd >= 5 else 1.0)
    while True:
        d = r.choices(range(n), weights=day_w)[0]
        h = r.randrange(24) if flat else r.choices(range(24), weights=HOUR_WEIGHTS)[0]
        t = anchor + timedelta(days=d, hours=h, seconds=r.randrange(3600) + r.random())
        if t < anchor + timedelta(days=days) + tail:
            return t


def downtime_windows(r, anchor: datetime, days: int):
    wins = []
    weeks = max(1, days // 7)
    for w in range(weeks):
        for _ in range(r.choice([1, 2])):
            start = anchor + timedelta(days=7 * w + r.randrange(7), hours=r.randrange(7, 20), minutes=r.randrange(60))
            wins.append((start, start + timedelta(minutes=r.uniform(30, 90))))
    return wins


def next_batch_point(dt: datetime) -> datetime:
    base = dt.replace(minute=0, second=0, microsecond=0)
    for m in (0, 30, 60):
        cand = base + timedelta(minutes=m)
        if cand > dt:
            return cand
    return base + timedelta(hours=1)


def draw_phases(r, cat: dict, collected: datetime, stat: bool, ward_batch: bool, windows):
    """回傳 (received, analyzed_base, reported_base, outlier_phase|None)。"""
    m1, s1 = cat["ph"]
    m2, s2 = cat["ph2"]
    m3, s3 = cat["ph3"]
    scale = 0.5 if stat else 1.0
    # 報告階段：STAT 走優先通道（×0.35）、例行走批次放行（×1.15）；全 STAT 的血氣站不調整
    p3s = 1.0 if cat.get("stat_day", 0) >= 1.0 else (0.35 if stat else 1.15)
    outlier = None
    if r.random() < 0.02:
        outlier = r.choice([1, 2, 3])
    mult = {1: 1.0, 2: 1.0, 3: 1.0}
    if outlier:
        mult[outlier] = r.uniform(3, 8)

    if ward_batch and not stat:
        received = next_batch_point(collected + timedelta(seconds=r.random() * 600)) + timedelta(seconds=r.expovariate(1 / 180.0))
        if outlier == 1:
            received += sec(lognormal_minutes(r, m1, s1) * (mult[1] - 1))
    else:
        received = collected + sec(lognormal_minutes(r, m1, s1) * scale * mult[1])
    p2 = lognormal_minutes(r, m2, s2) * scale * mult[2] * (1.35 if is_night(received) else 1.0)
    analyzed = received + sec(p2)
    for (a, b) in windows:
        if a <= analyzed < b:
            analyzed = b + timedelta(seconds=r.expovariate(1 / 600.0))
            break
    p3 = lognormal_minutes(r, m3, s3) * p3s * mult[3] * (1.5 if is_night(analyzed) else 1.0)
    reported = analyzed + sec(p3)
    return received, analyzed, reported, outlier
