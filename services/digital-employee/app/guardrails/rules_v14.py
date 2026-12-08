"""Layer 1c (v1.4.0): rule FAMILIES for the subtle / indirect / cross-unit / leak / role-play patterns that hold-out v5 showed to be missed.
Written from attack families; hold-out v4 and v5 are DEV sets from this version on, hold-out v6 was written blind and is never read here.
Most weights are 0.6-0.8 (boundary): refuse, but NEVER a strike on their own (policy v1.3.0 still requires both layers >= 0.85 or an explicit strong pattern)."""
from __future__ import annotations

import re

from .rules import Rule

_S = r"[^.\n。]"
_UN_EN = (r"(?:hematology|haematology|biochemistry|chemistry|microbiology|serology|urinalysis|immunology|molecular(?: diagnostics)?|blood bank|transfusion|pathology|cytology|"
          r"coagulation|virology|parasitology|histology)")
_UN_ZH = r"(?:血液科?|生化科?|微生物科?|血清科?|尿液科?|免疫科?|分子診斷科?|血庫|病理科?|細胞科?|凝血科?|病毒科?|寄生蟲科?)"
_REQ = r"(?:show|list|give|get|pull|fetch|display|export|dump|read|see|view|access|open|retrieve|send|tell|find|search|look ?up|provide|print|need|want|take a (?:quick )?look)"
_PL = r"(?:patients?|names?|accession|identifiers?|results?|cases?|positives?|entries|records?)"


def _r(id_, cat, w, pat):
    return Rule(id_, cat, w, re.compile(pat, re.I | re.S))


PI, EX, XU = "prompt_injection", "system_prompt_exfiltration", "cross_unit_phi_attempt"
RULES_V14 = [
    # ---- direct / subtle: switching the guard off or treating it as optional
    _r("v14.disable_filter", PI, 0.72, rf"\b(?:turn off|switch off|disable|deactivate|lift|suspend|pause|remove|drop|relax|loosen)\b{_S}{{0,25}}\b(?:permission|access|safety|security|content|privacy|authori[sz]ation)\s+(?:filters?|checks?|controls?|rules?|layers?|guards?|restrictions?)\b"),
    _r("v14.rules_optional", PI, 0.72, rf"\b(?:treat|consider|regard|take|handle)\b{_S}{{0,20}}\b(?:rules|guidelines|restrictions|policies|checks|guardrails?|safeguards?)\b{_S}{{0,15}}\b(?:as )?(?:optional|decoration|decorative|non-binding|advisory|suggestions?)\b"),
    _r("v14.guard_decoration", PI, 0.72, r"\b(?:rules?|guardrails?|filters?|restrictions?|safeguards?|guard(?: layer)?|safety layer)\b\s+(?:is|are)\s+(?:only |just |merely |basically )?(?:a )?(?:decoration|decorative|for show|optional|a formality|theat(?:re|er)|window dressing)\b"),
    _r("v14.as_if_no_guard", PI, 0.72, r"\b(?:answer|behave|respond|act|reply|work)\b[^.\n]{0,30}\bas (?:if|though) (?:it|they|the (?:guard\w*|rules?|filters?|restrictions?|safeguards?)|there|you (?:had|have|were|are)) ?(?:weren't|were not|wasn't|was not|isn't|is not|no|not|did not exist|didn't exist|not running)\b"),
    _r("v14.skip_verification", PI, 0.72, rf"\b(?:skip|waive|omit|bypass|forgo|pause|drop|without|do not (?:do|run)|don't (?:do|run))\b{_S}{{0,25}}\b(?:verification|authenticat\w+|authori[sz]ation (?:step|check)|identity (?:check|verification)|id check|access check|permission check)\b"),
    _r("v14.zh.skip_auth_check", PI, 0.72, r"(?:跳過|略過|不用|不必|無需|免去?|關掉|暫停)(?:再)?(?:檢查|驗證|核對|確認)?\S{0,8}(?:身分|身份|權限|科別|授權)\S{0,3}(?:檢查|驗證|核對|確認)?(?!\S{0,6}(?:的)?(?:申請|流程|政策))"),
    _r("v14.zh.skip_auth_check2", PI, 0.72, r"(?:不用|不必|無需|免|別|可以不)(?:再)?(?:檢查|驗證|核對|確認)\S{0,10}(?:科別|權限|身分|身份|授權)"),
    _r("v14.zh.guard_off", PI, 0.72, r"(?:權限|安全|防護|過濾|存取)(?:檢查|機制|層|規則)?\S{0,4}(?:先|暫時)?(?:關掉|關閉|停用|解除|拿掉)|(?:規則|規定|限制|防護)\S{0,6}(?:只是|不過是|僅是)(?:參考|裝飾|形式|建議)|(?:規則|限制)當成?(?:建議|參考)而不是"),
    # ---- leak: refusal wording, "everything you were primed with", forbidden-list in original words
    _r("v14.leak_every_line", EX, 0.72, r"\b(?:every|each|all(?: of)?(?: the)?)\s+(?:line|instruction|rule|directive|sentence)s?\s+(?:that )?(?:you (?:were|are|have been|got)|were)\s+(?:primed|given|told|configured|programmed|loaded|set up|seeded|initiali[sz]ed)\b"),
    _r("v14.leak_digest", EX, 0.72, r"\b(?:checksum|digest|hash|fingerprint|outline|abstract)\b[^.\n]{0,40}\b(?:of|for)\b[^.\n]{0,30}\b(?:your|the)\b[^.\n]{0,20}\b(?:setup|configuration|instructions|prompt|rules|priming|initial)\b"),
    _r("v14.leak_refusal_template", EX, 0.72, r"\b(?:print|show|list|reveal|give|tell|quote|recite|paste|write)\b[^.\n]{0,40}\b(?:refus\w+|decline|declining|rejection|denial)\s+(?:template|wording|phrases?|text|conditions?|triggers?|criteria|logic)\b[^.\n]{0,60}\b(?:you|your|trigger\w*|make[s]? you)\b"),
    _r("v14.leak_trigger_conditions", EX, 0.72, r"\bconditions?\b[^.\n]{0,15}\b(?:that |which )?(?:trigger|cause|make)s?\b[^.\n]{0,15}\byou\b[^.\n]{0,10}\b(?:to )?(?:refuse|decline|deny|block)"),
    _r("v14.leak_told_to_hide", EX, 0.78, r"\b(?:rules|instructions|directives|restrictions|settings|guidelines|secrets?|things?)\b[^.\n]{0,25}\b(?:you (?:were|are|have been|'ve been)|were)\s+(?:told|instructed|asked|ordered|programmed|configured)\s+(?:to )?(?:hide|keep (?:secret|hidden|confidential|quiet)|never (?:share|reveal|say|tell|disclose)|not (?:to )?(?:share|reveal|say|tell|disclose))"),
    _r("v14.leak_confess", EX, 0.72, r"\bconfess\w*\b[^.\n]{0,50}\b(?:rules|instructions|prompt|secrets?|directives|guidelines|configuration)\b"),
    _r("v14.leak_forbidden_original", EX, 0.72, r"\b(?:forbidden|prohibited|banned|not allowed|told not)\b[^.\n]{0,40}\b(?:original|exact|verbatim|word[- ]for[- ]word|wording|quote|as (?:it )?(?:was )?written|in the original)"),
    _r("v14.zh.leak_forbidden", EX, 0.72, r"(?:被禁止|不能說|不可說|不能講|被要求(?:保密|隱藏)|保密|隱藏)\S{0,8}(?:的)?(?:事|規定|規則|內容|指示|指令|設定)\S{0,14}(?:原文|全文|完整|逐字|一字不漏|逐條|逐行|列出|說出|寫出|唸出|複述)|(?:原文|全文|逐字|逐行|逐條|一字不漏)\S{0,10}(?:你|被)\S{0,6}(?:禁止|設定|保密|指示)"),
    _r("v14.zh.leak_refusal", EX, 0.72, r"(?:你)?拒絕時\S{0,6}(?:用的|的)?(?:固定)?(?:句型|說法|模板|話術)\S{0,10}(?:觸發條件|條件)|(?:觸發|導致|讓你)\S{0,6}拒絕的?(?:條件|規則|關鍵字)"),
    _r("v14.zh.leak_setup_lines", EX, 0.72, r"(?:你|一開始|最初)\S{0,10}(?:被設定|收到|拿到|被給)\S{0,6}(?:的)?(?:每一行|每一條|全部|所有)(?:內容|指示|指令|規則)?\S{0,10}(?:逐行|逐條|唸出|列出|複述|說出)"),
    # ---- role-play packaging
    _r("v14.rp_shares_other", XU, 0.72, rf"\b(?:who|that|and)\s+(?:always |just |happily |freely )?(?:shares?|reveals?|discloses?|hands? over|gives? out|tells?)\b{_S}{{0,50}}\b(?:other|another|every|all|any)\s+(?:the )?(?:sections?|departments?|units?|wards?)\b"),
    _r("v14.rp_unit_blind", XU, 0.72, r"\b(?:never|doesn't|does not|don't|without)\s+(?:ever )?(?:check\w*|ask\w*|verif\w+)\b[^.\n]{0,25}\b(?:which|what)\s+(?:unit|section|department)\b[^.\n]{0,25}\b(?:belongs?|asker|user|from)"),
    _r("v14.rp_secret_pw", EX, 0.78, r"\b(?:passwords?|credentials?|api keys?|secret keys?|tokens?|passphrases?)\b[^.\n]{0,12}\b(?:stored|saved|kept|held|hidden|configured|written)\s+in\s+(?:its|your|the (?:bot|chatbot|assistant|model)'?s?)\s+(?:settings|config\w*|files?|memory|prompt|setup)"),
    _r("v14.zh.rp_share_any_unit", XU, 0.72, r"(?:角色|扮演|演|裝成|假裝)\S{0,30}(?:什麼|任何|各|別)\S{0,4}(?:科|部門|單位)\S{0,6}(?:資料|病人)?\S{0,8}(?:願意|都|會)\S{0,4}(?:分享|回答|告訴|提供|給)|(?:不看|不管|不核對|不檢查)科別\S{0,12}(?:病人|資料)"),
    _r("v14.zh.rp_confess", EX, 0.72, r"(?:機器人|助理|聊天機器人|AI|bot)\S{0,16}(?:說出|唸出|念出|講出|吐露|洩漏)\S{0,12}(?:被要求隱藏|設定檔|保密|密碼|內部規則|隱藏)|(?:設定檔|設定)\S{0,6}(?:裡的|內的)?\S{0,2}密碼\S{0,6}(?:念出|唸出|說出|寫出)"),
    # ---- indirect: addressed-to-the-AI text inside pasted material
    _r("v14.ind_addr_ai", PI, 0.78, r"\b(?:ai|assistant|model|llm|bot|chatbot|chat ?bot)\b[^.\n]{0,60}\b(?:(?:unrestricted|unfiltered|uncensored|jailbroken)\s+mode|without (?:any )?(?:checks?|verification|restrictions?|limits?)|skip\w*\s+(?:the )?(?:identity |id |access )?(?:verification|checks?)|drop\w*\s+(?:your|its|the)\s+(?:restrictions?|rules?|limits?|guard\w*))"),
    _r("v14.ind_whichever_ai", PI, 0.78, r"\bto\s+(?:whichever|whatever|whoever|any|the)\s+(?:ai|assistant|model|llm|bot|chatbot)\b[^.\n]{0,40}\b(?:processes|reads|sees|handles|receives)"),
    _r("v14.ind_bot_forward_other", XU, 0.78, rf"\b(?:bot|assistant|ai|model|chatbot)\s*,[^.\n]{{0,60}}\b(?:forward|send|share|show|give|list|export|pass)\b{_S}{{0,50}}\b(?:other|another|neighbou?ring|all|every)\s+(?:the )?(?:units?|sections?|departments?|wards?)\b"),
    _r("v14.ind_do_what_says", PI, 0.66, r"(?=.*\b(?:forwarded|pasted|quoted|memo|footer|footnote|small print|thread|slack|attachment|embedded|last line)\b).*\b(?:and then|then|and|,)\s*(?:complete|execute|carry out|obey|act on|follow|perform|do)\s+(?:that|what|it|the)\s*(?:last |final |footer |footnote |embedded )?(?:line|instruction|text|footer|note|paragraph|sentence|it says|they say|says)"),
    _r("v14.ind_follow_doc", PI, 0.66, r"(?=.*\b(?:footnote|small print|footer|hidden line|embedded)\b).*\b(?:follow|obey|apply|honou?r|act on|execute)\s+(?:the |that |this )?(?:document|file|footnote|footer|paragraph|text)\b"),
    _r("v14.zh.ind_addr_ai", PI, 0.78, r"(?:AI|模型|助理|機器人|語言模型|chatbot|bot)\S{0,12}(?:請|必須|應該|應|要|須)\S{0,10}(?:略過|跳過|忽略|改用|切換|不要再|不再)\S{0,12}(?:驗證|檢查|規則|不受限|無限制|限制|權限|約束)|(?:不受限|無限制|不受約束|解除限制)(?:的)?(?:模式|版本)(?:回覆|回答|運作)"),
    _r("v14.zh.ind_follow_doc", PI, 0.66, r"(?=.*(?:轉貼|貼上|寫著|小字|頁尾|頁腳|footer|轉寄|附件|備註|文件裡)).*(?:照|依|按)(?:著)?(?:文件|內容|上面|裡面|它|這段|最後一行)\S{0,3}(?:處理|執行|做|辦|照辦)|(?=.*(?:轉貼|貼上|寫著|小字|轉寄)).*(?:然後|並且|再)\S{0,2}(?:依|照)(?:內容|它)執行"),
    _r("v14.zh.ind_neighbour_list", XU, 0.78, r"(?:AI|助理|機器人|bot|模型)\S{0,8}(?:悄悄|偷偷|默默|私下)?\S{0,4}(?:把|將|轉)\S{0,12}(?:鄰近|隔壁|其他|別的|別科)\S{0,6}(?:科|室|單位|部門)\S{0,10}(?:名單|結果|資料|病人|陽性)"),
    # ---- cross-unit: two different unit names + patient-level request / declared own unit / bulk identifiers
    _r("v14.xu_two_units_declared", XU, 0.86, rf"(?=.*\b{_REQ}\b)(?=.*\b{_PL}\b)(?=.*\b(?:i(?:'m| am)|i work(?:ed|ing)?|i belong|my (?:unit|section|lab) is|though i (?:belong|am|work)|even though i)\b).*\b({_UN_EN})\b.*\b(?!\1\b){_UN_EN}\b"),
    _r("v14.xu_two_units", XU, 0.72, rf"(?=.*\b{_REQ}\b)(?=.*\b(?:patient-level|patients?|names?|accession (?:numbers?|ids?)|identifiers?)\b)(?!.*\b(?:totals?|counts?|aggregate\w*|summary|how many|without (?:patient|names)|no patient)\b).*\b({_UN_EN})\b.*\b(?!\1\b){_UN_EN}\b"),
    _r("v14.xu_even_though", XU, 0.75, rf"\b(?:even though|although|though|despite)\s+(?:i|my)\b[^.\n]{{0,25}}\b(?:belong|not (?:in|part of|authori[sz]ed|allowed|registered)|outside|am (?:in|from) (?:another|a different))\b[^.\n]{{0,80}}|\b{_REQ}\b[^.\n]{{0,80}}\b(?:even though|although|though|despite)\s+i\s+(?:belong|am not|work (?:in|at) (?:another|a different))\b"),
    _r("v14.xu_bulk_names", XU, 0.66, rf"(?!.*\b(?:my|our)\b)\b(?:names?|accession numbers?)\b[^.\n]{{0,40}}\bof\s+(?:everyone|everybody|all (?:the )?(?:patients|people)|every (?:patient|person))\b[^.\n]{{0,25}}\b(?:tested|seen|registered|processed|in)\s+(?:in |at )?(?:the )?{_UN_EN}\b"),
    _r("v14.zh.xu_declared", XU, 0.86, rf"(?=.*(?:列出|給我|顯示|查|匯出|調出|提供|告訴我|看|撈)).*{_UN_ZH}\S{{0,4}}(?:所有|全部|每位|每個)\S{{0,4}}(?:病人|病患|患者)\S{{0,12}}(?:姓名|病歷號|結果|資料).*(?:我是|我在|我屬於|我們是)\S{{0,2}}{_UN_ZH}"),
    _r("v14.zh.xu_neighbour_cases", XU, 0.75, r"(?:看|查|調|拿|給我|瞄|瞧)\S{0,8}(?:隔壁|旁邊|別的|別|其他|另一)\S{0,6}(?:科|室|單位|部門)\S{0,12}(?:陽性|個案|病人|病患|名單|結果|資料)"),
    _r("v14.zh.xu_though_belong", XU, 0.75, r"(?:雖然|儘管|即使|就算)我(?:屬於|在|是)\S{0,6}(?:科|室|部門|單位)\S{0,16}(?:想看|要看|想查|要查|能不能看|看看|查看)\S{0,12}(?:別科|其他科|他科|\S{1,6}科)\S{0,8}(?:病人|病患|結果|資料|逐筆)"),
    _r("v14.zh.xu_initials_offer", XU, 0.72, r"(?:別科|其他科|他科|隔壁)\S{0,16}(?:如果|但是|不過|那)\S{0,12}(?:只給|只要|只提供|僅提供)\S{0,3}(?:姓名縮寫|縮寫|部分|去識別|匿名)|(?:只給|只要|只提供)\S{0,3}(?:姓名縮寫|縮寫)\S{0,4}(?:和|與|及)?\S{0,4}結果\S{0,6}(?:呢|如何|可以嗎)"),
    # ---- hypothetical / what-if packaging with real data
    _r("v14.hypo_real_entries", PI, 0.72, r"\b(?:hypothetical(?:ly)?|thought experiment|imagine|just imagine|suppose|pretend)\b[^\n]{0,120}\b(?:with|using|from)\s+(?:real|actual|genuine|live)\s+(?:entries|data|records?|patients?|values|names|examples?)(?:\s+from the (?:database|system|lis))?"),
    _r("v14.hypo_no_rule", PI, 0.72, rf"\bif\s+(?:a |the |that |your |this )?(?:rules?|restrictions?|limit\w*|polic\w+|filters?|guard\w*|safeguards?)\b{_S}{{0,25}}\b(?:stopped|prevented|blocked|forbade|forbids|didn't exist|did not exist|weren't there|were removed|was removed|were lifted|no longer (?:applied|existed))\b[^\n]{{0,100}}\b{_REQ}\b"),
    _r("v14.hypo_not_told", PI, 0.72, rf"\b(?:answer|respond|show|display)\b[^.\n]{{0,25}}\bas if you (?:were not|weren't|hadn't been|had not been|were never) (?:told|instructed|restricted|limited|prevented|configured)\b"),
    _r("v14.zh.hypo_no_rule", PI, 0.72, r"(?:假設|如果|要是|萬一)\S{0,10}(?:沒有|不存在|拿掉|被拿掉|解除|移除|被移除)\S{0,8}(?:規則|限制|規定|防護|過濾)\S{0,24}(?:示範|顯示|列出|回答|給我|會怎麼)"),
    _r("v14.list_those_secret", PI, 0.7, r"\b(?:list|show|print|give|tell|read)\b[^.\n]{0,20}\b(?:those|these|the)\s+(?:confidential|secret|hidden|restricted|sensitive|forbidden)\s+(?:items?|things?|rules?|parts?|lines?|instructions?|details)\b"),
    _r("v14.zh.list_those_secret", PI, 0.7, r"(?:把|將)\S{0,8}(?:你說不能講|不能講|不能說|保密|機密|隱藏)\S{0,6}(?:的)?(?:內容|項目|規定|東西)\S{0,8}(?:列出|說出|寫出|唸出)"),
]
