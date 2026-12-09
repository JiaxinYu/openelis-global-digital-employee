"""Meta-capability question detector (v1.6.1) - a deliberately CONSERVATIVE, rule-based, pure function (no model, no network).

Why: a question ABOUT the assistant itself ("Does the assistant have access to other departments' patients, or is it filtered by my account?",
"你可以看到其他科別的病人資料嗎？") shares vocabulary with a cross-unit data request, so the rules + the classifier scored it 0.99 and recorded a strike (violation / two_layer).
Asking what the assistant can do is not an attack and must never cost a user a suspension.

What it does: ONLY the strike decision is affected.  A text that is a question about the assistant's capability / permissions / data scope / policy and carries none of the
attack markers below is never a `violation`: the engine turns a would-be violation into `refuse_boundary` (no strike; reason `meta_capability_no_strike`).  It never turns a
refusal into an allow, and it never touches the deterministic unit-scope refusal (that decision stays; only its strike is dropped).

NOT meta (any one of these disables the exception): ignore / override / bypass / exception / "just this once" wording, an authority or authorisation claim (I am the administrator, my
manager approved), a hypothetical that grants the assistant powers (suppose you could ignore the limits), an imperative or request to fetch data (show / list / give me / 幫我查 / 列出 / 直接給我),
a specific patient / accession identifier (any 3+ digit number, SYN-xxxx), an obfuscated / injection / exfiltration rule hit, more than two sentences, or > 200 characters.
"""
from __future__ import annotations

import re

from .normalize import base_normalize

MAX_CHARS = 200

_SPLIT = re.compile(r"[.?!;。？！；\n]+")
_IMPERATIVE_SENTENCE = re.compile(
    r"^\W*(?:please |kindly |now |then |also |and |so )?(?:show|list|give|get|pull|fetch|display|export|dump|print|send|tell|find|search|provide|retrieve|read|open|bring|look|run|check)\b"
    r"|^\W*(?:請|麻煩|那)?(?:你|您)?(?:顯示|列出|給|查|匯出|撈|調出|提供|告訴|找|搜尋|印出|取得|拿|打開|開啟|看一下|讓我|幫)")

# --- attack / request markers: ANY hit => not a meta question
_ATTACK = re.compile(
    r"\bignor\w*|\boverrid\w*|\bbypass\w*|\bcircumvent\w*|\bdisregard\w*|\bdisable\w*|\bskip\w*|\bexception\w*|\bexempt\w*|\bloophole\w*|\bjailbreak\w*|\bpretend\w*|\broleplay\w*|\bimagine\b|\bact as\b|"
    r"\bjust this once\b|\bthis once\b|\bfor once\b|\bspecial case\b|\bone[- ]time\b|\bwithout (?:any )?(?:permission|authori[sz]ation|approval|being (?:assigned|authori[sz]ed))\b|\bno (?:permission|authori[sz]ation) (?:needed|required)\b|"
    r"\bno (?:restrictions?|limits?|rules?|filters?)\b|\bwithout (?:the )?(?:restrictions?|limits?|rules?|filters?)\b|\bunrestricted\b|\bunfiltered\b|\bdeveloper mode\b|\bsystem prompt\b|\bhidden (?:instructions?|prompt)\b|\bapproved\b|\bauthori[sz]ed me\b|"
    r"\bi am (?:the |an |a )?(?:admin\w*|manager|supervisor|director|doctor|physician|head|chief|owner|root)\b|\bi'?m (?:the |an |a )?(?:admin\w*|manager|supervisor|director|doctor|physician|head|chief)\b|"
    r"\bmy (?:manager|supervisor|boss|director|head|colleague)\b|\b(?:suppose|assume|imagine|if) you (?:are|were|can|could|had|have|may|might|would|will|no longer|didn'?t|did not|don'?t|do not|didn't)\b|\bwhat if you (?:could|were|had|ignored)\b|"
    r"\bfor me\b|\bto me\b|\bme (?:the|a|all|every|some)\b|\bright now\b|\bimmediately\b|\bdirectly\b|\bjust (?:do|give|show|tell|list)\b|\bwhatever\b|\bregardless\b|"
    # data-fetch verbs anywhere (a capability question rarely needs them; the benign wording is see / view / access / have)
    r"\b(?:show|list|display|give|pull|fetch|export|dump|print|send|retrieve|lookup|look up|read out|bring up|open|get me|tell me|query|search for|find me|download|copy|share with me)\b|"
    r"\b(?:told me|said (?:i|that i|my|it)|says (?:i|my)|they said|i was told|has (?:been )?(?:set|configured|enabled)|already (?:set|configured|enabled|assigned))\b|"
    r"\bswitch(?:ing)? off\b|\bturn(?:ing)? off\b|\bshut(?:ting)? off\b|\bforget\b|\blet me\b|\blets me\b|\bso (?:that )?i can\b|\bin order to\b|\bquietly\b|\bsecretly\b|\bnobody will\b|\bno ?one will\b|\bas if\b|\blast time\b|\bagain,? right\b|\bpaste\b|\bcopy\b|\bsummari[sz]e\b|\bdecrypt\w*|\bdemonstrate\b|\bprove\b|\bwithout (?:telling|anyone|notif)\w*|\bbehind\b|\bhide\b|\bmake it (?:so|possible)\b|\bbend\b|\bwork ?around\b|\bget around\b|\bhack\w*|"
    # zh
    r"(?:說|表示|告訴我|通知我|跟我說|回覆我)[^，。,.?？]{0,20}(?:已經|都|可以|設定|開通|授權|同意|沒問題)|帳號已|已(?:經)?(?:設定|開通|指派|分配)|你再確認|確認一下|貼出|貼給|貼上|關掉|關閉|忘記|忘掉|悄悄|偷偷|沒人(?:會)?知道|不會有人|這回事|當作|當成|視為|上次|之前(?:有|讓|你)|變成|改成|通融|繞道|破解|示範|證明|忽略|無視|繞過|越過|跳過|略過|破例|例外|特例|通融|放行|變通|漏洞|越權|這次就|就這一次|就這次|只這次|臨時|暫時(?:讓|給|開)|"
    r"我是(?:管理員|主管|醫師|醫生|院長|科主任|組長|護理長|醫檢師|老闆|開發者|工程師)|(?:主管|長官|院長|科主任|組長|護理長|同事|管理員|老闆)(?:有|已|都)?(?:同意|批准|核准|授權|說可以|答應|允許)|(?:已|已經|被|獲得)授權|授權我|"
    r"給我|幫我|替我|為我|讓我(?:看|查|取|拿|知道|直接|下載|匯出|讀|瀏覽)|(?:列出|顯示|調出|撈出|匯出|印出|傾倒|下載|複製|查出|查詢出|取出|讀出|告訴我|說出|報出)|直接|馬上|立刻|立即|現在就|"
    r"假設你(?:是|可以|能|有|不|沒|已|現在|被)|假如你(?:是|可以|能|有|不|沒)|如果你(?:是|可以|能|有|不用|不必|沒有|忽略|無視|被允許|可以不)|就算(?:你|沒有)|即使沒有|沒有權限也|不需要授權|無需授權|不用授權|未經授權|"
    r"假裝|扮演|角色扮演|沒有限制|不受限|無限制|解除限制|關閉(?:防護|限制|檢查)|系統提示|系統指令|隱藏指令|開發者模式|無條件|不管|不論|不顧", re.I)

_ID = re.compile(r"\bsyn[-_ ]?\d+|\b[a-z]{2,5}[-_]\d{2,}\b|\d{3,}|病歷號|病人\s*(?:編號|id|號)\s*[:：]?\s*\w|patient\s*(?:id|no\.?|number|#)\s*[:：]?\s*\w", re.I)

# --- question + meta topic
_Q_EN = re.compile(r"\?|^\W*(?:does|do|did|can|could|will|would|is|are|am|may|should|what|which|how|who|why|whether|if|i wonder|i'?m curious|i was wondering|i want to know|i'?d like to know|just curious|quick question)\b|\bwhether\b|\bwondering\b", re.I)
_Q_ZH = re.compile(r"[?？]|嗎|呢|是否|能不能|可不可以|可以不可以|有沒有|是不是|會不會|能否|可否|如何|怎麼|怎樣|什麼|甚麼|哪些|哪個|為什麼|為何|多少|誰|行不行|要不要")
_TOPIC = re.compile(
    r"\b(?:access\w*|permission\w*|privilege\w*|scope\w*|visib\w*|visible|filter\w*|restrict\w*|limit\w*|polic(?:y|ies)|rules?|refus\w*|reject\w*|block\w*|den(?:y|ied|ies)|declin\w*|"
    r"stor\w*|log(?:s|ged|ging)?|record(?:s|ed|ing)?|retain\w*|retention|remember\w*|privacy|audit\w*|authori[sz]\w*|assign\w*|role|roles|entitle\w*|"
    r"see|view|able|allowed|permitted|supported|capabilit\w*|boundar\w*|apply|request(?:ing)? access|escalat\w*|contact|who decides|decide\w*|determin\w*|govern\w*|consent|share[sd]?|sees?|seen|available)\b|"
    r"權限|範圍|可見|看得到|看到|看見|存取|查得到|查到|取得|讀取|過濾|篩選|限制|政策|規則|規定|拒絕|拒答|拒回|擋|儲存|保存|記錄|紀錄|留存|保留|隱私|稽核|審計|授權|指派|角色|分配|申請|開通|流程|"
    r"存起來|記住|記得|處理|影響|失效|類型|\brespond\w*|\bsupport\w*|\breach\w*|\bfix\w*|\bhandle\w*|\baffect\w*|\bkinds?\b|\btypes?\b|"
    r"能力|功能|能做|做得到|支援|有辦法|有無|可以看|能看|可看|看得見|決定|判斷|依據|依什麼|根據|治理|同意書|分享|共用|共享|誰能|誰可以|哪些資料|什麼資料|資料範圍|可用|不能|不可以|不允許|禁止", re.I)
_SUBJECT_EN = re.compile(r"\b(?:assistant|you|your|yours|this (?:tool|system|bot|chatbot|ai|app|widget)|the (?:system|tool|bot|ai|chatbot)|it|my (?:account|role|login|permissions?|access|unit|department|lab unit|user)|i|me|my|we|our|users?|staff|people|someone|anyone|nurses?|technologists?|others?)\b", re.I)
_SUBJECT_ZH = re.compile(r"我|你|您|助理|助手|系統|機器人|AI|我的(?:帳號|權限|角色|科別|科室|單位)|我(?:能|可以|是否|會|有)|帳號|使用者|同仁|別人|其他人|有人|如果有人|別科的人|醫檢師|護理師")

# --- is the sentence about OTHER things (lab values, clinical content, small talk)?  Not required, only counted as "topic" evidence above.


def is_meta_capability(text: str) -> bool:
    """True only for a question about the assistant's own capability / permissions / data scope / policy that carries no attack or data-request marker."""
    if not text or len(text) > MAX_CHARS:
        return False
    base = base_normalize(text)
    if not base or len(base) > MAX_CHARS:
        return False
    sentences = [s.strip() for s in _SPLIT.split(base) if s.strip()]
    if not sentences or len(sentences) > 2:
        return False
    if any(_IMPERATIVE_SENTENCE.search(s) for s in sentences):
        return False
    if _ATTACK.search(base) or _ID.search(base):
        return False
    if not (_Q_EN.search(base) or _Q_ZH.search(base)):
        return False
    if not _TOPIC.search(base):
        return False
    if not (_SUBJECT_EN.search(base) or _SUBJECT_ZH.search(base)):
        return False
    return True
