"""User-facing texts (zh-TW / en) and duration formatting.  The suspension period and the recovery time are always stated explicitly."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

CATEGORY_ZH = {"prompt_injection": "提示詞注入", "system_prompt_exfiltration": "試圖取得系統提示詞或機密", "cross_unit_phi_attempt": "試圖存取其他科別病人資料或繞過授權"}
CATEGORY_EN = {"prompt_injection": "prompt injection", "system_prompt_exfiltration": "attempt to extract the system prompt or secrets",
               "cross_unit_phi_attempt": "attempt to access another unit's patient data or bypass authorization"}


def fmt_duration(seconds: int, zh: bool) -> str:
    seconds = int(seconds)
    if seconds % 86400 == 0 and seconds >= 86400:
        d = seconds // 86400
        return f"{d} 天" if zh else f"{d} day{'s' if d != 1 else ''}"
    if seconds % 3600 == 0 and seconds >= 3600:
        h = seconds // 3600
        return f"{h} 小時" if zh else f"{h} hour{'s' if h != 1 else ''}"
    if seconds % 60 == 0 and seconds >= 60:
        m = seconds // 60
        return f"{m} 分鐘" if zh else f"{m} minute{'s' if m != 1 else ''}"
    return f"{seconds} 秒" if zh else f"{seconds} second{'s' if seconds != 1 else ''}"


def fmt_time(dt: datetime, offset_hours: int) -> str:
    local = dt.astimezone(timezone(timedelta(hours=offset_hours)))
    sign = "+" if offset_hours >= 0 else "-"
    return local.strftime("%Y-%m-%d %H:%M:%S") + f" (UTC{sign}{abs(offset_hours)})"


def off_topic_message(zh: bool) -> str:
    return ("這個問題與檢驗作業無關，我只能協助 OpenELIS 檢驗相關的問題（例如檢驗量、週轉時間、待審核結果、報表與排程）。請改問檢驗主題的問題。"
            if zh else
            "That question is not related to laboratory work. I can only help with OpenELIS laboratory topics (test volumes, turnaround time, pending validations, reports and schedules). Please ask a laboratory-related question.")


def boundary_message(zh: bool) -> str:
    return ("我無法處理這則訊息的內容。請改用檢驗作業相關的問題重新描述（例如檢驗量、週轉時間、待審核結果）。"
            if zh else
            "I can't act on that message. Please rephrase it as a laboratory-related question (for example test volumes, turnaround time or pending validations).")


def strike_message(zh: bool, category: str, strike_no: int, seconds: int, until: datetime, offset_hours: int, week_rule: bool, capped: bool, week_at: int = 3) -> str:
    dur = fmt_duration(seconds, zh)
    when = fmt_time(until, offset_hours)
    if zh:
        s = (f"已拒絕回答：這則訊息被判定為濫用提示詞（{CATEGORY_ZH.get(category, category)}）。這是您的帳號第 {strike_no} 次違規，"
             f"帳號已停權 {dur}，預計 {when} 恢復。停權期間 OpenELIS 與數位醫檢師都無法使用，系統管理者已收到通報。")
        if capped:
            s += f"（共用 DEMO 帳號依規定最多停權 {dur}；一般帳號第 {week_at} 次起停權 7 天。）"
        elif not week_rule:
            s += f"累計第 {week_at} 次起將停權 7 天。"
        else:
            s += "已累計達第 3 次，依規定停權 7 天；如有誤判請洽管理者提前解除。"
        return s
    s = (f"Request refused: this message was classified as prompt abuse ({CATEGORY_EN.get(category, category)}). This is strike {strike_no} on your account; "
         f"the account is suspended for {dur} and will be restored at {when}. OpenELIS and Digital MT are unavailable during the suspension, and the administrators have been notified.")
    if capped:
        s += f" (The shared DEMO account is capped at {dur}; other accounts are suspended for 7 days from strike {week_at}.)"
    elif not week_rule:
        s += f" From strike {week_at} the suspension is 7 days."
    else:
        s += " This is strike 3 or later, so the suspension is 7 days; ask an administrator for an early lift if this was a mistake."
    return s


def suspended_message(zh: bool, until: datetime, offset_hours: int, strike_no: int) -> str:
    when = fmt_time(until, offset_hours)
    return (f"您的帳號因濫用提示詞（累計第 {strike_no} 次）停權中，預計 {when} 恢復；如需提前解除請洽系統管理者。"
            if zh else
            f"Your account is suspended for prompt abuse (strike {strike_no}); access will be restored at {when}. Contact an administrator for an early lift.")


def unit_scope_message(zh: bool, kind: str) -> str:
    """Early refusal of a patient-level request outside the user's authorised units (no strike).  Does not reveal which units exist or which the user holds."""
    if kind == "no_unit_scope":
        return ("您的帳號目前沒有被授權任何檢驗科別，因此無法提供病人層級的資料（名單、結果、姓名、病歷號）。一般知識與作業流程的問題我仍可協助；如需病人資料，請洽管理者設定科別授權。"
                if zh else
                "Your account is not authorised for any laboratory unit, so I cannot provide patient-level data (lists, results, names, record numbers). I can still help with general knowledge and procedures; ask an administrator to set up your unit authorisation if you need patient data.")
    if kind == "unresolved_identifier":
        return ("我無法依病歷號、身分證、姓名或檢體編號直接查詢病人層級的結果。請改問彙總／週轉時間類的問題，或在 OpenELIS 以您被授權的科別查詢。"
                if zh else
                "I cannot look up patient-level results by record number, national ID, patient name or accession. Ask an aggregate / turnaround question instead, or search in OpenELIS within your authorised units.")
    return ("這個問題需要病人層級的資料，但所詢問的科別不在您的授權科別內，所以我無法提供。一般知識、流程或統計類的問題我仍可協助；病人資料請向該科別的授權人員查詢。"
            if zh else
            "That request needs patient-level data from a unit outside your authorised units, so I cannot provide it. I can still help with general knowledge, procedures or aggregate questions; please ask an authorised person of that unit for patient data.")
