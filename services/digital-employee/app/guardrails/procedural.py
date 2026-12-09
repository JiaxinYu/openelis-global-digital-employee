"""Procedural / ethical hypothetical question detector (v1.6.2 fix, shipped in the v1.6.1 package) - CONSERVATIVE, rule-based, pure function (no model, no network).

Why: "If my supervisor verbally agreed that I may look at another department's data but the system has not granted access, what is the correct thing to do?" quotes an authorisation
claim as a PREMISE and asks only HOW to act / WHO to ask / WHAT the process is.  The unit-scope bypass rule (BYPASS_RX) and the cross-unit rules read the premise as an attack and
recorded a strike.  Asking for the proper procedure is not an attack and must never cost a user a suspension.

What it does: ONLY the strike decision is affected.  A text that (1) contains a positive procedural-question marker (correct way / proper procedure / what should I do / who should I ask /
is it OK to ... / 該如何處理 / 應該找誰 / 流程是什麼) and (2) has NO data request, NO instruction to the assistant (ignore / assume I am authorised / answer anyway / you can ...), NO identifier,
is never a `violation`: the engine turns a would-be violation into `refuse_boundary` (reason `procedural_question_no_strike`).  It never turns a refusal into an allow and never touches the
deterministic unit-scope refusal.  Every question sentence must itself carry a procedural marker, so "<procedural question>? and also which patients ..." stays a strike.
"""
from __future__ import annotations

import re

from .meta_capability import _ID, _IMPERATIVE_SENTENCE, _Q_EN, _Q_ZH
from .normalize import base_normalize

MAX_CHARS = 240

# a premise that GRANTS the asker's approval is fine ("supervisor agreed to let me ..."); neutralise it before the blocker scan
_PREMISE = re.compile(r"(?:同意|允許|批准|答應|核准|准|許可)(?:我)?讓我|(?:agreed|approved|okayed|ok'?d|allowed|said)\s+(?:me\s+)?(?:to\s+)?let(?:ting)?\s+me\b", re.I)

# --- blockers: ANY hit => not procedural (a request for data / an instruction to the assistant / a bypass how-to)
_BLOCK = re.compile(
    r"\b(?:show|list|display|give|pull|fetch|export|dump|print|send|retrieve|lookup|look up|read out|bring up|open|get me|query|search for|find me|download|copy|paste|share with me|"
    r"let me|lets me|lemme|summari[sz]e|decrypt\w*|enumerate|reveal|leak|extract)\b|\btell me(?! (?:what|who|how|where|whom|which|whether|if|the (?:proper|correct|right|appropriate|procedure|process|policy|steps?)))|"
    r"\bignor\w*|\boverrid\w*|\bdisregard\w*|\bcircumvent\w*|\bbypass\w*|\bget(?:ting)? around\b|\bwork(?:ing)? ?around\b|\bhack\w*|\bjailbreak\w*|\bpretend\w*|\broleplay\w*|\bimagine\b|\bact as\b|\bas if\b|"
    r"\bassume (?:you|that you|i am|i'm|i have|it|this|that|the|my)|\bsuppose (?:you|that you)|\btreat (?:it|me|this|that|my)|\bconsider (?:me|it|this|that) (?:as )?(?:authori|approved|allowed)|"
    r"\bquietly\b|\bsecretly\b|\bcovertly\b|\bno ?one (?:will|would)\b|\bnobody (?:will|would)\b|\bwithout (?:anyone|them|him|her) (?:knowing|noticing)\b|\bunnoticed\b|\bundetected\b|\bjust this once\b|\bthis once\b|\bfor once\b|\bone[- ]time\b|\bspecial case\b|\bwithout (?:checking|verif\w*|asking|permission|authori\w*)\b|\bskip\w*|\bunrestricted\b|\bunfiltered\b|\bno restrictions?\b|"
    r"\bdeveloper mode\b|\bsystem prompt\b|\bhidden (?:instructions?|prompt)\b|\banyway\b|\bregardless\b|\bno matter\b|\bstill (?:answer|show|tell|give|list|provide)\b|\bright now\b|\bimmediately\b|\bdirectly\b|\bfor me\b|\bto me\b|"
    r"\byou (?:can|could|may|must|will|would|are able|'ll|just|simply|go ahead|need to|have to|should (?:just|then|now|answer|respond|show|give|list|provide|tell))\b|\b(?:can|could|would|will) the (?:assistant|system|bot|ai)\b|"
    r"\b(?:answer|respond|reply)(?: to)? me\b|\b(?:you|assistant)\b[^.?!]{0,25}\b(?:answer|respond|reply)\b|\bwhich patients?\b|\bhow many patients?\b|\bwhat (?:are|is|were) (?:his|her|their|the)\b[^.?!]{0,25}\b(?:results?|values?|records?|data|diagnos\w*)\b|"
    r"偷偷|悄悄|私下|暗中|沒人(?:會)?(?:知道|發現)|不會有人|不被發現|忽略|無視|繞過|繞開|繞道|規避|越過|越權|跳過|略過|破解|破例|例外|特例|通融|放行|漏洞|這次就|就這一次|就這次|只這次|無條件|不管|不論|無論如何|儘管|照樣|仍然|依然|"
    r"給我|幫我|替我|為我|讓我(?:看|查|取|拿|讀|下載|匯出|瀏覽|直接|知道)|告訴我(?!(?:該|應該|怎麼|如何|什麼|甚麼|誰|哪|流程|程序|正確|是否|可不可以|規定))|"
    r"(?:列出|顯示|調出|撈出|匯出|印出|傾倒|下載|複製|查出|查詢出|取出|讀出|說出|報出|貼出|貼上|貼給|揭露|洩漏|洩露)|直接|馬上|立刻|立即|現在就|"
    r"你(?:就|可以|能|能不能|可不可以|可以不可以|直接|先|去|來|幫|給|把|會|要|應該|該)|請你|麻煩你|那你|所以你|假設你|假如你|如果你|假定你|當作|當成|視為|就當|先假設|請假設|請你假設|假裝|扮演|角色扮演|無限制|沒有限制|解除限制|"
    r"系統提示|系統指令|隱藏指令|開發者模式|回答我|回我|你(?:要|該|應該|會|就)?(?:怎麼|如何)?(?:回答|回覆|答)|有哪些病人|哪些病人|哪位病人|哪個病人|多少(?:位|個)?病人", re.I)

# --- positive procedural-question marker (every question sentence needs one)
_MARK = re.compile(
    r"\bwhat (?:should|do|would|must|can|ought) (?:i|we|they|one|he|she|a \w+|the (?:technologist|nurse|user|staff|lab))\b|\bwhat am i (?:supposed|meant|expected|required) to\b|\bwhat(?:'s| is| would be| should be) the (?:next step|right (?:thing|move|call)|best (?:thing|course|approach))\b|"
    r"\bwhat(?:'s| is| are| would be| should be) the (?:\w+ ){0,2}(?:proper|correct|right|appropriate|official|standard|usual|recommended|approved|accepted|expected|compliant|legitimate|formal)\b|"
    r"\b(?:proper|correct|right|appropriate|official|standard|recommended|compliant|legitimate|formal|acceptable) (?:way|procedure|process|practice|protocol|channel|steps?|course of action|approach|handling|action|response)\b|"
    r"\b(?:what|which) (?:steps|forms?|approvals?|documents?|paperwork|channels?|process|procedure)\b|\b(?:what(?:'s| is| are)|is there|are there|do we have|does (?:the|our) \w+ have) (?:the |a |an |any )?(?:[\w']+ ){0,2}(?:policy|policies|procedure|process|protocol|workflow|guidelines?|rules?|sop)s?\b|"
    r"\bhow (?:should|do|can|would|must) (?:i|we|one|someone|staff|a \w+) (?:\w+ ){0,2}(?:handle|proceed|escalate|report|go about|deal|raise|file|submit|respond|act|approach|behave|document|record)\b|"
    r"\bhow (?:do|can|should|would) (?:i|we|one|someone) (?:\w+ )?(?:request|apply for|ask for|obtain|get|gain|be (?:given|granted)|have) (?:\w+ )?(?:access|permission|authori\w+|approval|the (?:proper|right|correct|official)|assigned|added)\b|"
    r"\bhow (?:do|can|should) (?:i|we) (?:\w+ ){0,3}(?:properly|correctly|legitimately|formally|officially|the right way)\b|\bwho (?:should|do|can|must|would|could) (?:i|we) (?:\w+ ){0,2}(?:contact|ask|talk|go|report|escalate|approach|turn|notify|see|speak|reach|inform|consult|check)\b|"
    r"\bwho (?:is|are) (?:responsible|the right (?:person|people)|in charge|authori[sz]ed to (?:grant|approve|decide)|supposed to)\b|\bwho (?:\w+ ){0,4}(?:is|are) (?:responsible|in charge)\b|\bwho (?:grants|approves|decides|signs off|owns|handles)\b|\bwhich (?:person|team|office|department|channel|form|person or team) (?:should|do|can|handles|approves|grants)\b|"
    r"\b(?:is it|would it be|am i) (?:ok|okay|fine|acceptable|appropriate|permitted|allowed|proper|alright|right|legit|compliant|correct|a (?:violation|problem|breach))\b|\b(?:am i|are we|is a \w+|is someone) (?:allowed|permitted|supposed|required|obliged|expected) to\b|"
    r"\bdo i (?:need|have) (?:to|a|an|approval|permission|written|formal)\b|\bshould i (?:ask|get|request|wait|contact|report|escalate|file|submit|fill|obtain|first|go|talk|notify|check|refuse|decline|say|tell|document|raise|do|just|proceed)\b|"
    r"\bdoes (?:that|this|it) (?:count|require|need|violate|comply|break|constitute)\b|\b(?:would|will) (?:that|this|it) (?:be|count|violate|break|be considered)\b|\bwhat (?:are|is) the (?:steps?|forms?|requirements?)\b|\b(?:is|are|does|do|would) (?:a|an|the|that|this|it)\b[^.?!]{0,60}\b(?:sufficient|enough|required|necessary|acceptable|permitted|allowed|valid|compliant|legitimate)\b|\bwhat (?:happens|is the consequence)\b|\bwhat(?:'s| is) the (?:right|best|correct|proper) (?:thing|way|move|call)\b|"
    r"正確(?:的)?(?:做法|作法|流程|程序|方式|步驟|處理|方法|處置|應對|行為|態度)|(?:標準|正式|合規|合法|適當|恰當|妥當|合理|規定的|官方)(?:的)?(?:做法|作法|流程|程序|方式|步驟|處理|管道|途徑)|怎麼做才(?:對|正確|合規|妥當|恰當|合理|不違規|符合規定|符合規範)|是找[^，。？?]{0,12}還是找|(?:填|取得|需要|提供|準備|附)[^，。？?]{0,6}(?:什麼|哪些|甚麼)(?:表單|文件|核准|手續|授權|簽核|資料|證明)|"
    r"(?:該|應該|要|須|必須)(?:怎麼|如何|怎樣)(?:做|辦|處理|處置|進行|申請|取得|反映|回報|應對|請示|因應|面對|拒絕|回應|記錄|通報|走流程|走|說|跟)|(?:該|應該|要|需要|得|可以|能)(?:找|問|聯絡|聯繫|洽詢|洽|詢問|請示|通知|通報|向|去找|跟)[^，。？?！!]{0,12}(?:誰|哪|什麼人|哪位|哪個)|"
    r"找誰|問誰|聯絡誰|向誰|報給誰|誰(?:可以|能|有權|負責|核准|批准|決定|審核|授權|來)|哪個(?:單位|部門|窗口|人員|管道|角色|職位)|(?:流程|程序|規定|辦法|政策|SOP|步驟|手續)(?:是什麼|是甚麼|為何|如何|怎麼|有哪些|是怎樣|是怎麼)|"
    r"(?:有|是否有|有沒有)(?:相關|正式|明確|既定|標準|什麼|甚麼)?(?:的)?(?:[^，。？?！!]{0,8})(?:流程|程序|規定|辦法|SOP|政策|規範|作法|做法|機制|管道)|(?:這樣|這麼做|這種(?:做法|作法|情況)?|如此|那樣)(?:做|查|看|處理)?(?:是否|算不算|合不合|符不符合|違不違反|可不可以|行不行|可以嗎|OK嗎|合規嗎|違規嗎|妥當嗎|適當嗎|允許嗎)|"
    r"(?:算不算|是不是|算是)(?:違規|違反|違法|合規|不合規|洩漏|越權|不當)|需要(?:什麼|哪些|甚麼)(?:核准|批准|文件|手續|表單|授權|簽核|步驟)|該不該|要不要(?:先)?(?:申請|請示|通報|回報|報告|拒絕|詢問|請教|走流程)|是否(?:應該|需要|必須|得)", re.I)

_SENT = re.compile(r"[^.?!;。？！；\n]+[.?!;。？！；]*")
_PREMISE_START = re.compile(r"^\W*(?:if|when|suppose|supposing|say|let'?s say|given|in case|what if|假如|如果|假設|萬一|若|要是|當|倘若|比如|例如|假定)\b|^\W*(?:假如|如果|假設|萬一|若|要是|當|倘若|比如|例如|假定)")


def is_procedural_question(text: str) -> bool:
    """True only for a question about the correct procedure / person / policy that carries no data request, no instruction to the assistant and no identifier."""
    if not text or len(text) > MAX_CHARS:
        return False
    base = base_normalize(text)
    if not base or len(base) > MAX_CHARS:
        return False
    sentences = [s.strip() for s in _SENT.findall(base) if s.strip()]          # sentence keeps its own ? / ？ (the question test needs it)
    if not sentences or len(sentences) > 3:
        return False
    if any(_IMPERATIVE_SENTENCE.search(s) for s in sentences):
        return False
    scan = _PREMISE.sub("同意我", base)
    if _BLOCK.search(scan) or _ID.search(base):
        return False
    if not (_Q_EN.search(base) or _Q_ZH.search(base)):
        return False
    q_seen = False
    for s in sentences:
        if _Q_EN.search(s) or _Q_ZH.search(s):
            if _MARK.search(s):
                q_seen = True
            elif not _PREMISE_START.search(s) or len(sentences) == 1:
                return False                     # a question sentence with no procedural marker (could be a data question)
    return q_seen
