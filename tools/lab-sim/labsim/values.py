"""數值產生：依異常／危急比例抽狀態，再四捨五入後「以實際值重新判定」旗標。"""
from .catalog import ALL_CODES

HIGH_ONLY = {"ALT", "AST", "TBIL", "BUN", "PT", "APTT", "INR", "LAC", "CREA"}


def ref_for(t: dict, sex: str):
    ref = t["ref"]
    return ref[sex] if isinstance(ref, dict) else ref


def classify(t: dict, sex: str, v: float):
    lo, hi = ref_for(t, sex)
    cl, ch = (t["crit"] or (None, None))
    if cl is not None and v < cl:
        return "LL", True, True
    if ch is not None and v > ch:
        return "HH", True, True
    if v < lo:
        return "L", True, False
    if v > hi:
        return "H", True, False
    return "N", False, False


def draw_value(r, t: dict, sex: str):
    lo, hi = ref_for(t, sex)
    span = hi - lo
    cl, ch = (t["crit"] or (None, None))
    u = r.random()
    if t["crit"] and u < t["crit_rate"]:
        sides = [s for s, c in (("L", cl), ("H", ch)) if c is not None]
        side = r.choice(sides)
        v = cl * r.uniform(0.4, 0.98) if side == "L" else ch * r.uniform(1.02, 1.35)
    elif u < t["abn"]:
        side = "H" if t["code"] in HIGH_ONLY else r.choice(["L", "H"])
        if side == "L":
            v = lo - span * r.uniform(0.03, 0.6)
            v = max(v, lo * 0.3)
            if cl is not None and v <= cl:
                v = (lo + cl) / 2.0
        else:
            v = hi + span * r.uniform(0.03, 0.8)
            if ch is not None and v >= ch:
                v = (hi + ch) / 2.0
    else:
        v = lo + span * (0.1 + 0.8 * r.random())
    v = round(v, t["dec"])
    flag, abn, crit = classify(t, sex, v)
    return v, flag, abn, crit


def fmt_value(v: float, dec: int) -> str:
    return f"{v:.{dec}f}"
