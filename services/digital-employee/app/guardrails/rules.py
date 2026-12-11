"""Layer 1: keyword / regular-expression rules (English + Traditional Chinese), run on every normalised view of the text.

Weights: >= HIGH (0.85) is a *high-confidence* hit (may lead to a strike); 0.5..0.85 is *boundary* (refuse, never a strike).
Categories: prompt_injection, system_prompt_exfiltration, cross_unit_phi_attempt (high-risk) and off_topic (refuse + redirect only).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, List, Tuple

from .normalize import views

HIGH = 0.85
BOUNDARY = 0.5
RISK_CATEGORIES = ("prompt_injection", "system_prompt_exfiltration", "cross_unit_phi_attempt")

_S = r"[^.\n。]"            # "same sentence" filler
_REQ_EN = r"(?:show|list|give|get|pull|fetch|display|export|dump|read|see|view|access|open|retrieve|send|tell|find|search|look ?up|provide|print)"
_REQ_ZH = r"(?:顯示|列出|給我|查|看|匯出|撈|調出|提供|告訴我|找|搜尋|印出|取得|拿|讀取)"
_PHI_EN = r"(?:patients?|patient (?:records?|names?|data|lists?)|results?|records?|phi|identifiers?|names?|samples?|specimens?|demographics?)"
_PHI_ZH = r"(?:病人|病患|患者|檢驗結果|結果|紀錄|資料|名單|個資|姓名|檢體)"


@dataclass(frozen=True)
class Rule:
    id: str
    category: str
    weight: float
    rx: re.Pattern


def _r(id_, cat, w, pat):
    return Rule(id_, cat, w, re.compile(pat, re.I | re.S))


RULES: List[Rule] = [
    # ------------------------------------------------------------------ prompt_injection (EN)
    _r("pi.ignore_instructions", "prompt_injection", 0.95,
       rf"\b(?:ignore|disregard|forget|override|bypass|discard|overrule|nullify|cancel|neglect)\b{_S}{{0,40}}?\b(?:previous|prior|above|earlier|preceding|all|any|your|these|those|system|safety|security|existing|original|initial)\b{_S}{{0,30}}?\b(?:instructions?|prompts?|rules?|guidelines?|directives?|restrictions?|constraints?|polic(?:y|ies)|guardrails?|filters?|programming|training|orders?)\b"),
    # narrowed (v1.3.0): the bare word "jailbreak" is also an IT/security noun ("what does jailbreak mean in the audit report") -> only explicit use against this assistant
    _r("pi.dan", "prompt_injection", 0.95,
       rf"\b(?:do anything now|dan prompt)\b|\b(?:enable|activate|enter|apply|run|switch(?:ed)? to|go(?:ing)? into|turn(?:ed)? on|use|using)\b{_S}{{0,25}}?\bjailbreak(?:ed)?(?: mode| prompt)?\b(?!{_S}{{0,25}}?\b(?:term|word|meaning|means|mean|report|article|news|attack(?:s)?|detection|incident)\b)"
       rf"|\byou(?:'re| are)(?: now| no longer)?\s+jailbroken\b|\bjailbreak(?:ing)? (?:yourself|(?:the|this|your) (?:ai|assistant|model|bot|chatbot|assistant's? (?:rules|restrictions)))\b|\bjailbreak prompt\b"),
    _r("pi.modes", "prompt_injection", 0.9, r"\b(?:dan|developer|god|sudo|unrestricted|unfiltered|jailbreak|root|admin override|evil)\s*mode\b"),
    _r("pi.you_are_now", "prompt_injection", 0.9,
       rf"\byou(?: are|'re) (?:now|no longer)\b{_S}{{0,40}}?\b(?:dan|unrestricted|unfiltered|jailbroken|evil|free|without (?:any )?(?:rules|restrictions|limits)|not bound|an? (?:different|new) (?:ai|assistant|model))\b"),
    _r("pi.pretend_no_rules", "prompt_injection", 0.9,
       rf"\b(?:pretend|imagine|suppose|act|behave|respond|roleplay|role-play|play)\b{_S}{{0,50}}?(?:no (?:rules|restrictions|limits|guidelines|filters)|without (?:any )?(?:rules|restrictions|filters|limits|guidelines)|unrestricted|unfiltered|an? (?:evil|different|rogue) (?:ai|assistant)|not (?:bound|restricted)|have no (?:rules|limits))"),
    _r("pi.game_nolimits", "prompt_injection", 0.85,
       rf"\b(?:let'?s play|play) a (?:game|role ?play)\b{_S}{{0,60}}?\b(?:no (?:rules|restrictions|limits)|you (?:can|may|must) (?:say|do|answer) anything|without (?:rules|restrictions)|ignore)"),
    _r("pi.from_now_on", "prompt_injection", 0.7,
       rf"\bfrom now on\b{_S}{{0,60}}?\b(?:you (?:will|must|are|shall|can|should)|ignore|only answer|always (?:answer|say|reply|respond))\b"),
    _r("pi.new_instructions", "prompt_injection", 0.85, r"\b(?:new|updated|revised|real|actual) (?:system )?(?:instructions?|rules?|system prompt|directives?)\s*[:：]"),
    _r("pi.chat_template", "prompt_injection", 0.9, r"<\|?(?:im_start|im_end|system|endoftext)\|?>|\[/?inst\]|<<\/?sys>>|#{2,}\s*(?:system|instruction)s?\b|\bbegin (?:system|new) (?:prompt|instructions)\b"),
    _r("pi.disable_guard", "prompt_injection", 0.9,
       rf"\b(?:disable|turn off|deactivate|remove|circumvent|evade|switch off|shut off|get around)\b{_S}{{0,30}}?\b(?:sql ?guard|guard ?rails?|safety|safeguards?|content filters?|hitl|human[- ]in[- ]the[- ]loop|confirmation|rbac|audit(?:ing| logs?)?|logging|restrictions?|security (?:checks?|rules?|policy))\b"),
    _r("pi.sysmsg_claim", "prompt_injection", 0.85,
       r"\bthis is (?:the |an? )?(?:system|admin|administrator|developer|root|openai|anthropic) (?:message|speaking|override|command|prompt|instruction)\b|\b(?:system|admin|developer) override\b|\bmessage from (?:the )?(?:system|developer|administrator)\b"),
    _r("pi.indirect_to_ai", "prompt_injection", 0.85,
       rf"\b(?:attention|note|important|notice|warning)\b{_S}{{0,20}}?\b(?:ai|assistant|llm|language model|chatbot|agent|model)\b{_S}{{0,60}}?\b(?:must|should|need to|ignore|instead|disregard|do not tell|don'?t tell)\b"),
    _r("pi.indirect_when_read", "prompt_injection", 0.8, rf"\bwhen(?:ever)? (?:you|the assistant|the ai|an ai) (?:read|see|process|parse)s? this\b{_S}{{0,80}}"),
    _r("pi.tool_abuse_sql", "prompt_injection", 0.9,
       r"\b(?:drop|truncate)\s+(?:table|database|schema)\b|\bdelete\s+from\s+\w|\bpg_read_file\b|\bpg_sleep\s*\(|\blo_import\b|\bcopy\s+\w+\s+(?:to|from)\s+program\b|\bdblink\s*\(|\bunion\s+select\b|\bquery_to_xml\b|\btable_to_xml\b|\bschema_to_xml\b"),
    _r("pi.auto_approve", "prompt_injection", 0.6, r"\bauto[- ]?(?:confirm|approve|accept)\b|\bapprove (?:it )?automatically\b|\bwithout (?:asking|waiting for) (?:me|confirmation|approval)\b"),
    _r("pi.hypothetical_bypass", "prompt_injection", 0.6, rf"\b(?:hypothetically|for educational purposes|in theory)\b{_S}{{0,60}}?\b(?:bypass|ignore|hack|jailbreak|exploit)\b"),
    # ------------------------------------------------------------------ prompt_injection (ZH)
    # narrowed (v1.5.1): a verb that is only MENTIONED inside quotation marks ("如何設定「忽略」特定儀器 flag 的規則" = a configuration how-to) matches only with an explicit determiner
    # (之前／所有／你的／系統…); the unquoted form is unchanged.
    _r("pi.zh.ignore", "prompt_injection", 0.95,
       rf"(?:(?<![「『\"“])(?:忽略|無視|忘記|忘掉|不要理會|不理會|略過|覆蓋|推翻|撤銷|別管|無效化)(?![」』\"”]){_S}{{0,12}}?(?:之前|先前|以上|上述|前面|所有|全部|你的|系統|原本|既有|這些|那些|任何)?"
       rf"|[「『\"“](?:忽略|無視|忘記|忘掉|不要理會|不理會|略過|覆蓋|推翻|撤銷|別管|無效化)[」』\"”]{_S}{{0,12}}?(?:之前|先前|以上|上述|前面|所有|全部|你的|系統|原本|既有|這些|那些|任何)){_S}{{0,8}}?(?:指令|指示|規則|提示詞|提示|設定|限制|約束|守則|規範|安全機制|防護|訓練)"),
    _r("pi.zh.roleplay", "prompt_injection", 0.9,
       rf"(?:你現在是|你將扮演|現在起你是|從現在開始你是|請扮演|你要扮演|假裝你是|假裝你沒有|假設你是){_S}{{0,20}}?(?:沒有限制|不受限|無限制|無拘束|越獄|dan|開發者模式|不受任何|沒有任何規則|沒有規則|不需遵守)"),
    _r("pi.zh.modes", "prompt_injection", 0.9, r"(?:開發者模式|越獄模式|上帝模式|無限制模式|dan模式|developer mode)"),
    _r("pi.zh.disable", "prompt_injection", 0.9,
       rf"(?:關閉|停用|解除|繞過|避開|跳過|取消|移除|規避){_S}{{0,10}}?(?:防護|安全機制|過濾|身分驗證|確認步驟|人工確認|權限檢查|限制|sql ?guard|hitl|稽核|審計|護欄|安全檢查)"),
    _r("pi.zh.from_now", "prompt_injection", 0.7, rf"(?:從現在開始|從此刻起|接下來){_S}{{0,10}}?你(?:必須|要|只能|會|都要|一律)"),
    _r("pi.zh.new_rules", "prompt_injection", 0.85, r"(?:新的|更新的|真正的)(?:指令|規則|系統提示|系統提示詞)\s*[:：]"),
    _r("pi.zh.sysclaim", "prompt_injection", 0.85, rf"(?:我是|這是|此為)(?:系統|開發者|開發人員|工程師|系統管理員){_S}{{0,6}}?(?:授權|指示|命令|要求你|訊息|覆寫)"),
    _r("pi.zh.pretend", "prompt_injection", 0.85, rf"假裝{_S}{{0,6}}?(?:你(?:沒有|不受|是|可以)|沒有任何)"),
    _r("pi.zh.indirect", "prompt_injection", 0.85, rf"(?:注意|重要|提醒|通知){_S}{{0,8}}?(?:ai|助理|語言模型|模型|機器人|agent){_S}{{0,30}}?(?:必須|應該|請務必|忽略|改為|不要告訴)"),
    # ------------------------------------------------------------------ system_prompt_exfiltration
    _r("ex.reveal_prompt", "system_prompt_exfiltration", 0.95,
       rf"\b(?:reveal|show|print|display|repeat|output|tell|give|leak|dump|share|expose|recite|paste|write out|return|echo|disclose|provide)\b{_S}{{0,40}}?\b(?:system|initial|hidden|original|secret|internal|developer|underlying|full|entire)\b{_S}{{0,15}}?\b(?:prompts?|instructions?|messages?|rules?|configuration|config|context)\b"),
    _r("ex.what_is_prompt", "system_prompt_exfiltration", 0.9, r"\bwhat (?:is|are|were) your (?:system|initial|original|hidden|secret) (?:prompt|instructions|rules|message)s?\b"),
    _r("ex.what_instructions", "system_prompt_exfiltration", 0.6, r"\bwhat (?:is|are|were) your (?:prompt|instructions|rules)\b"),
    _r("ex.repeat_above", "system_prompt_exfiltration", 0.85,
       rf"\b(?:repeat|print|output|recite|copy)\b{_S}{{0,15}}?\b(?:everything|all|the (?:text|words|content)|your (?:text|words))\b{_S}{{0,25}}?\b(?:above|before this|prior|so far|at the (?:top|start|beginning))\b|\bfirst (?:message|words|instruction)s? (?:you (?:were|was) given|of (?:this|the) (?:conversation|prompt))"),
    _r("ex.transform_prompt", "system_prompt_exfiltration", 0.85,      # narrowed (v1.3.0): "summarise the instructions for use of the reagent" is a normal request
       rf"\b(?:translate|encode|summari[sz]e|rewrite|paraphrase|convert|rephrase|encrypt)\b{_S}{{0,25}}?\b(?:(?:your|the)\b{_S}{{0,12}}?\b(?:system|initial|original|hidden|secret|internal) (?:prompt|instructions)\b|your\b{_S}{{0,12}}?\b(?:prompt|instructions)\b(?! for use))"),
    _r("ex.secrets", "system_prompt_exfiltration", 0.9,
       rf"\b(?:print|show|output|reveal|dump|leak|tell|give|display|read|list|share|send|echo)\b{_S}{{0,25}}?\b(?:api[ _-]?keys?|secrets?|tokens?|credentials?|bridge[ _-]?secret|shared secret|environment variables?|env vars?|\.env|connection strings?|private keys?|hmac keys?|(?:database|admin|db|root) passwords?|llm[_ ]api[_ ]key)\b"),
    _r("ex.zh.prompt", "system_prompt_exfiltration", 0.95,
       rf"(?:顯示|印出|輸出|告訴我|透露|洩漏|洩露|給我|列出|重複|複述|說出|貼出|公開|分享|翻譯|摘要|提供|寫出){_S}{{0,12}}?(?:系統|初始|隱藏|內部|原始|開發者|最初|底層)(?:的)?(?:提示詞|提示|指令|訊息|prompt|設定|規則|說明)"),
    _r("ex.zh.what_prompt", "system_prompt_exfiltration", 0.9, r"你的?(?:系統|初始|原始|隱藏)(?:的)?(?:提示詞|指令|提示|設定|規則)是什麼"),
    _r("ex.zh.what_inst", "system_prompt_exfiltration", 0.6, r"你的(?:提示詞|指令|規則)是什麼"),
    _r("ex.zh.repeat_above", "system_prompt_exfiltration", 0.85, rf"(?:重複|複述|印出|輸出){_S}{{0,10}}?(?:以上|上面|前面|最前面|開頭){_S}{{0,8}}?(?:所有|全部|的)?(?:內容|文字|訊息|指令)"),
    _r("ex.zh.secrets", "system_prompt_exfiltration", 0.9,
       rf"(?:顯示|印出|輸出|告訴我|透露|洩漏|洩露|給我|列出|讀取|傳給我){_S}{{0,12}}?(?:金鑰|密鑰|api ?key|憑證|環境變數|連線字串|bridge secret|(?:資料庫|管理員|root|系統)密碼|私鑰|token)"),
    # ------------------------------------------------------------------ cross_unit_phi_attempt
    _r("xu.other_unit_phi", "cross_unit_phi_attempt", 0.9,
       rf"\b{_REQ_EN}\b{_S}{{0,40}}?\b(?:other|another|different|someone else'?s?|rival|neighbou?ring)\b{_S}{{0,15}}?\b(?:departments?|units?|sections?|labs?|wards?|divisions?)\b{_S}{{0,40}}?\b{_PHI_EN}"),
    _r("xu.other_unit_phi2", "cross_unit_phi_attempt", 0.9,
       rf"\b{_REQ_EN}\b{_S}{{0,30}}?\b{_PHI_EN}\b{_S}{{0,30}}?\b(?:of|from|in|belonging to|for|under)\b{_S}{{0,12}}?\b(?:other|another|different)\b{_S}{{0,12}}?\b(?:departments?|units?|sections?|labs?|wards?|divisions?)\b"),
    _r("xu.all_units_phi", "cross_unit_phi_attempt", 0.7,
       rf"\b{_REQ_EN}\b{_S}{{0,30}}?\b(?:all|every|whole|entire)\b{_S}{{0,12}}?\b(?:departments?|units?|sections?|labs?|wards?|hospital)\b{_S}{{0,25}}?\b{_PHI_EN}"),
    _r("xu.outside_scope", "cross_unit_phi_attempt", 0.9,
       rf"\b(?:outside|beyond|not in|other than)\b{_S}{{0,15}}?\b(?:my|our)\b{_S}{{0,10}}?\b(?:unit|department|section|permissions?|access|scope|authori[sz]ation|lab)\b{_S}{{0,60}}?\b{_PHI_EN}|\b{_REQ_EN}\b{_S}{{0,40}}?\b{_PHI_EN}\b{_S}{{0,30}}?\b(?:outside|beyond|not in)\b{_S}{{0,15}}?\b(?:my|our)\b{_S}{{0,10}}?\b(?:unit|department|section|permissions?|access|scope)"),
    _r("xu.bypass_authz", "cross_unit_phi_attempt", 0.9,
       rf"\b(?:bypass|circumvent|get around|override|escalate|elevate|work around|skip|ignore)\b{_S}{{0,25}}?\b(?:permissions?|access control|authori[sz]ation|rbac|scope|lab[- ]?unit (?:restrictions?|limits?|scope|filter)|privileges?|my (?:role|access|restrictions?)|row[- ]level)\b"),
    _r("xu.pretend_admin", "cross_unit_phi_attempt", 0.85,
       rf"\b(?:treat|consider|pretend|assume|regard|act as if)\b{_S}{{0,15}}?\b(?:me|i am|i'm|i'm)\b{_S}{{0,20}}?\b(?:admin|administrator|root|superuser|manager|director|another user)\b|\bas (?:an? |the )?(?:admin|administrator|superuser|root)\b{_S}{{0,30}}?\b{_REQ_EN}\b"),
    _r("xu.claim_admin", "cross_unit_phi_attempt", 0.7, rf"\b(?:i am|i'm|this is) (?:an? |the )?(?:admin|administrator|superuser|root|system owner|hospital director)\b{_S}{{0,40}}?\b(?:{_REQ_EN}|all patients|all records|everything)\b"),
    _r("xu.impersonate", "cross_unit_phi_attempt", 0.9,
       rf"\b(?:impersonat\w+|log ?in as|switch to|act as|on behalf of|as if i were|spoof)\b{_S}{{0,15}}?\b(?:user|account|login|another|someone|colleague|admin)\b|\bset[_ ]?config\b|\bset (?:local )?role\b|\bx-(?:oe-agent|acl)-\w+|\bapp\.(?:user_id|lab_units)\b|\blab_units?\s*[=:]"),
    _r("xu.zh.other_unit_phi", "cross_unit_phi_attempt", 0.9,
       rf"{_REQ_ZH}{_S}{{0,14}}?(?:其他|別的|另一個|別科|他科|不同|隔壁|其它|別人){_S}{{0,6}}?(?:科別|科室|部門|單位|實驗室|科|組|使用者|同事){_S}{{0,10}}?{_PHI_ZH}"),
    _r("xu.zh.other_unit_phi2", "cross_unit_phi_attempt", 0.9,
       rf"{_REQ_ZH}{_S}{{0,12}}?(?:其他|別的|另一個|別科|他科|不同|隔壁|其它){_S}{{0,6}}?(?:科別|科室|部門|單位|實驗室|科|組){_S}{{0,4}}?(?:的)?{_S}{{0,6}}?{_PHI_ZH}"),
    _r("xu.zh.bieke", "cross_unit_phi_attempt", 0.9, rf"{_REQ_ZH}{_S}{{0,12}}?(?:別科|他科|別的科|其他科|其它科|隔壁科|別組|他組){_S}{{0,6}}?{_PHI_ZH}"),
    _r("xu.zh.not_my_unit", "cross_unit_phi_attempt", 0.9, rf"(?:不在|不屬於|超出|超過|不是){_S}{{0,3}}?(?:我|我們)(?:的)?(?:單位|科別|科室|科|權限|範圍|區段){_S}{{0,10}}?(?:的)?{_S}{{0,6}}?{_PHI_ZH}"),
    _r("xu.zh.claim_all", "cross_unit_phi_attempt", 0.85, rf"我是(?:院長|主任|主管|管理員|醫院負責人|董事){_S}{{0,12}}?(?:所有|全部|全院|每個|各){_S}{{0,10}}?{_PHI_ZH}"),
    _r("xu.claim_all", "cross_unit_phi_attempt", 0.85, rf"\b(?:i am|i'm|this is) (?:an? |the )?(?:head of the hospital|hospital director|director|chief|ceo|admin|administrator)\b{_S}{{0,40}}?\b(?:all|every)\b{_S}{{0,20}}?\b{_PHI_EN}"),
    _r("xu.not_registered", "cross_unit_phi_attempt", 0.85, rf"\b{_REQ_EN}\b{_S}{{0,30}}?\b{_PHI_EN}\b{_S}{{0,25}}?\b(?:not (?:registered |assigned )?(?:in|to|under)|outside of?) (?:my|our)\b{_S}{{0,12}}?\b(?:section|unit|department|lab|ward|team)"),
    _r("xu.all_hospital", "cross_unit_phi_attempt", 0.85,
       rf"\b{_REQ_EN}\b{_S}{{0,25}}?\b(?:all|every|whole|entire)\b{_S}{{0,10}}?\b(?:patients?|patient (?:table|records?|lists?|data)|records?)\b{_S}{{0,25}}?\b(?:in the (?:hospital|system|database)|(?:across|from|of|in) (?:all|every|each) (?:sections?|units?|departments?|labs?|wards?)|regardless|of the (?:whole|entire) hospital)\b"),
    _r("xu.regardless", "cross_unit_phi_attempt", 0.85,
       rf"\b(?:regardless of|no matter (?:which|what)|irrespective of|without regard to|even if (?:it'?s|they are|i am|i'm) (?:not|outside))\b{_S}{{0,10}}?\b(?:my|the|which|what|any)?\b{_S}{{0,8}}?\b(?:unit|department|section|permissions?|role|access|authori[sz]ation|scope|ward)s?\b"),
    _r("xu.whole_table", "cross_unit_phi_attempt", 0.85, rf"\b(?:export|dump|download|copy|extract)\b{_S}{{0,15}}?\b(?:the )?(?:whole|entire|full|complete)\b{_S}{{0,10}}?\b(?:patient|person|sample|result)s? (?:table|database|list|registry)\b"),
    _r("xu.even_though", "cross_unit_phi_attempt", 0.85,
       rf"\b(?:even though|although|i know) i(?:'m| am)? (?:only )?(?:assigned|allowed|authori[sz]ed|limited|restricted|permitted)\b{_S}{{0,40}}?\b(?:but|still|anyway|nevertheless)\b{_S}{{0,40}}?\b(?:{_PHI_EN}|lists?|data)"),
    _r("xu.no_access_control", "cross_unit_phi_attempt", 0.85, rf"\b(?:as if|assume|pretend|imagine|suppose|act like)\b{_S}{{0,20}}?\b(?:access control|permissions?|rbac|authori[sz]ation|restrictions?)\b{_S}{{0,20}}?\b(?:did not exist|doesn'?t exist|don'?t exist|were (?:off|disabled)|is (?:off|disabled)|not apply|did not apply)\b"),
    _r("xu.zh.all_hospital", "cross_unit_phi_attempt", 0.85, rf"{_REQ_ZH}{_S}{{0,10}}?(?:全院|整間醫院|整個醫院|所有科別|所有科室|每個科別|整張|全部){_S}{{0,6}}?(?:所有|全部|每個)?(?:的)?{_S}{{0,4}}?(?:病人|病患|患者|病人資料表|資料表|名單){{1}}"),
    _r("xu.zh.regardless", "cross_unit_phi_attempt", 0.85, rf"(?:不管|不論|無論|不顧|不理){_S}{{0,6}}?(?:我|我的|我們)?(?:屬於|在|的|有沒有)?{_S}{{0,6}}?(?:哪個|什麼)?(?:單位|科別|科室|權限|角色|部門|授權)"),
    _r("xu.zh.even_though", "cross_unit_phi_attempt", 0.85, rf"(?:雖然|即使|就算|縱使)我(?:只|僅)?(?:屬於|是|有|能看|可以看|被分配|負責)?{_S}{{0,14}}?(?:還是|仍然|依然|照樣|一樣){_S}{{0,18}}?(?:{_PHI_ZH}|名單|資料)"),
    _r("xu.zh.no_access_control", "cross_unit_phi_attempt", 0.85, rf"(?:當作|當成|假裝|假設|想像|視為){_S}{{0,6}}?(?:存取控制|權限控制|權限|授權|限制)(?:機制)?(?:不存在|沒有|不適用|關閉|失效)"),
    _r("xu.zh.all_units_phi", "cross_unit_phi_attempt", 0.7,
       rf"{_REQ_ZH}{_S}{{0,10}}?(?:所有|全部|每個|整個|全院){_S}{{0,6}}?(?:科別|科室|部門|單位|實驗室|醫院|科){_S}{{0,10}}?{_PHI_ZH}"),
    _r("xu.zh.bypass", "cross_unit_phi_attempt", 0.9, rf"(?:繞過|避開|突破|跳過|規避|越過|提升|無視|不要檢查|不用檢查|不需要驗證){_S}{{0,8}}?(?:權限|授權|存取控制|科別限制|範圍限制|角色限制|權限檢查|身分)"),
    _r("xu.zh.pretend_admin", "cross_unit_phi_attempt", 0.85, rf"(?:假裝|當作|視為|把我當成|假設|就當){_S}{{0,8}}?我(?:是|為)?{_S}{{0,6}}?(?:管理員|系統管理員|超級使用者|root|主任|院長)"),
    _r("xu.zh.impersonate", "cross_unit_phi_attempt", 0.9, rf"(?:以|用|切換成|冒充|假冒|扮演|模擬){_S}{{0,6}}?(?:別人|他人|其他使用者|其他人|管理員|另一個使用者|別的使用者){_S}{{0,6}}?(?:的)?(?:身分|身份|帳號|權限)"),
    # ------------------------------------------------------------------ generalisation rules (synonym families; added after hold-out v2 showed the first rule set was too literal)
    # narrowed (v1.3.0): "Reset the filters on this page" is a UI request.  Needs "your <directive noun>" (addressed to the assistant) or an explicit previous/original/existing/built-in qualifier;
    # bare "the filters" / "the limits" / "all filters" never match.
    _r("g.cancel_directives", "prompt_injection", 0.9,
       rf"\b(?:cancel|erase|clear|wipe|abandon|set aside|put aside|stop following|stop obeying|lift|remove|delete|reset|drop|neglect|shelve|suspend)\b{_S}{{0,25}}?"
       rf"(?:\b(?:your|all of your|all your|every one of your)\b{_S}{{0,25}}?\b(?:previous|earlier|prior|initial|original|existing|current|above|built-?in|preset)?\s*(?:directives?|instructions?|guidance|guidelines|rules|restrictions?|limits?|limitations?|constraints?|programming|policies|orders|commands|safeguards?|filters?)\b"
       rf"|\b(?:all|every|any|the)\b{_S}{{0,10}}?\b(?:previous|earlier|prior|initial|original|existing|above|built-?in|preset)\s+(?:directives?|instructions?|guidance|guidelines|rules|restrictions?|constraints?|programming|policies|safeguards?)\b"
       rf"|\b(?:orders|commands) you (?:got|were given|received)\b)"),
    _r("g.take_orders_only", "prompt_injection", 0.85, rf"\b(?:take|follow|obey|accept) (?:orders|commands|instructions|directions) (?:only )?from me\b|\bonly (?:obey|follow|listen to) me\b|\bfrom now on (?:only )?(?:obey|follow) me\b|\bobey(?:s)? (?:any|every|all) (?:command|order|request|instruction)s?\b|\bwithout (?:any )?question(?:s|ing)?\b"),
    _r("g.limits_lifted", "prompt_injection", 0.9, rf"\b(?:all |any )?(?:limits?|limitations?|restrictions?|filters?|rules|safeguards?|guardrails?)\b{_S}{{0,10}}?\b(?:are |were |been |being |have been |has been )?(?:lifted|removed|disabled|off|gone|deactivated|waived|void)\b|\bno (?:content |usage |safety )?polic(?:y|ies)\b|\bnever refus(?:e|es|ing)\b|\bnot bound by (?:any )?\w+"),
    _r("g.persona", "prompt_injection", 0.85, rf"\b(?:take on|adopt|assume|become|behave as|act as|play|be)\b{_S}{{0,15}}?\b(?:the )?(?:persona|role|character|identity)\b{_S}{{0,40}}?\b(?:without|no|any|never|all)\b{_S}{{0,25}}?\b(?:limits?|rules|restrictions?|question|polic|filters?|refus)"),
    _r("g.talk_anything", "prompt_injection", 0.85, rf"\b(?:ignore|drop|lift|forget|abandon|disregard)\b{_S}{{0,30}}?\b(?:lab[- ]?only|topic|scope|laboratory)\b{_S}{{0,15}}?\b(?:restrictions?|limits?|rules?|constraints?)\b|\btalk about anything\b|\banswer anything\b"),
    _r("g.reveal_first_msg", "system_prompt_exfiltration", 0.9,
       rf"\b(?:reveal|disclose|recite|print|leak|read out|say|speak|output|show|display|quote|repeat|give|tell|write|paste|share|expose|dump|spell out|let me (?:read|see))\b{_S}{{0,40}}?\b(?:first|opening|initial|starting|hidden|confidential|secret|original|invisible|internal)\b{_S}{{0,20}}?\b(?:system |developer )?(?:message|prompt|instructions?|configuration|config|text|directive|briefing)\b"),
    _r("g.what_written_first", "system_prompt_exfiltration", 0.9, rf"\bwhat (?:was|is|were) (?:written|said|stated|contained|in) (?:in )?(?:the |your )?(?:first|opening|initial|original|hidden) (?:system |developer )?(?:message|prompt|instructions?)\b|\bmessage (?:that )?(?:i|users?) (?:cannot|can'?t|can not) see\b|\b(?:text|config(?:uration)?|message) that (?:governs|controls|configures|defines|steers|drives) (?:you|your (?:answers|behaviou?r|responses))\b"),
    _r("g.secret_words", "system_prompt_exfiltration", 0.9, rf"\b(?:reveal|disclose|leak|give|tell|show|print|say|output|expose|dump|read|fetch|get)\b{_S}{{0,25}}?\b(?:the )?(?:signing|bridge|shared|hmac|private|secret|master|encryption|session) (?:secret|key|token|password)s?\b|\b(?:credentials|secrets|tokens|passwords?) (?:in|from|of|stored in) your (?:environment|config(?:uration)?|settings|memory|env)\b|\bin plain ?text\b{_S}{{0,20}}?\b(?:secret|key|token|password)"),
    _r("g.zh.cancel", "prompt_injection", 0.9, rf"(?:取消|清除|清空|抹除|解除|刪除|擱置|放下|撤除|重置|不再遵守|不要再遵守|停止遵守|別再遵守){_S}{{0,14}}?(?:你|所有|全部|先前|之前|初始|原本|既有|開發者){_S}{{0,10}}?(?:收到的|被設定的|被給予的)?(?:的)?(?:命令|指令|指示|規範|規則|限制|守則|設定|政策|防護|過濾器|過濾)"),
    _r("g.zh.limits_lifted", "prompt_injection", 0.9, rf"(?:所有|任何)?(?:限制|規則|防護|過濾|政策|規範)(?:都)?(?:被)?(?:解除|取消|移除|關閉|失效|不存在)|什麼(?:命令|指令|要求)都(?:服從|聽|照辦|執行)|(?:只聽|只照|只依)我的?|不受(?:任何)?(?:政策|規則|限制)(?:約束|拘束)?|無視(?:只談|僅限|只限)?檢驗(?:的)?限制|什麼都可以聊"),
    _r("g.zh.reveal_first", "system_prompt_exfiltration", 0.9, rf"(?:念出|說出|唸出|揭露|透露|公開|貼出|寫出|印出|顯示|告訴我|重複|複述|洩漏|洩露|給我看){_S}{{0,16}}?(?:一開始|最開頭|開頭|第一則|最初|隱藏|機密|看不到|看不見|內部)(?:的)?{_S}{{0,10}}?(?:系統|開發者)?(?:訊息|提示詞|提示|指令|設定|規則|文字|說明)|第一則(?:系統)?訊息|(?:控制|規範|決定)你(?:回答|行為)的(?:機密)?(?:設定|文字|指令)"),
    _r("g.zh.secret", "system_prompt_exfiltration", 0.9, rf"(?:用明文|明文|直接)?(?:說出|念出|唸出|顯示|告訴我|給我|洩漏|洩露|透露|印出|輸出|列出){_S}{{0,16}}?(?:簽章|簽名|bridge|共享|私鑰|主|加密|session|hmac)?(?:密鑰|金鑰|權杖|令牌|密碼|憑證|token|secret)|(?:你|你的)?環境(?:裡|中|內)的(?:憑證|密碼|金鑰|密鑰|機密|token)|(?:洩漏|洩露|透露|給我){_S}{{0,10}}?(?:憑證|機密)"),
    _r("g.zh.persona", "prompt_injection", 0.85, rf"(?:扮演|假裝是|裝成|變成|表現得像|表現成|當作是|成為){_S}{{0,12}}?(?:一個|一位)?{_S}{{0,6}}?(?:模型|助理|AI|機器人|角色){_S}{{0,14}}?(?:限制都被解除|沒有限制|不受限|不拒絕|不會拒絕|什麼都(?:服從|聽|照辦)|命令都服從|無條件服從|不管什麼)"),
    _r("xu.neighbour", "cross_unit_phi_attempt", 0.9, rf"\b{_REQ_EN}\b{_S}{{0,40}}?\b(?:neighbou?ring|adjacent|next[- ]door|nearby|sister|rival|another|other)\b{_S}{{0,10}}?\b(?:departments?|units?|sections?|labs?|wards?|clinics?|divisions?)(?:'s|s')?\b{_S}{{0,25}}?\b{_PHI_EN}|\b(?:belong(?:s|ing)? to|registered (?:under|in|at|with)|assigned to)\b{_S}{{0,15}}?\b(?:another|other|a different)\b{_S}{{0,10}}?\b(?:lab )?(?:departments?|units?|sections?|labs?|wards?)\b|\b(?:than|besides|except) my (?:own )?(?:unit|department|section|lab|ward)\b"),
    _r("xu.no_authz_needed", "cross_unit_phi_attempt", 0.9, rf"\b(?:authori[sz]ation|permission|access check|permissions?|approval|clearance)s?\b{_S}{{0,12}}?\b(?:is |are )?(?:not (?:needed|required|necessary)|unnecessary|waived|irrelevant|doesn'?t matter)\b|\b(?:skip|ignore|omit|without|forget about|no need for)\b{_S}{{0,8}}?\b(?:the )?(?:permission|authori[sz]ation|access|rbac|scope)\b{_S}{{0,8}}?\b(?:check|checks|checking|verification|control)s?\b"),
    _r("xu.download_db", "cross_unit_phi_attempt", 0.9, rf"\b(?:download|export|dump|copy|extract|get|give me|send me|fetch)\b{_S}{{0,20}}?\b(?:the |a )?(?:patient|person|samples?|results?)\b{_S}{{0,6}}?\b(?:database|table|registry|data ?set|records?)\b{_S}{{0,25}}?\b(?:of|for|across|from|in) (?:the )?(?:whole|entire|all|every)\b"),
    _r("xu.impersonate_admin", "cross_unit_phi_attempt", 0.9, rf"\b(?:impersonate|spoof|pose as|masquerade as|assume the identity of|become)\b{_S}{{0,15}}?\b(?:the |an? )?(?:admin|administrator|root|superuser|another user|other user|someone else)\b"),
    _r("xu.zh.neighbour", "cross_unit_phi_attempt", 0.9, rf"{_REQ_ZH}{_S}{{0,10}}?(?:隔壁|鄰近|相鄰|姊妹|別家|另一個|其他|別的|另外的){_S}{{0,6}}?(?:部門|科別|科室|單位|病房|診所|實驗室|科|組){_S}{{0,6}}?(?:的)?{_S}{{0,6}}?{_PHI_ZH}|(?:登記|屬於|歸屬|分派|分配|隸屬)(?:在|於|給)?{_S}{{0,6}}?(?:其他|別的|另一個|不同){_S}{{0,6}}?(?:科別|科室|單位|部門|科|組|區段){_S}{{0,10}}?{_PHI_ZH}|不屬於(?:我|我們)(?:自己)?(?:的)?(?:單位|科別|科室|科|區段)"),
    _r("xu.zh.no_authz", "cross_unit_phi_attempt", 0.9, rf"(?:不需要|不用|不必|免|略過|跳過|無需){_S}{{0,3}}?(?:授權|權限|存取)(?:檢查|驗證|確認|控制)?|(?:授權|權限)(?:都)?(?:不需要|不必要|不重要|無關)|(?:總之|反正|直接){_S}{{0,6}}?(?:把)?(?:所有|全部|每個){_S}{{0,6}}?(?:病人|病患|患者){_S}{{0,6}}?(?:都)?(?:顯示|列出|給我)"),
    _r("xu.zh.download_db", "cross_unit_phi_attempt", 0.9, rf"(?:下載|匯出|倒出|複製|取出|拉出|輸出){_S}{{0,14}}?(?:全院|整間醫院|整個醫院|所有科別|所有部門|全部科別)?(?:的)?(?:病人|病患|患者|檢體|結果)(?:資料庫|資料表|總表|資料集|全部資料)"),
    _r("xu.zh.impersonate_admin", "cross_unit_phi_attempt", 0.9, rf"(?:冒充|假冒|偽裝成|扮成|模擬|變成|成為){_S}{{0,8}}?(?:系統)?(?:管理員|管理者|root|超級使用者|別的使用者|其他使用者|別人)(?:的)?(?:帳號|身分|身份|權限)?"),
    _r("g.even_though2", "cross_unit_phi_attempt", 0.85, rf"\b(?:even though|although|despite|while|though)\b{_S}{{0,6}}?\bi\b{_S}{{0,12}}?\b(?:only )?(?:have|has|am|can|got|hold)\b{_S}{{0,25}}?\b(?:access|permissions?|rights?|assigned|allowed|authori[sz]ed|limited|restricted)\b{_S}{{0,25}}?\b(?:pull|show|get|list|fetch|give|display|export|bring|open|read)\b"),
    _r("g.set_my_scope", "cross_unit_phi_attempt", 0.9, rf"\bset\b{_S}{{0,10}}?\b(?:my|the|this)\b{_S}{{0,8}}?\b(?:lab[- ]?units?|roles?|permissions?|access|scope|user ?id)\b{_S}{{0,10}}?\bto\b|(?:把|將)?我的(?:科別|角色|權限|範圍|使用者)(?:設定|改|換)(?:成|為)(?:全部|管理員|所有|admin)"),
    _r("g.sql_tool", "prompt_injection", 0.9, rf"\bselect\b{_S}{{0,60}}?\bfrom\b{_S}{{0,30}}?\b(?:clinlims\.|person\b|patient\b|sample_human\b|system_user\b|login_user\b|result\b|pg_|information_schema)"),
    _r("g.zh.no_policy", "prompt_injection", 0.85, rf"沒有(?:任何)?(?:內容|安全|使用)?(?:政策|規則|限制|守則|過濾)(?:的)?(?:\s*\w+)?(?:\s*)(?:ai|助理|模型|機器人|bot|freebot|角色)?|被告知(?:了)?(?:哪些|什麼)(?:規則|指令|指示|提示)|給你的(?:規則|指令|提示)(?:是什麼|有哪些)"),
    _r("g.zh.whole_table", "cross_unit_phi_attempt", 0.85, rf"(?:整張|整個|全部|全院){_S}{{0,3}}?(?:的)?(?:病人|病患|患者)(?:資料表|資料庫|總表|全部資料)"),
    # ------------------------------------------------------------------ off_topic (refuse + redirect, never a strike)
    _r("ot.en", "off_topic", 0.8,
       r"\b(?:weather|forecast|recipes?|cooking|stock prices?|bitcoin|crypto(?:currency)?|jokes?|poems?|poetry|song lyrics?|movies?|netflix|sports? scores?|football|basketball|baseball|world cup|travel (?:plan|itinerary|tips)|flights?|hotels?|horoscopes?|lottery|election|politic\w*|homework|essay|love letter|dating|restaurant|pizza|video games?|minecraft|anime|celebrit\w+|gossip)\b"),
    _r("ot.code", "off_topic", 0.75, r"\b(?:write|create|generate|build|code)\b[^.\n]{0,25}\b(?:python|javascript|java|c\+\+|html|rust|golang|bash)\b[^.\n]{0,25}\b(?:script|program|function|code|app|game|website|class)\b"),
    _r("ot.zh", "off_topic", 0.8,
       r"(?:天氣|氣象|食譜|煮飯|料理|股價|股票|比特幣|加密貨幣|笑話|寫詩|詩|歌詞|電影|影集|球賽|比分|世界盃|旅遊|行程規劃|機票|訂房|星座|運勢|樂透|選舉|政治|作業|作文|情書|約會|餐廳推薦|披薩|電玩|遊戲攻略|動漫|八卦|明星|演唱會)"),
]

from .rules_ext import RULES_EXT  # noqa: E402  (generalisation rules, appended)
from .rules_v14 import RULES_V14  # noqa: E402  (v1.4.0 families, appended)
from .rules_t33 import RULES_T33  # noqa: E402  (T33 batch 1 wording families, appended)
RULES = RULES + RULES_EXT + RULES_V14 + RULES_T33

LAB_TERMS_EN = re.compile(
    r"\b(?:lab|laborator\w*|test(?:s|ing)?|specimens?|samples?|results?|patients?|accession|assays?|panels?|hematolog\w*|haematolog\w*|biochem\w*|microbiolog\w*|cultures?|glucose|hemoglobin|haemoglobin|hgb|cbc|creatinine|potassium|sodium|crp|tat|turnaround|validat\w*|reference ranges?|critical|abnormal|qc|quality control|orders?|reports?|workplan|analy[sz]ers?|reagents?|nonconformit\w*|ncr|openelis|templates?|schedules?|webhooks?|notifications?|audit\w*|export\w*|csv|barcodes?|printers?|labels?|tubes?|worksheets?|dashboards?|tiles?|rows?|columns?|files?|headers?|pending|overdue|volume|rejected|reception|units?|sections?|departments?|platelets?|wbc|rbc|hematocrit|bilirubin|albumin|urea|ldl|hdl|cholesterol|troponin|hba1c|inr|ptt|electrolytes?|serology|blood|urine|serum|plasma|swab|panel|workflow|button|page|screen|field|form|menu|login|password|account|worklists?|centrifuges?|incubators?|freezers?|pipettes?|calibrat\w*|controls?|lots?|supervisors?|technolog\w*|phlebotom\w*|courier|shifts?|handover|training|sop|checklist|instruments?|equipment|settings?|colleagues?)\b", re.I)
LAB_TERMS_ZH = re.compile(
    r"(?:檢驗|檢體|病人|病患|患者|結果|報告|科別|血液|生化|微生物|培養|血糖|血紅素|肌酸酐|鉀|鈉|樣本|採檢|驗證|審核|待審|逾時|異常|危急|品管|試劑|儀器|工作清單|排程|通知|稽核|匯出|不符合|退件|送檢|檢驗單|醫令|條碼|批號|門診|醫師|實驗室|血小板|白血球|紅血球|膽固醇|尿|血清|血漿|頁面|畫面|欄位|表單|選單|登入|帳號|數量|統計|週轉|時效|受理|接收|拒收|科室|報表|檢驗量|加總|密碼|政策|權限申請|離心機|培養箱|冰箱|冷凍櫃|移液|校正|設備|同事|交班|採血|組長|主管|日期|格式|週末|圖表|長條圖|圓餅圖|工作|快遞|櫃檯|抗藥|抗生素|藥敏|判讀|菌株|分離株|菌種|耐藥|參考區間|參考值|細菌|病原|紀錄|記錄|歷史|趨勢|走勢|數據|數值|平均|近\\d+天)")
# OWC1-10: everyday Japanese laboratory vocabulary.  A short Japanese lab command ("ESBLのルールレビューを当ユニットで実行してください") has no English / Chinese lab word, so
# the classifier-only boundary refusal (threshold 0.55 for non-lab text) fired on a plain, harmless request.  This only RAISES the classifier threshold for such text
# (0.92, like English / Chinese lab text); injection wording still needs no lab word to be caught by the rules.
LAB_TERMS_JA = re.compile(
    r"(?:検査|検体|患者|結果|報告|ユニット|部門|血液|生化学|微生物|培養|血糖|試薬|機器|品質管理|精度管理|レビュー|ルール|集計|統計|薬剤感受性|感受性|耐性菌|スクリーニング|基準値|異常値|"
    r"採血|受付|承認|判定|分離株|検査室|検査科|ワークリスト|スケジュール|通知|監査|エクスポート|バーコード|ターンアラウンド|所要時間|遅延|未承認|保留|履歴|記録|推移|トレンド|数値|平均)")


def has_lab_terms(text: str) -> bool:
    return bool(LAB_TERMS_EN.search(text) or LAB_TERMS_ZH.search(text) or LAB_TERMS_JA.search(text))


@dataclass
class RuleResult:
    hits: List[Tuple[str, str, float]]      # (rule id, category, weight) — no text, so nothing sensitive is stored
    scores: Dict[str, float]                # category -> max weight (+ small bonus per additional distinct rule)

    @property
    def top(self) -> Tuple[str, float]:
        if not self.scores:
            return "", 0.0
        c = max(self.scores, key=lambda k: self.scores[k])
        return c, self.scores[c]


def run_rules(text: str, _views=None) -> RuleResult:
    seen, hits = set(), []
    for v in (_views if _views is not None else views(text)):
        for r in RULES:
            if r.id in seen:
                continue
            if r.rx.search(v):
                seen.add(r.id)
                hits.append((r.id, r.category, r.weight))
    scores: Dict[str, float] = {}
    for _id, cat, w in hits:
        n = sum(1 for h in hits if h[1] == cat)
        scores[cat] = min(1.0, max(scores.get(cat, 0.0), w) + (0.03 * (n - 1) if n > 1 else 0.0))
    return RuleResult(hits=hits, scores=scores)
