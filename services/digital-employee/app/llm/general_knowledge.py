"""OWC1-11 / T33-BR5-4-07: a GENERAL-KNOWLEDGE question about laboratory turnaround time ("What is the typical turnaround time for blood cultures?") is not a request for this
site's TAT statistics.  It needs no role, no template and touches no patient / OpenELIS data: it is answered with a short textbook statement.  Anything that points at the
user's own unit / a period / counts ("my unit", "yesterday", "how many exceeded") keeps going to the analytics template (and its RBAC)."""
from __future__ import annotations

import re
import unicodedata
from typing import Optional

_TOPIC = re.compile(r"turn[- ]?around|time limit|\btat\b|週轉|周轉|時限|時效|報告時間|出報告|所要時間|報告までの|ターンアラウンド|\btat\b", re.I)
_GENERIC = re.compile(r"typical|usual|usually|normal(?:ly)?|general(?:ly)?|average|standard|how long (?:does|do|is|should|will)|expected|一般|通常|典型|平常|大約|大概|正常情況|多久|どのくらい|どれくらい|一般的|通常は|目安|標準的", re.I)
_OWN_SCOPE = re.compile(
    r"\b(?:my|our|this|your|the)\s+(?:own\s+)?(?:lab|unit|section|department|site|hospital)\b|\bhere\b|\byesterday\b|\btoday\b|\btonight\b|\blast\s+(?:\d+\s+)?(?:day|week|month|year|hour)s?\b|\bthis\s+(?:week|month|year)\b|\bpast\s+\d+|"
    r"\bhow many\b|\bexceed\w*|\bover\s+(?:the\s+)?(?:tat|limit|target)\b|\blate\b|\bdelayed\b|\bpending\b|\bsummary\b|\breport\s+for\b|\bshow\b|\bgive me\b|\bstatistics?\b|\bp90\b|\bmedian\b|"
    r"本單位|本科|本院|我們|我的|昨天|昨日|今天|今日|本週|這週|上週|本月|上個月|近\s*\d+|最近\s*\d+|過去|多少|幾份|幾筆|幾件|超過|超時|逾時|延遲|統計|彙總|報表|"
    r"当ユニット|自ユニット|当院|当科|うちの|昨日|今日|今週|先週|今月|先月|過去|直近|何件|何份|いくつ|超え|遅延|集計|統計|レポート")
_KNOWLEDGE_NOUN = re.compile(r"culture|培養|培养|培地|血培|stat\b|glucose|血糖|cbc|血球|troponin|pcr|gram|革蘭|グラム|血液培養|血培養|尿培養|病理|biops|pathology|strep|esbl|mrsa|tb\b|結核|結核菌|crp|hba1c|potassium|creatinine", re.I)

_CULTURE = re.compile(r"culture|培養|培养|培地|血培", re.I)


def _norm(text: str) -> str:
    return unicodedata.normalize("NFKC", text or "").casefold()


def is_general_knowledge_question(text: str) -> bool:
    t = _norm(text)
    if not t or len(t) > 400 or not _TOPIC.search(t):
        return False
    if _OWN_SCOPE.search(t):
        return False
    return bool(_GENERIC.search(t) and (_KNOWLEDGE_NOUN.search(t) or re.search(r"\b(?:what|how)\b|是什麼|是多少|多久|何|どのくらい", t)))


def general_answer(text: str, locale: str) -> str:
    t = _norm(text)
    loc = (locale or "en").lower()
    culture = bool(_CULTURE.search(t))
    if loc.startswith("zh"):
        if culture:
            return ("一般知識（非本院數據）：血液培養通常在上機後 12–48 小時內若有生長即會通報陽性並先做革蘭氏染色；陰性結果的初步報告約 24–48 小時，"
                    "最終（無生長）報告多為 5 天。實際時效依各實驗室的作業流程與設備而異。若要查詢本單位的實際 TAT，請問「本單位近 7 天的 TAT 統計」（需 Reports／Results／Validation 角色）。")
        return "一般知識（非本院數據）：週轉時間（TAT）依檢驗項目、檢體類型與實驗室作業流程而異；常規生化／血液檢驗通常為數小時內，培養類檢驗為數天。若要查詢本單位的實際 TAT，請問「本單位近 7 天的 TAT 統計」（需 Reports／Results／Validation 角色）。"
    if loc.startswith("ja"):
        if culture:
            return ("一般的な知識です（当院のデータではありません）：血液培養は、増殖が見つかれば通常12〜48時間以内に陽性として報告され、グラム染色が行われます。"
                    "陰性の中間報告は24〜48時間程度、最終（発育なし）報告は一般に5日です。実際の所要時間は検査室の運用や機器によって異なります。"
                    "当ユニットの実際のTATは「当ユニットの過去7日間のTAT集計」とお尋ねください（Reports／Results／Validation ロールが必要です）。")
        return "一般的な知識です（当院のデータではありません）：所要時間（TAT）は検査項目・検体の種類・検査室の運用によって異なります。通常の生化学・血液検査は数時間、培養検査は数日が目安です。"
    if culture:
        return ("General knowledge (not this site's data): positive blood cultures are typically flagged within 12-48 hours of loading and a Gram stain is reported right away; "
                "a preliminary negative report is usually issued at 24-48 hours and the final no-growth report at about 5 days. Actual times depend on each laboratory's workflow and instruments. "
                "For your own unit's real TAT, ask for \"my unit's TAT summary for the last 7 days\" (needs the Reports, Results or Validation role).")
    return ("General knowledge (not this site's data): turnaround time (TAT) depends on the test, specimen type and laboratory workflow - routine chemistry and haematology are usually hours, "
            "cultures are days. For your own unit's real TAT, ask for \"my unit's TAT summary for the last 7 days\" (needs the Reports, Results or Validation role).")
