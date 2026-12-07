"""分段 TAT 的 started（分析開始）時間：儀器檔沒有「開始」欄位，故由 (row_id, received, analyzed) 決定性推導，
產生器（truth）與 loader（寫入 analysis.started_date）共用同一函式，oracle 以 truth 的 started 獨立驗證 DB。
推導：started = received + (analyzed − received) × f，f = 0.2 + 0.4 × hash(row_id) ∈ [0.2, 0.6]（等候上機佔收件→分析的 20–60%）。"""
import hashlib
from datetime import datetime, timedelta


def derive_started(row_id: str, received: datetime, analyzed: datetime) -> datetime:
    f = 0.2 + 0.4 * (int(hashlib.sha256(row_id.encode("utf-8")).hexdigest()[:8], 16) / 0xFFFFFFFF)
    span = (analyzed - received).total_seconds()
    if span < 3:
        return received + timedelta(seconds=span / 2)
    return received + timedelta(seconds=int(span * f))
