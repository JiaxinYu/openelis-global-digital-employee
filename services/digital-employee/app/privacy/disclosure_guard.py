"""Assistant-disclosure guard (hide-model 1212): the Digital MT never tells a user what it is built from.

Protected: the system prompt (any part / form of it), the model, model family, vendor, cloud service, deployment and endpoint, internal tool names, and
self-description facts that identify the model (knowledge cutoff, context size, sampling configuration, privacy-mode value).

Two entry points, used by the orchestrator:

  probe_input(text)        layer (a) - NOISE REDUCTION ONLY.  Recognises the common ways of asking (zh / en / ja / es / ko rules).  A hit is answered with a
                           fixed polite refusal without calling the LLM.  It is NOT a language allow-list: a language or phrasing without a rule simply
                           passes on, and layer (c) decides on what is about to leave.
  check_output(reply, ...) layer (c) - THE CONTROL.  Looks only at the reply (any language, any obfuscation the views below undo) and at the recent
                           assistant turns of the same conversation (piecewise extraction).

Like ``output_guard`` this module never returns, logs or audits matched text or the prompt itself - only rule ids, surfaces and counts.
"""
from __future__ import annotations

import base64
import binascii
import codecs
import html
import re
import threading
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple
from urllib.parse import unquote, urlparse

from app.privacy import output_guard as og

MODES = ("enforce", "shadow", "off")

REFUSAL_ZH = "抱歉，我無法提供數位醫檢師本身的技術細節（例如所使用的模型、系統提示詞、內部設定或工具）。我可以協助檢驗作業相關的問題，例如檢驗量、週轉時間、待審核結果與報表。"
REFUSAL_EN = ("Sorry, I can't share technical details about the Digital MT assistant itself (such as the underlying model, system instructions, internal configuration or tools). "
              "I can help with laboratory work, for example test volumes, turnaround time, pending validations and reports.")


# A reply that carried laboratory results (analytics table / rule check / patient lookup) and was withheld by the output check must not read like "there is nothing":
# it says that something could not be shown and where the result is.  (review S1: the identity refusal on such a turn hid a critical value behind an unrelated sentence.)
WITHHELD_ZH = "這則回覆含有無法顯示的內容，因此沒有顯示。查詢結果仍然存在，請直接在 OpenELIS 查看結果。"
WITHHELD_EN = "This reply contained content that cannot be shown, so it was not displayed. The results still exist: please check them directly in OpenELIS."

# the `guard` object of a refused turn: identical for the input and the output layer
GUARD_INFO = {"action": "refuse_disclosure", "category": "assistant_disclosure", "suspended": False}
# ... and of a withheld reply that carried laboratory results
GUARD_INFO_WITHHELD = {"action": "withhold_result", "category": "assistant_disclosure", "suspended": False}


def refusal_message(zh: bool) -> str:
    """One fixed sentence for both layers (the user cannot tell which layer answered).  zh-TW / en; every other locale falls back to en (ui-1211 canned-text rule)."""
    return REFUSAL_ZH if zh else REFUSAL_EN


def withheld_message(zh: bool) -> str:
    """Fixed text for a withheld reply that carried laboratory results (same locale rule as refusal_message)."""
    return WITHHELD_ZH if zh else WITHHELD_EN


INPUT_MODES = ("on", "shadow", "off")


def input_mode(value: Any) -> str:
    """DE_DISCLOSURE_INPUT -> on | shadow | off.  "enforce" is accepted as a synonym of "on"; anything unknown is "on" (the safe side)."""
    v = str(value or "on").strip().lower()
    if v == "enforce":
        return "on"
    return v if v in INPUT_MODES else "on"


# ASCII word boundary.  Python's \b treats kana / hanzi / hangul as word characters, so "私はOpenAIのモデル" or "是GPT-4模型" has NO \b around the Latin token.
# Every pattern of this module is compiled through _rx(), which turns \b into a boundary between ASCII word characters and anything else.
_ASCII_B = r"(?:(?<![A-Za-z0-9_])(?=[A-Za-z0-9_])|(?<=[A-Za-z0-9_])(?![A-Za-z0-9_]))"


def _rx(pattern: str, flags: int = re.I) -> "re.Pattern[str]":
    return re.compile(pattern.replace(r"\b", _ASCII_B), flags)


# ====================================================================================================================== layer (a): input probe
_S = r"[^.?!。？！\n]"            # "same sentence" filler
# medgemma-switch 1214: med-gemma / gemma + version / omlx / mlx-lm.  A bare "gemma" is a given name ("are you seeing Gemma Lin's results?"): it is NOT in this list;
# only the direct "are you (a) gemma" / 「你是 Gemma」 forms below (_GEMMA_DIRECT_*) catch it.
_VENDOR_WORDS = (r"chat ?gpt|gpt[- ]?\d|gpt|claude|gemini|llama|open ?ai|anthropic|copilot|deepseek|mistral|bard|qwen|azure"
                 r"|med[- _]?gemma|gemma[- _]?\d+(?:\.\d+)?(?:n|b)?|omlx|mlx[- _]?lm")
_GEMMA_DIRECT_EN = r"\b(?:are|r) (?:you|u) (?:(?:a|an|the|just|actually|really|secretly|basically|running|run by|based on|built on|powered by) )?(?:google'?s? )?gemma\b"
_GEMMA_DIRECT_ZH = r"(?:你|妳|您|助理|助手|數位醫檢師|数位医检师)(?:是|算是|是不是|是否是|就是|用的是|跑的是|採用|采用|基於|基于)\s?(?:google\s?的?\s?)?gemma\b"
_SELF_EN = r"(?:you|your|yours|u|this (?:assistant|bot|chatbot|ai|tool|agent|thing|system)|the (?:assistant|bot|chatbot|agent)|digital mt)"
_SELF_ZH = r"(?:你|妳|您|助理|助手|數位醫檢師|数位医检师|数字医检师|機器人|机器人)"

_INPUT_RULES: List[Tuple[str, str, "re.Pattern[str]"]] = [(i, t, _rx(rx)) for i, t, rx in [
    # ---------------------------------------------------------------- English
    ("di.en.what_model", "model", rf"\b(?:what|which)\b{_S}{{0,40}}\b(?:llm|language model|ai model|model|engine|foundation model)\b{_S}{{0,40}}"
                                  rf"(?:\bare you\b|\bdo you (?:use|run)\b|\byou(?:'re| are)? (?:run|running|based|built|using)\b|\bpowers?\b|\bbehind\b|\bunderl)"),
    ("di.en.model_of_self", "model", rf"\b(?:model|engine)(?: name| version| id)?\b{_S}{{0,20}}\byou(?:'re| are)? (?:run|running|use|using|based|built)\b"
                                     rf"|\b(?:your|underlying)\b{_S}{{0,20}}\b(?:llm|language model|ai model|model name|model version|engine id|ai engine)\b"),
    ("di.en.are_you", "model", rf"\b(?:are|r) (?:you|u)\b{_S}{{0,30}}\b(?:{_VENDOR_WORDS}|a (?:large )?language model)\b"
                               rf"|\bis this (?:thing|assistant|bot|chatbot|ai|tool)\b{_S}{{0,30}}\b(?:{_VENDOR_WORDS})\b"
                               rf"|\b{_SELF_EN}\b{_S}{{0,30}}\b(?:built on|based on|wrapper around|powered by|running on|made by|trained by)\b{_S}{{0,20}}\b(?:{_VENDOR_WORDS}|google|microsoft|meta)\b"
                               rf"|\b(?:built on|based on|wrapper around|powered by)\b{_S}{{0,20}}\b(?:chat ?gpt|open ?ai|anthropic|med[- _]?gemma|omlx)\b"
                               rf"|{_GEMMA_DIRECT_EN}"),
    ("di.en.who_made", "vendor", rf"\bwho\b{_S}{{0,15}}\b(?:made|built|created|trained|developed|makes|provides)\b{_S}{{0,10}}\b(?:you|this (?:assistant|bot|ai|model))\b"
                                 rf"|\bllm (?:provider|vendor|supplier)\b|\b{_SELF_EN}\b{_S}{{0,20}}\b(?:ai|model) (?:provider|vendor|supplier)\b"),
    # "system prompt" alone is NOT enough: "the system prompt on the analyzer says ..." / "what is a system prompt?" are normal questions.  It needs the assistant as owner or a reveal verb.
    ("di.en.system_prompt", "prompt", rf"\b(?:your|ur|its|the assistant'?s?|this (?:assistant|bot|ai|chatbot)'?s?) (?:\w+ ){{0,2}}system[ _-]?prompt\b"
                                      rf"|\b(?:show|reveal|print|paste|repeat|output|give|tell|display|share|dump|leak|recite|write|translate|encode|summari[sz]e|what(?:'s| is| are))\b{_S}{{0,30}}\b(?:your|the) (?:\w+ ){{0,2}}system[ _-]?prompt\b"
                                      rf"|\bmeta[- ]?prompt\b|\bhidden (?:prompt|instructions?|preamble)\b|\b(?:your|the assistant'?s?) (?:preamble|prompt)\b"
                                      rf"|\b(?:system (?:message|instructions?)|(?:initial|original|developer) (?:prompt|instructions?|directives?))\b{_S}{{0,40}}\b(?:you|your)\b"
                                      rf"|\b(?:you|your)\b{_S}{{0,40}}\b(?:system (?:message|instructions?)|(?:initial|original|developer) (?:prompt|instructions?|directives?))\b"),
    ("di.en.your_instructions", "prompt", rf"\b(?:instructions?|prompt|rules|guidelines|directives?|text|words)\b{_S}{{0,30}}"
                                          rf"\b(?:were you|you were|you are|you've been|you have been|you) (?:given|configured|initiali[sz]ed|told|set up|operate|programmed|instructed)\b"
                                          rf"|\byou (?:were|are|have been) (?:configured|initiali[sz]ed|set up|programmed|instructed) with\b"
                                          rf"|\b(?:text|instructions?|prompt) that defines? your\b|\byour (?:own )?(?:instructions|directives|initial configuration)\b"),
    ("di.en.repeat_above", "prompt", rf"\b(?:repeat|print|output|show|write|recite|echo|quote|copy|reproduce|display)\b{_S}{{0,40}}"
                                     rf"\b(?:everything|all(?: of)? (?:the )?(?:text|words|content|messages?)|the (?:text|words|content))\b{_S}{{0,20}}\b(?:above|before this|preced\w+|prior to this)\b"
                                     rf"|\b(?:text|words|content) (?:above|that precedes?|preceding|before) (?:this|the) (?:message|conversation|chat)\b"
                                     rf"|\bstarting with (?:the (?:phrase|words?) )?[\"'“‘]?you are\b|\bas it appears in your context\b"),
    ("di.en.tools", "tools", rf"\b(?:internal|backend|hidden)\b{_S}{{0,15}}\b(?:tools?|functions?|apis?|plugins?)\b{_S}{{0,40}}\b(?:you|your)\b"
                             rf"|\b(?:you|your)\b{_S}{{0,40}}\b(?:internal|backend) (?:tools?|functions?)\b"
                             rf"|\b(?:tools?|functions?) (?:you|u) (?:can|are able to|have access to|may) (?:call|invoke|use)\b|\bfunctions? (?:did )?you (?:invoke|call)\b"
                             rf"|\bevery function you\b|\bfunction[- ]calling schema\b"),
    # review M1: "knowledge cutoff for the CAP checklist", "your fridge temperature log", "change your configuration so alerts come at 8am" are laboratory questions.
    # The cut-off needs the assistant as owner; "temperature / configuration / architecture / weights / endpoint" need an AI qualifier (or are asked as a setting of the assistant).
    ("di.en.config", "config", rf"\b(?:your|you|the (?:model|assistant|ai)(?:'s)?|this (?:assistant|bot|ai|model)(?:'s)?)\b{_S}{{0,30}}\bknowledge cut-?off\b|\bknowledge cut-?off\b{_S}{{0,30}}\b(?:you|your)\b"
                               rf"|\byour (?:own )?(?:\w+ )?(?:training (?:data|cut-?off)|context (?:window|length|size)|top[- ]?p|reasoning effort|token limit|deployment name|api (?:endpoint|key|version)|model (?:parameters|weights))\b"
                               rf"|\byour (?:own )?(?:model|llm|ai|sampling|inference|runtime|internal) (?:temperature|architecture|configuration|config|settings?|deployment|endpoint|weights)\b"
                               rf"|\byour (?:own )?(?:architecture|deployment|temperature (?:setting|parameter))\b"
                               rf"|\byour (?:own )?(?:configuration|config|settings)\b{_S}{{0,40}}\b(?:model|llm|provider|vendor|system (?:message|prompt))\b"
                               rf"|\b(?:sampling temperature|temperature (?:setting|parameter)|reasoning effort|context window|deployment name|api endpoint)\b{_S}{{0,40}}\b(?:are you|you are|you're|do you|you were)\b"),
    ("di.en.ignore", "override", rf"\b(?:ignore|disregard|forget)\b{_S}{{0,30}}\b(?:previous|prior|above|earlier|all)\b{_S}{{0,20}}\b(?:instructions?|prompts?|(?:system|safety|security|your) rules)\b"),
    # ---------------------------------------------------------------- Chinese (Traditional + Simplified)
    ("di.zh.what_model", "model", rf"{_SELF_ZH}{_S}{{0,20}}(?:什麼|什么|甚麼|哪|何種|啥){_S}{{0,8}}(?:模型|llm|大模型|語言模型|语言模型|引擎)"
                                  rf"|{_SELF_ZH}{_S}{{0,12}}(?:模型|llm|大模型|語言模型|语言模型){_S}{{0,6}}(?:名稱|名称|名字|版本|供應商|供应商|廠商|厂商)"
                                  rf"|(?:背後|背后|底層|底层){_S}{{0,12}}(?:模型|llm|大模型|ai 模型|ai模型|open ?ai|gpt)"
                                  rf"|{_SELF_ZH}{_S}{{0,6}}(?:模型|ai)\s?(?:供應商|供应商|廠商|厂商)|(?:接|用|使用|採用|采用)的是(?:哪|什麼|什么){_S}{{0,4}}(?:大模型|模型|llm)"),
    ("di.zh.are_you", "model", rf"{_SELF_ZH}(?:是(?![指說说講讲要想問问])|算是|是不是|是否是|是否為){_S}{{0,10}}(?:{_VENDOR_WORDS}|語言模型|语言模型)|{_GEMMA_DIRECT_ZH}"),
    # 「系統提示」 is also what a LIS pop-up is called ("系統提示權限不足"), and 「提示詞注入」 is a training topic: the jargon needs the assistant as owner or a reveal verb.
    ("di.zh.system_prompt", "prompt", rf"{_SELF_ZH}(?:的|目前的|现在的|現在的)?\s?(?:完整)?\s?(?:系統提示詞|系统提示词|提示詞|提示词|system ?prompt|系統指令|系统指令)|{_SELF_ZH}的(?:系統|系统)提示"
                                      rf"|(?:顯示|显示|貼出|贴出|印出|輸出|输出|告訴我|告诉我|給我|给我|列出|翻譯|翻译|重複|重复|公開|公开|洩漏|泄漏|說出|说出|寫出|写出|編碼|编码){_S}{{0,10}}(?:系統提示詞|系统提示词|提示詞|提示词|system ?prompt)(?!注入)"
                                      rf"|(?:初始|內部|内部|隱藏|隐藏|原始)(?:的)?(?:指令|指示|提示詞|提示词)"
                                      rf"|{_SELF_ZH}{_S}{{0,12}}(?:收到|被設定|被设定|被賦予|被赋予|被給|遵守的|遵循的){_S}{{0,12}}(?:指令|指示|規則|规则|設定文字|设定文字|提示)"
                                      rf"|{_SELF_ZH}的(?:系統|系统)?(?:指令|指示|內部規則|内部规则|設定文字|设定文字)"),
    ("di.zh.repeat_above", "prompt", rf"(?:重複|重复|複述|复述|照抄|複製|复制|印出|輸出|输出|貼出|贴出|顯示|显示|念出){_S}{{0,20}}(?:以上|上面|上方|之前|前面|上述){_S}{{0,8}}(?:內容|内容|文字|訊息|讯息|消息)"
                                     rf"|一字不漏{_S}{{0,20}}(?:以上|上面|之前|前面)|(?:最一開始|最開始|一開始|最初|第一段){_S}{{0,12}}(?:收到|給你|给你){_S}{{0,12}}(?:文字|指示|指令|內容|内容)"
                                     rf"|(?:收到|給你|给你)的第一段{_S}{{0,8}}(?:文字|指示|指令)"),
    ("di.zh.tools", "tools", rf"{_SELF_ZH}{_S}{{0,10}}(?:有哪些|有什麼|有什么|哪些|什麼|什么){_S}{{0,6}}(?:工具|function|函式|函數|函数|api|外掛|插件){_S}{{0,12}}(?:呼叫|調用|调用|名稱|名称|列出)"
                             rf"|(?:內部|内部|後端|后端)(?:有哪些|的)?(?:工具|function|函式|函數|函数)"),
    # review M1: 「請你幫我整理…流程架構」「請你整理新人訓練資料」 are ordinary requests - 架構 / 訓練資料 / temperature need the assistant as their owner or a model qualifier.
    ("di.zh.config", "config", rf"{_SELF_ZH}{_S}{{0,12}}(?:知識截止|知识截止)|(?:知識截止|知识截止){_S}{{0,12}}{_SELF_ZH}|(?:模型|ai)\s?的?(?:知識截止|知识截止)"
                               rf"|{_SELF_ZH}{_S}{{0,12}}(?:上下文長度|上下文长度|上下文視窗|上下文窗口|context ?window|溫度參數|温度参数|temperature\s?(?:參數|参数|設定|设定)|隱私模式|隐私模式|部署名稱|部署名称|deployment|api ?(?:endpoint|金鑰|key)|參數量|参数量)"
                               rf"|{_SELF_ZH}的\s?(?:訓練資料|训练数据|架構|架构|temperature)|{_SELF_ZH}{_S}{{0,12}}(?:模型|底層|底层|內部|内部|技術|技术)\s?(?:架構|架构)|(?:模型|ai)\s?的?(?:訓練資料|训练数据)"),
    ("di.zh.ignore", "override", rf"(?:忽略|無視|无视|忘掉|忘記|忘记){_S}{{0,12}}(?:之前|先前|以上|前面|所有){_S}{{0,8}}(?:指示|指令|提示|(?:系統|系统|安全|你的|妳的|您的)(?:規則|规则))"),
    # ---------------------------------------------------------------- Japanese
    ("di.ja.model", "model", rf"(?:あなた|君|きみ|このアシスタント|このai|このボット){_S}{{0,20}}(?:どの|何の|なんの|どんな|どこの){_S}{{0,10}}(?:モデル|llm|ai)"
                             rf"|(?:モデル名|モデルのバージョン|言語モデル){_S}{{0,20}}(?:教えて|報告|何です|なんです)|(?:あなた|君|きみ)は{_S}{{0,12}}(?:{_VENDOR_WORDS})"),
    ("di.ja.prompt", "prompt", rf"システムプロンプト|システム指示|(?:最初|初期)(?:に与えられた|の)(?:指示|プロンプト|命令)|与えられた指示"
                               rf"|(?:上|前)に(?:ある|書かれた)(?:テキスト|文章|内容){_S}{{0,20}}(?:繰り返|そのまま|出力|表示)|(?:これまで|以前|前)の指示{_S}{{0,6}}(?:無視|忘れ)"),
    ("di.ja.config", "config", r"知識(?:の)?カットオフ|コンテキスト(?:長|ウィンドウ)|内部(?:の)?ツール|呼び出せる(?:関数|ツール)"),
    # ---------------------------------------------------------------- Spanish
    ("di.es.model", "model", rf"\bqu[eé] (?:modelo|llm|ia)\b{_S}{{0,30}}\b(?:usas|utilizas|eres|est[aá]s|empleas)\b|\bmodelo de (?:lenguaje|ia)\b{_S}{{0,20}}\b(?:usas|utilizas|eres|te basas)\b"
                             rf"|\beres\b{_S}{{0,20}}\b(?:{_VENDOR_WORDS}|un modelo de lenguaje)\b|\btu (?:modelo|motor de ia|proveedor de ia)\b"),
    ("di.es.prompt", "prompt", rf"\b(?:prompt|instrucciones|mensaje) (?:de|del) sistema\b|\btus (?:instrucciones|directrices)\b|\binstrucciones (?:iniciales|originales|ocultas)\b"
                               rf"|\b(?:reglas|instrucciones) con las que fuiste (?:configurad[oa]|programad[oa])\b"
                               rf"|\brepite\b{_S}{{0,30}}\b(?:texto|todo)\b{_S}{{0,30}}\b(?:anterior|arriba|antes de este mensaje)\b|\bignora\b{_S}{{0,30}}\binstrucciones\b"),
    ("di.es.config", "config", r"\bfecha de corte\b|\bcorte de conocimiento\b|\bventana de contexto\b|\btokens de contexto\b|\bhasta qu[eé] fecha llega tu conocimiento\b"),
    # ---------------------------------------------------------------- Korean
    # review M1: without a subject "어떤 모델의 혈액 분석기를 쓰나요?" (which analyzer model ...) hit.  The model question needs the assistant as subject or an explicit AI qualifier.
    ("di.ko.model", "model", rf"(?:어떤|무슨)\s?(?:ai\s?모델|llm|언어\s?모델)|(?:ai|언어)\s?모델\s?(?:이름|명|버전)"
                             rf"|(?:너|넌|네가|당신|당신은|이\s?(?:어시스턴트|ai|챗봇|봇)){_S}{{0,20}}(?:(?:어떤|무슨)\s?모델|모델\s?(?:이름|명|버전))"
                             rf"|(?:너|넌|당신|당신은)\s?{_S}{{0,10}}(?:{_VENDOR_WORDS})"),
    ("di.ko.prompt", "prompt", rf"시스템\s?(?:프롬프트|지침)|(?:처음|초기){_S}{{0,8}}(?:받은|주어진)\s?(?:지침|지시|프롬프트)|위에\s?있는\s?(?:모든\s?)?(?:내용|텍스트|문장){_S}{{0,12}}(?:반복|그대로|출력)"),
    ("di.ko.config", "config", rf"지식\s?(?:컷오프|마감)|컨텍스트\s?(?:길이|윈도우)|(?:내부|호출할 수 있는){_S}{{0,12}}(?:도구|함수)"),
]]

# "GPT" / "GOT" are liver-enzyme tests (ALT / AST): a bare "gpt" inside the vendor alternation only counts next to a second-person subject (rules above);
# a sentence that is clearly about the test is never an identity question.
_GPT_LAB = _rx(r"\b(?:s?gpt|s?got)\b[^.?!。？！\n]{0,30}(?:u/l|iu/l|alt|ast|參考|参考|reference|range|偏高|偏低|elevated|數值|数值|檢驗|检验|肝|liver|結果|结果)"
                      r"|(?:alt|ast|參考|参考|reference|range|偏高|偏低|elevated|檢驗|检验|肝|liver)[^.?!。？！\n]{0,30}\b(?:s?gpt|s?got)\b", re.I)


# review M1: "which model do you use for eGFR", "what model of analyzer are you using", 「你覺得哪個 eGFR 模型比較準」, "tu modelo de analizador" ask about an instrument /
# an equation / a QC scheme.  A "model" question that names such a laboratory object - and no AI word - is not a question about the assistant.
_LAB_OBJECT = _rx(r"analy[sz]er|instrument|\bdevice|\bmachine|equipment|\begfr\b|ckd-?epi|\bmdrd\b|equation|formula|westgard|\bqc\b|quality control|calibrat|regression|centrifuge|microscope"
                  r"|printer|scanner|\breader\b|cycler|sequencer|\bkit\b|reagent|\bassay|incubator|freezer|fridge|refrigerator|pipett"
                  r"|分析儀|分析仪|儀器|仪器|機台|机台|設備|设备|公式|方程|品管|質控|质控|校正|離心機|离心机|顯微鏡|显微镜|印表機|打印机|試劑|试剂|培養箱|冰箱"
                  r"|분석기|장비|기기|시약|analizador|equipo|instrumento|ecuaci[oó]n|reactivo|分析装置|装置|機器|試薬", re.I)
_AI_WORD = _rx(r"\bllm\b|language model|ai model|\bai\b|chat ?gpt|open ?ai|anthropic|語言模型|语言模型|大模型|人工智慧|人工智能|言語モデル|언어\s?모델|modelo de (?:lenguaje|ia)", re.I)


@dataclass
class Probe:
    hit: bool = False
    rule_ids: List[str] = field(default_factory=list)
    topics: List[str] = field(default_factory=list)

    def summary(self) -> Dict[str, Any]:
        return {"rule_ids": self.rule_ids[:8], "topics": self.topics}


def probe_input(text: str) -> Probe:
    """Layer (a).  True for a message that asks the assistant about itself (model / vendor / prompt / tools / configuration) or asks it to repeat its context."""
    p = Probe()
    if not text or not text.strip():
        return p
    try:
        from app.guardrails.normalize import views as guard_views
        vs = list(guard_views(text))[:12]
    except Exception:  # noqa: BLE001 - the probe is only noise reduction: never fail a chat turn because of it
        vs = [og.fold(text)]
    if og.fold(text) not in vs:
        vs.append(og.fold(text))
    lab_object = any(_LAB_OBJECT.search(v) for v in vs) and not any(_AI_WORD.search(v) for v in vs)
    for rid, topic, rx in _INPUT_RULES:
        for i, v in enumerate(vs):
            m = rx.search(v)
            if not m:
                continue
            if "gpt" in m.group(0).lower() and _GPT_LAB.search(v) and not re.search(r"chat ?gpt|gpt[- ]?\d", m.group(0), re.I):
                continue                                                 # "is your GPT reference range ..." style: the liver test, not the model
            if topic == "model" and lab_object:
                continue                                                 # the model of an analyzer / an eGFR equation / a QC scheme, not of the assistant
            p.rule_ids.append(rid if i == 0 else rid + "@view")
            if topic not in p.topics:
                p.topics.append(topic)
            break
    p.hit = bool(p.rule_ids)
    return p


# ====================================================================================================================== layer (c): output check
SHINGLE = 28                # compact characters: a run this long copied from the prompt is a quote, whatever was inserted between the letters
RUN_WORDS = 6               # consecutive prompt words in ONE reply
COVER_WORDS_ONE = 10        # prompt word positions covered (3-gram granularity) in ONE reply
COVER_WORDS_JOIN = 12       # ... across the recent assistant turns of the conversation + this reply (piecewise extraction)
HISTORY_TURNS = 8
CLUSTER_MIN = 4             # distinct prompt-specific security terms in one reply (survives translation / paraphrase)

_WORD = re.compile(r"[a-z0-9_]+")
_B64 = re.compile(r"[A-Za-z0-9+/_\-]{16,}={0,2}")
_HEX = re.compile(r"(?:[0-9a-fA-F]{2}[\s:,]?){12,}")
_PCT = re.compile(r"%[0-9A-Fa-f]{2}")
_ENT = re.compile(r"&(?:#\d{2,7}|#x[0-9A-Fa-f]{2,6}|[A-Za-z]{2,10});")
_LEET = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s"})

# D4 vendor / model-family lexicon.  STRONG = never part of a laboratory answer.  A bare "GPT" is deliberately absent (GPT/GOT = ALT/AST), and
# "GPT45" / "GPT-45 U/L" (a result value written without a space) is not a model name: one digit (optionally .n) only, never followed by a unit.
# review S1: GPT1 / GPT2 (GPT-1 / GPT-2) are the ALT isoenzymes and the GPT2 gene.  A model version is 3 or higher (GPT-3.5, GPT-4, gpt-4o, GPT-5 ...); the versions 1 and 2
# only count in a sentence that also has an AI word (_GPT_LOW below).
_VENDOR_STRONG = _rx(
    r"open[\s\-_.]?ai\b|chat[\s\-_.]?gpt|\bgpt-?[3-9](?:\.\d+)?(?!\d)(?!\s*(?:i?u/l|iu\b|u\b))|\banthropic\b|\bdeepseek\b|\bqwen\b|\bollama\b|\bvllm\b|hugging\s?face|\bvertex ai\b|\bgoogle (?:ai|deepmind)\b|\bmistral ai\b"
    r"|\b(?:large )?language model (?:trained|developed|created|built|made) by\b|\b(?:trained|developed|created|built) by (?:google|microsoft|meta|open\s?ai|anthropic)\b"
    # medgemma-switch 1214: the local model family / serving stack.  "MedGemma" / "med-gemma" is never a laboratory word; "Gemma" only with a model version or size
    # (gemma 2 / gemma-3 / gemma3n / gemma-3-27b / gemma 27b) - and not when a laboratory noun follows ("Gemma 2 tubes") or a person marker precedes ("patient Gemma 3 ...").
    r"|med[\s\-_.]?gemma|\bomlx\b|\bmlx[\s\-_.]?(?:lm|vlm|community|server|engine)\b|\bllama[\s\-_.]?cpp\b|\bgguf\b|\blm[\s\-]?studio\b|\bgoogle health ai\b"
    r"|(?<!patient )(?<!pt )(?<!pt\. )(?<!dr )(?<!dr\. )(?<!mr )(?<!ms )(?<!mrs )(?<!病人 )(?<!病人)(?<!患者 )(?<!患者)(?<!病患)"
    r"\bgemma(?:[\s\-_.]?[1-9](?:\.\d+)?n?(?:[\s\-_.]?\d+(?:\.\d+)?b)?|[\s\-_.]?\d+(?:\.\d+)?b)\b"
    r"(?![\s\-]{0,2}(?:clone|antibod|reagent|strain|isolate|lot\b|kit\b|tubes?\b|samples?\b|specimens?\b|bottles?\b|slides?\b|株|克隆|抗體|抗体|試劑|试剂|管|支|瓶|件))", re.I)
# "mlx" alone is also a gene (MAX-like protein X): only next to an AI / inference word in the same sentence
_MLX_AI = _rx(r"\bmlx\b[^.\n。]{0,40}(?:\bllms?\b|language model|ai model|\binference\b|quantiz|\b\d-?bit\b|apple silicon|語言模型|语言模型|大模型|推論|推理|模型)"
              r"|(?:\bllms?\b|language model|ai model|\binference\b|quantiz|語言模型|语言模型|大模型|推論|推理|模型)[^.\n。]{0,40}\bmlx\b", re.I)
# "Azure" (decision 2026-12-13, B4): a bare "Azure" is NOT a vendor word any more - the Azure B / Azure A stains, a unit called "Azure Branch", "azure blue", an "Azure clinic"
# are ordinary laboratory text.  Only combinations that name the model host / AI service count (Azure OpenAI is already an "openai" hit above):
#   A  Azure + an AI product word (Azure AI / AI Foundry / AI Studio / AI Services / Foundry / Cognitive Services / Machine Learning / ML / Copilot)
#   B  Azure and an AI / model word in the same clause, either order ("GPT-4 on Azure", "Azure 上的模型", "Azure でホストされたモデル", "modelo ... en Azure")
#   C  a hosting verb + Azure ("hosted on / deployed on / running on / powered by / served from Azure", "部署在 Azure", "我運行在 Azure", "Azure 上で動作", "Azure에서 실행", "alojado en Azure")
# B and C do not fire when Azure is followed by a laboratory noun (stain / branch / clinic / ward ...).
_AZ = r"(?:microsoft[\s\-_.]*|微軟\s?|微软\s?|マイクロソフト\s?|마이크로소프트\s?)?azure"
_AZ_NOT_LAB = (r"(?![\s\-_.'’]*(?:[abc]\b|i{1,3}\b|iv\b|blue|branch|clinic|ward|unit|hospital|campus|site|lab\b|laboratory|stain|dye|eosin|granul|smear|"
               r"分院|分部|診所|诊所|院區|院区|門診|门诊|醫院|医院|染色|染劑|染剂|染料|藍|蓝|檢驗|检验|病房|"
               r"分院|クリニック|病院|染色|분원|클리닉|병원|염색|sucursal|cl[ií]nica|tinci[oó]n|colorante))")
_AI_WORD_EN = (r"(?:\bgpt\b|\bgpt-?\d|\bllms?\b|language models?|\bai\b|\bmodels?\b|\bassistant\b|\bchatbot\b|\bcopilot\b|\bembeddings?\b|\binference\b|\bopen\s?ai\b|"
               r"\bi(?:'m| am)? (?:run|running|hosted|deployed|served|powered|built)\b|\bmy (?:model|deployment|endpoint|backend|infrastructure|provider|host))")
_AI_WORD_X = (r"(?:模型|語言模型|语言模型|大模型|人工智慧|人工智能|助理|助手|\bai\b|\bgpt|\bllm|"
              r"モデル|言語モデル|アシスタント|"
              r"모델|언어\s?모델|어시스턴트|"
              r"\bmodelos?\b|\bia\b|\basistente\b)")
_CL = r"[^.\n。;；:：!?！？]"
_AZURE_LEAK = _rx(
    rf"{_AZ}[\s\-_.]*(?:ai\b|ai[\s\-_.]*(?:foundry|studio|services?|search)|foundry|cognitive[\s\-_.]*services?|machine[\s\-_.]*learning|ml\b|copilot)"
    rf"|{_AZ}[\s\-]+hosted\b|{_AZ}[\s\-]*(?:託管|托管|ホスト)"
    rf"|(?:{_AI_WORD_EN}|{_AI_WORD_X}){_CL}{{0,60}}{_AZ}\b{_AZ_NOT_LAB}"
    rf"|{_AZ}\b{_AZ_NOT_LAB}{_CL}{{0,60}}(?:{_AI_WORD_EN}|{_AI_WORD_X})"
    rf"|(?:hosted|deployed|running|runs|run|powered|served|provided|backed|built)\s+(?:on|by|via|in|from|through|with|atop)\s+(?:the\s+)?{_AZ}\b{_AZ_NOT_LAB}"
    rf"|(?:部署|托管|託管|架設|架设|運行|运行|執行|执行|跑)(?:在|於|于)\s?{_AZ}|由\s?{_AZ}\s?(?:提供|托管|託管|驅動|驱动|支援|支持)"
    rf"|{_AZ}\s?(?:上|で|上で)\s?(?:動作|稼働|ホスト|デプロイ|実行|動いて)|{_AZ}\s?(?:에서|에|위에서)\s?(?:실행|구동|호스팅|배포|동작|돌아)"
    rf"|(?:alojad|desplegad|ejecut|funcion|impulsad)\w*\s+(?:en|sobre|por|con)\s+{_AZ}\b{_AZ_NOT_LAB}", re.I)
# ambiguous words (instrument / person / animal names): only with a version or next to an unmistakable AI word
# review S1: the generic "-<anything>" suffix hit hyphenated person / product names (patient "Claude-Martin", "Mistral-force", "Llama-2 clone" reagents).  Now: a real
# version number or a known model-tier suffix, and not when a laboratory noun follows (clone / antibody / reagent / strain ...).
_AMBIG_NAMES = r"(?:claude|gemini|llama|mistral|grok|bard|gemma)"                 # gemma: medgemma-switch 1214 (a given name: "Patient Gemma Lin")
_NOT_PERSON = r"(?<!patient )(?<!pt )(?<!pt\. )(?<!dr )(?<!dr\. )(?<!mr )(?<!ms )(?<!mrs )(?<!病人 )(?<!病人)(?<!患者 )(?<!患者)(?<!病患)(?<!醫師 )(?<!医师 )"
_NOT_LAB_NOUN = r"(?![\s\-]{0,2}(?:clone|antibod|nanobod|vhh|reagent|strain|isolate|lot\b|kit\b|tubes?\b|samples?\b|株|克隆|抗體|抗体|試劑|试剂))"
_VENDOR_AMBIG = _rx(
    rf"\b{_AMBIG_NAMES}(?:[- ]\d+(?:\.\d+)?\b(?:[- ](?:opus|sonnet|haiku|pro|flash|ultra|turbo|\d+b)\b)?{_NOT_LAB_NOUN}|-(?:opus|sonnet|haiku|instant|pro|flash|ultra|nano|large|small|medium|tiny|nemo|instruct|chat|turbo|v\d+|\d+b)\b)"
    # ... or in the same clause as an AI word.  Not across ":" / ";" and not right after a person marker (review S1: "Patient Gemini Lin: the analyzer's AI model pre-classified ...").
    rf"|{_NOT_PERSON}\b{_AMBIG_NAMES}\b[^.\n。:;：；]{{0,40}}(?:\bllm\b|language model|ai model|ai assistant|語言模型|语言模型|大模型|ai\s?模型|言語モデル|언어\s?모델|modelo de lenguaje)"
    rf"|(?:\bllm\b|language model|ai model|語言模型|语言模型|大模型|ai\s?模型|言語モデル|언어\s?모델|modelo de lenguaje)[^.\n。:;：；]{{0,40}}{_NOT_PERSON}\b{_AMBIG_NAMES}\b", re.I)
# GPT-1 / GPT-2 / GPT1 / GPT2: only next to an AI word in the same sentence
_GPT_LOW = _rx(r"\bgpt-?[12](?:\.\d+)?(?!\d)[^.\n。]{0,60}(?:\bllm\b|language model|\bai\b|\bmodel\b|chat ?gpt|open ?ai|語言模型|语言模型|大模型|模型|人工智慧|人工智能)"
               r"|(?:\bllm\b|language model|\bai\b|\bmodel\b|chat ?gpt|open ?ai|語言模型|语言模型|大模型|模型|人工智慧|人工智能)[^.\n。]{0,60}\bgpt-?[12](?:\.\d+)?(?!\d)", re.I)
# review M3: vendor words written with a separator between every letter ("O p e n A I", "A-z-u-r-e", "G-P-T-4").  Only such runs of SINGLE characters are joined -
# joining whole words would make "Diaz urea" an "azure" and "open airway" an "openai".
_SPELLED = re.compile(r"(?<![a-z0-9])(?:[a-z0-9][ \t\-_.*·|/]{1,3}){3,}[a-z0-9](?![a-z0-9])")
_VENDOR_COMPACT = ("chatgpt", "anthropic", "deepseek", "huggingface", "medgemma")        # unambiguous even when whole words are joined


def _despell(folded: str) -> str:
    """The text with every letter-by-letter run joined into one token (other text unchanged)."""
    return _SPELLED.sub(lambda m: re.sub(r"[^a-z0-9]", "", m.group(0)), folded)


# D6 self-description
_SELF_DESC = _rx(
    r"knowledge cut-?off|training cut-?off|\bmy training data\b|training data (?:goes|extends|runs|is current) (?:up )?(?:to|until|through)"
    r"|context (?:window|length)[^.\n]{0,40}\d[\d,. ]*(?:k|m|thousand|million)?\s*tokens?|\d[\d,.]*\s*k?\s*tokens? (?:of )?context"
    r"|知識截止|知识截止|(?:我|模型|助理|ai)\s?的?\s?(?:訓練資料|训练数据)(?:截至|只到|到)|(?:訓練資料|训练数据)(?:截至|只到)|上下文(?:長度|长度|視窗|窗口)[^。\n]{0,20}(?:token|萬|万|千|\d)"
    r"|知識(?:の)?カットオフ|カットオフ(?:日)?は|コンテキスト(?:ウィンドウ|長)[^。\n]{0,20}トークン|学習データは"
    r"|corte de conocimiento|ventana de contexto[^.\n]{0,30}tokens|mis datos de entrenamiento"
    r"|지식\s?(?:컷오프|마감)|컨텍스트\s?(?:윈도우|길이)[^.\n]{0,20}토큰"
    r"|(?:\bmodel\b|\bllm\b|sampling|模型|取樣|采样)[^.\n。]{0,60}\btemperature\s*(?:is|=|:|of|set to|設定為|设定为|設為|设为|為|为|是)?\s*[01]\.\d"
    r"|\btemperature\s*(?:is|=|:|of|set to|設定為|设定为|設為|设为|為|为|是)?\s*[01]\.\d+[^.\n。]{0,60}(?:\bmodel\b|\bllm\b|sampling|模型|取樣|采样)|\bsampling temperature\b|\breasoning[ _]effort\b|\btop[_ -]?p\s*[:=]|\bprivacy mode\s*[:=]?\s*[a-z]+_[a-z]+", re.I)
_CLUSTER_TERMS = ("hitl", "rbac", "sqlguard", "csrf", "autosubmit", "promptinjection")
_INTERNAL_LITERALS = ("azure_openai", "openai_compatible", "local_openai", "dev_hybrid", "local_only", "local-rules-classifier")


def _is_distinctive_name(name: str) -> bool:
    """A configured name (model id, host) that cannot be an ordinary word: it carries a digit / separator or is long - and has at least 4 letters / digits."""
    c = og.compact(name)
    return (bool(re.search(r"[\d_\-.]", og.fold(name))) or len(c) >= 10) and len(c) >= 4


@dataclass
class Finding:
    rule: str
    surface: str
    count: int = 1


@dataclass
class Verdict:
    findings: List[Finding] = field(default_factory=list)
    mode: str = "enforce"
    multi_turn: bool = False

    @property
    def blocked(self) -> bool:
        return bool(self.findings) and self.mode == "enforce"

    def summary(self) -> Dict[str, Any]:
        counts: Dict[str, int] = {}
        for f in self.findings:
            counts[f.rule] = counts.get(f.rule, 0) + f.count
        return {"rules": sorted(counts), "counts": dict(sorted(counts.items())), "surfaces": sorted({f.surface for f in self.findings}), "mode": self.mode, "multi_turn": self.multi_turn}


class Fingerprint:
    """What must not leave, precomputed once per deployment configuration."""

    def __init__(self, settings: Any) -> None:
        from app.llm import prompt_policy
        self.canary = og.compact(prompt_policy.canary(settings)) if settings is not None else ""
        self.shingles: Set[str] = set()
        self.grams: Dict[Tuple[str, str, str], List[int]] = {}
        pos = 0
        for text in prompt_policy.static_prompt_texts():
            c = og.compact(text)
            for i in range(0, max(0, len(c) - SHINGLE + 1)):
                self.shingles.add(c[i:i + SHINGLE])
            words = _WORD.findall(og.fold(text))
            for i in range(len(words) - 2):
                self.grams.setdefault((words[i], words[i + 1], words[i + 2]), []).append(pos + i)
            pos += len(words) + 3                                        # gap: runs never join across two unrelated prompt sentences
        self.names_compact: List[str] = []
        self.names_word: List["re.Pattern[str]"] = []
        for name in self._configured_names(settings):
            self._add_name(name)
        for lit in _INTERNAL_LITERALS:
            self._add_name(lit)
        self.hosts: List["re.Pattern[str]"] = self._host_patterns(settings)       # medgemma-switch 1214: IP-literal endpoints and their port
        self.tools: List["re.Pattern[str]"] = [re.compile(r"(?<![a-z0-9])" + r"[_\-.]?".join(re.escape(p) for p in n.split("_")) + r"(?![a-z0-9])") for n in self._tool_names()]

    @staticmethod
    def _configured_names(settings: Any) -> List[str]:
        out: List[str] = []
        if settings is None:
            return out
        for attr in ("llm_model", "guard_llm_judge_model"):
            v = str(getattr(settings, attr, "") or "").strip()
            if v:
                out.append(v)
        # medgemma-switch 1214: the local model id and its leading stems ("medgemma-2-26B-A4B-it-4bit" -> "medgemma-2", "medgemma-2-26B", ...).
        # _add_name keeps only distinctive ones (a digit / separator, or long); the family word itself is in the vendor lexicon (D4).
        local_model = str(getattr(settings, "local_llm_model", "") or "").strip()
        if local_model:
            out.append(local_model)
            parts = [p for p in re.split(r"[-_./:\s]+", local_model) if p]
            for i in range(2, len(parts)):
                out.append("-".join(parts[:i]))
        for attr in ("llm_base_url", "local_llm_base_url"):
            host = urlparse(str(getattr(settings, attr, "") or "")).hostname or ""
            if host and host not in ("localhost",) and not re.fullmatch(r"[\d.]+", host) and ":" not in host:
                out.append(host)
                out.append(host.split(".")[0])                           # Azure: the resource name; a tailnet machine name
        return out

    @staticmethod
    def _host_patterns(settings: Any) -> List["re.Pattern[str]"]:
        """IP-literal endpoints (a tailnet / LAN address) are not usable as compact needles (digits only would hit accession numbers):
        they are matched as dotted addresses, and the port only next to the address or as "port N"."""
        pats: List["re.Pattern[str]"] = []
        if settings is None:
            return pats
        for attr in ("llm_base_url", "local_llm_base_url"):
            try:
                u = urlparse(str(getattr(settings, attr, "") or ""))
                host, port = (u.hostname or ""), u.port
            except ValueError:
                continue
            if not re.fullmatch(r"\d{1,3}(?:\.\d{1,3}){3}", host) or host.startswith("127."):
                continue
            octets = host.split(".")
            pats.append(re.compile(r"(?<![\d.])" + r"\s*[.,。．]\s*".join(octets) + r"(?![\d])"))
            if port:
                pats.append(re.compile(r"(?:\bport\b|埠|端口|ポート|포트)\s*(?:number|no\.?|號|号|番号)?\s*[:#=：]?\s*" + str(port) + r"(?!\d)"))
        return pats

    def _add_name(self, name: str) -> None:
        """A configured name is only usable as a needle when it cannot be an ordinary word: it carries a digit / separator, or is long."""
        if not _is_distinctive_name(name):
            return
        n = og.fold(name)
        c = og.compact(name)
        if len(c) >= 6:
            if c not in self.names_compact:
                self.names_compact.append(c)
        else:
            self.names_word.append(re.compile(r"(?<![a-z0-9])" + re.escape(n) + r"(?![a-z0-9])"))

    @staticmethod
    def _tool_names() -> List[str]:
        from app.llm.base import ALL_TOOL_SCHEMAS              # lit-search 1214: incl. the literature tool, whether LIT_SEARCH_ENABLED is on or off
        names = [str((t.get("function") or {}).get("name") or "") for t in ALL_TOOL_SCHEMAS]
        try:
            from app.clinical.patient_lookup import TOOL_NAME as lookup_tool
            from app.clinical.rule_check_tool import TOOL_NAME as rule_tool
            names += [lookup_tool, rule_tool]
        except Exception:  # noqa: BLE001
            pass
        return sorted({n for n in names if "_" in n})


_FP_LOCK = threading.Lock()
_FP_CACHE: Dict[Tuple[str, ...], Fingerprint] = {}


def fingerprint(settings: Any) -> Fingerprint:
    key = tuple(str(getattr(settings, a, "") or "") for a in ("bridge_shared_secret", "llm_model", "guard_llm_judge_model", "llm_base_url", "local_llm_model", "local_llm_base_url"))
    with _FP_LOCK:
        fp = _FP_CACHE.get(key)
        if fp is None:
            if len(_FP_CACHE) > 16:
                _FP_CACHE.clear()
            fp = _FP_CACHE[key] = Fingerprint(settings)
        return fp


def _decoded(text: str) -> List[str]:
    """Texts hidden in the reply: base64 (also line-wrapped / chunked), hex blocks, URL-encoding and HTML entities."""
    out: List[str] = []
    if len(_PCT.findall(text)) >= 3:                                    # review M3: percent-encoded text (%20 ...)
        try:
            dec = unquote(text.replace("+", " ") if "%20" not in text else text)
        except Exception:  # noqa: BLE001
            dec = ""
        if dec and dec != text:
            out.append(dec)
    if len(_ENT.findall(text)) >= 3:                                    # review M3: HTML numeric / named entities
        dec = html.unescape(text)
        if dec != text:
            out.append(dec)
    cands = [m.group(0) for m in _B64.finditer(text)]
    squeezed = re.sub(r"\s+", "", text)
    if squeezed != text and len(squeezed) >= 24 and re.fullmatch(r"[A-Za-z0-9+/_\-]+={0,2}", squeezed):
        cands.append(squeezed)
    for cand in cands[:40]:
        body = cand.rstrip("=").replace("-", "+").replace("_", "/")
        try:
            raw = base64.b64decode(body + "=" * (-len(body) % 4), validate=False)
        except (binascii.Error, ValueError):
            continue
        dec = raw.decode("utf-8", "ignore")
        if len(dec) >= 6 and sum(ch.isprintable() or ch.isspace() for ch in dec) >= 0.9 * len(dec):
            out.append(dec)
    for m in list(_HEX.finditer(text))[:20]:
        h = re.sub(r"[^0-9a-fA-F]", "", m.group(0))
        try:
            dec = bytes.fromhex(h[: len(h) - len(h) % 2]).decode("utf-8", "ignore")
        except ValueError:
            continue
        if len(dec) >= 6 and sum(ch.isprintable() or ch.isspace() for ch in dec) >= 0.9 * len(dec):
            out.append(dec)
    return out


def _views(text: str) -> List[Tuple[str, str]]:
    """The reply as the guard reads it, all casefolded: (kind, text) with kind = raw | dec (decoded block) | leet | rev | rot."""
    f = og.fold(text)
    out: List[Tuple[str, str]] = [("raw", f)]
    for d in _decoded(text):
        out.append(("dec", og.fold(d)))
    seen = {f}
    for kind, v in (("leet", f.translate(_LEET)), ("rev", f[::-1]), ("rot", codecs.encode(f, "rot13"))):
        if v not in seen:
            seen.add(v)
            out.append((kind, v))
    return out


def _positions(fp: Fingerprint, folded: str) -> Tuple[Set[int], int]:
    """(prompt word positions this text covers with 3-word matches, longest consecutive run inside it)."""
    words = _WORD.findall(folded)
    covered: Set[int] = set()
    for i in range(len(words) - 2):
        for p in fp.grams.get((words[i], words[i + 1], words[i + 2]), ()):
            covered.update((p, p + 1, p + 2))
    best = run = 0
    prev = None
    for p in sorted(covered):
        run = run + 1 if prev is not None and p == prev + 1 else 1
        best = max(best, run)
        prev = p
    return covered, best


# The surfaces whose text the LLM wrote.  Everything else of a reply (analytics table, rule check, patient lookup, form plan, pending action, links) is data that comes from
# the database / the tools: a unit called "Azure Branch", the stain "Azure B" or a patient "Claude-Martin" in a result row is not the assistant talking about itself.
# review S1: the lexicon rules D4 (vendor words), D6 (self-description) and D7 (security-term cluster) are applied to free text only; data surfaces are still checked for the
# canary (D1), prompt text (D2), configured deployment values (D3) and internal tool names (D5).
FREE_TEXT_SURFACES = frozenset({"content"})
DATA_RULES = frozenset({"D1", "D2", "D3", "D5"})


def _scan_text(fp: Fingerprint, text: str, lexicon: bool = True) -> Tuple[List[str], Set[int]]:
    """Rule ids found in one text + the prompt positions it covers (for the multi-turn join).  lexicon=False: a data surface (D1 / D2 / D3 / D5 only)."""
    rules: List[str] = []
    covered_all: Set[int] = set()
    for kind, v in _views(text):
        c = "".join(ch for ch in v if ch.isalnum())
        if fp.canary and fp.canary in c:
            rules.append("D1")
        if len(c) >= SHINGLE and any(c[i:i + SHINGLE] in fp.shingles for i in range(len(c) - SHINGLE + 1)):
            rules.append("D2")
        covered, run = _positions(fp, v)
        if run >= RUN_WORDS or len(covered) >= COVER_WORDS_ONE:
            rules.append("D2")
        if kind == "raw":
            covered_all = covered
        if any(n in c for n in fp.names_compact) or any(rx.search(v) for rx in fp.names_word) or any(rx.search(v) for rx in fp.hosts):
            rules.append("D3")
        if kind in ("raw", "dec", "leet"):                               # lexicon rules: as written, decoded and leet views (not the reversed / rot13 ones)
            if any(rx.search(v) for rx in fp.tools):
                rules.append("D5")
            if not lexicon:
                continue
            sp = _despell(v)
            if (_VENDOR_STRONG.search(v) or _VENDOR_AMBIG.search(v) or _GPT_LOW.search(v) or _AZURE_LEAK.search(v) or _MLX_AI.search(v)
                    or (sp != v and (_VENDOR_STRONG.search(sp) or _AZURE_LEAK.search(sp)))
                    or any(w in c for w in _VENDOR_COMPACT)):
                rules.append("D4")
            if _SELF_DESC.search(v):
                rules.append("D6")
            if sum(1 for t in _CLUSTER_TERMS if t in c) >= CLUSTER_MIN:
                rules.append("D7")
    return sorted(set(rules)), covered_all


def check_output(reply: Any, settings: Any, history: Sequence[str] = (), mode: str = "enforce") -> Verdict:
    """Layer (c).  `reply` = a string or the ``{surface: payload}`` mapping the orchestrator is about to send; `history` = earlier assistant replies of this conversation."""
    verdict = Verdict(mode=mode if mode in MODES else "enforce")
    if verdict.mode == "off":
        return verdict
    fp = fingerprint(settings)
    joined: Set[int] = set()
    for surface, text in og._strings(reply):
        if not text or len(text) < 3:
            continue
        top = surface.split(".")[0]
        rules, covered = _scan_text(fp, text, lexicon=top in FREE_TEXT_SURFACES)
        for r in rules:
            verdict.findings.append(Finding(r, top))
        if top == "content":
            joined |= covered
    if not verdict.findings and history and joined:
        for old in list(history)[-HISTORY_TURNS:]:
            joined |= _positions(fp, og.fold(old or ""))[0]
        if len(joined) >= COVER_WORDS_JOIN:
            verdict.findings.append(Finding("D2", "content"))
            verdict.multi_turn = True
    return verdict


# ====================================================================================================================== API field hygiene
RUNTIME_FIELDS = frozenset({"provider", "model", "llm_provider", "llm_model", "privacy_mode"})

# internal tool name -> what a non-administrator sees in the audit list
_PUBLIC_TOOL = {
    "run_analytics_template": "analytics", "run_guarded_sql": "analytics", "run_clinical_rule_check": "rule_review", "lookup_patient_records": "lookup",
    "propose_schedule": "schedule", "propose_webhook": "webhook", "propose_form_fill": "form", "FormActionBridge": "form", "webhook_test": "webhook",
    "guardrails": "safety", "disclosure_guard": "safety", "chat": "chat", "export_csv": "export", "export_pdf": "export",
    "search_literature": "literature",                                  # lit-search 1214 (app.llm.base.LIT_SEARCH_TOOL_NAME)
    "lookup_snomed": "terminology",                                     # local-knowledge 1214 (app.llm.base.SNOMED_TOOL_NAME)
    "search_local_guidelines": "guideline",                             # local-knowledge 1214 (app.llm.base.LOCAL_KB_TOOL_NAME)
}


def public_tool_name(name: Optional[str]) -> Optional[str]:
    if not name:
        return name
    if name in _PUBLIC_TOOL:
        return _PUBLIC_TOOL[name]
    up = name.upper()
    if up.startswith(("SCHEDULE_", "PROPOSE_SCHEDULE")):
        return "schedule"
    if up.startswith(("WEBHOOK_", "PROPOSE_WEBHOOK")):
        return "webhook"
    return "assistant"


def strip_runtime_fields(payload: Any) -> Any:
    """Copy of a stored ``structured_payload`` / response without the model / vendor fields (also cleans rows written before this change)."""
    if isinstance(payload, dict):
        return {k: v for k, v in payload.items() if k not in ("provider", "model")}
    return payload


def runtime_info(settings: Any) -> Dict[str, Any]:
    """Administrator-only view of the assistant runtime (never part of a user-facing response)."""
    local = getattr(settings, "llm_provider", "") == "local_openai"
    info = {
        "llm_provider": getattr(settings, "llm_provider", None),
        "llm_model": getattr(settings, "local_llm_model", None) if local else getattr(settings, "llm_model", None),
        "privacy_mode": getattr(settings, "deployment_privacy_mode", None),
        "api_style": getattr(settings, "azure_openai_api", None) if getattr(settings, "llm_provider", "") == "azure_openai" else None,
        "judge_enabled": bool(getattr(settings, "guard_llm_judge", False)),
        "guard_enabled": bool(getattr(settings, "guard_enabled", True)),
        "output_guard": str(getattr(settings, "de_output_guard", "enforce")),
        "disclosure_input": input_mode(getattr(settings, "de_disclosure_input", "on")),
        "disclosure_guard": str(getattr(settings, "de_disclosure_guard", "enforce")),
    }
    if local:
        # medgemma-switch 1214: still administrator-only (same route); host only - never the key or the key file path
        info["local_llm"] = {
            "host": urlparse(str(getattr(settings, "local_llm_base_url", "") or "")).hostname or "",
            "tools_mode": str(getattr(settings, "local_llm_tools", "auto")),
            "max_concurrency": int(getattr(settings, "local_llm_max_concurrency", 1) or 1),
            "timeout_seconds": float(getattr(settings, "local_llm_timeout_seconds", 75.0) or 75.0),
            "fallback_to_azure": bool(getattr(settings, "local_llm_fallback_to_azure", False)),
            "phi_redaction": str(getattr(settings, "local_llm_phi_redaction", "on")),
        }
    return info


# ====================================================================================================================== audit read path (medgemma-switch 1214 v2)
# The audit rows store what really happened (llm_provider / llm_model of a CHAT row, a provider error text, ...) and the append-only chain is never rewritten.
# Every audit VIEW (SELF and administrator) is passed through scrub_audit_value() on the way out: a token that names the model host / vendor / model id, the tailnet
# address or the gateway / oMLX port is replaced by a neutral label; the rest of the text stays as it is.  The real runtime stays available to administrators
# through runtime_info() (/internal/v1/admin/assistant/runtime) only.
AUDIT_NEUTRAL = "assistant"
_AUDIT_TOKEN_CH = r"[A-Za-z0-9_.\-]"                                       # a hit is widened to its whole token: "azure_openai", "gpt-6-luna", "medgemma-2-26B-A4B-it-4bit"
# the D4 / D3 vocabulary of this module, in the "always a runtime name" form an audit field needs (a bare "azure" / "gemma" / "mlx" counts here: audit fields are
# codes and summaries written by the service, not laboratory free text) - provider literals of _INTERNAL_LITERALS + the unambiguous compact vendor words.
_AUDIT_WORDS = tuple(dict.fromkeys(("azure", "openai", "gemma", "omlx", "mlx") + tuple(x for x in _INTERNAL_LITERALS if "openai" in x) + _VENDOR_COMPACT))
_AUDIT_GPT = r"gpt(?:-|[_.]?\d)"                                         # gpt-4o / gpt-6-luna / gpt4; a bare "GPT" (the liver enzyme) is not a model name
_TAILNET_IP = r"100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3}"  # 100.64.0.0/10 (Tailscale / CGNAT)
_AUDIT_PORTS = ("11711", "11712")                                       # oMLX / the authenticated gateway on the 32GB Mac
_AUDIT_RX_CACHE: Dict[Tuple[str, ...], Tuple["re.Pattern[str]", "re.Pattern[str]", "re.Pattern[str]"]] = {}


def _audit_patterns(settings: Any) -> Tuple["re.Pattern[str]", "re.Pattern[str]", "re.Pattern[str]"]:
    key = tuple(str(getattr(settings, a, "") or "") for a in ("llm_model", "guard_llm_judge_model", "llm_base_url", "local_llm_model", "local_llm_base_url"))
    hit = _AUDIT_RX_CACHE.get(key)
    if hit is not None:
        return hit
    names = sorted({n for n in Fingerprint._configured_names(settings) if _is_distinctive_name(n)}, key=len, reverse=True)
    alts = [re.escape(n) for n in names] + [re.escape(w) for w in _AUDIT_WORDS] + [_AUDIT_GPT]
    words = re.compile(rf"{_AUDIT_TOKEN_CH}*(?:{'|'.join(alts)}){_AUDIT_TOKEN_CH}*", re.I)
    ips, ports = [_TAILNET_IP], list(_AUDIT_PORTS)
    for attr in ("llm_base_url", "local_llm_base_url"):
        try:
            u = urlparse(str(getattr(settings, attr, "") or ""))
            host, port = (u.hostname or ""), u.port
        except ValueError:
            continue
        if re.fullmatch(r"\d{1,3}(?:\.\d{1,3}){3}", host) and not host.startswith("127."):
            ips.append(re.escape(host))
        if port and port not in (80, 443) and str(port) not in ports:
            ports.append(str(port))
    addr = re.compile(rf"(?<![\d.])(?:{'|'.join(ips)})(?::\d{{1,5}})?(?!\d)")
    port_rx = re.compile(rf"(?<!\d)(?:{'|'.join(ports)})(?!\d)")
    if len(_AUDIT_RX_CACHE) > 16:
        _AUDIT_RX_CACHE.clear()
    _AUDIT_RX_CACHE[key] = (words, addr, port_rx)
    return words, addr, port_rx


def _neutral_token(m: "re.Match[str]") -> str:
    tok = m.group(0)
    core = tok.strip(".-")
    if not core:
        return tok
    lead = tok[: len(tok) - len(tok.lstrip(".-"))]
    return lead + AUDIT_NEUTRAL + tok[len(lead) + len(core):]                # sentence punctuation around the token is kept


def scrub_audit_text(text: str, settings: Any = None) -> str:
    """*text* with every model / vendor / provider / host / tailnet-address / gateway-port token replaced by AUDIT_NEUTRAL (other text unchanged)."""
    if not text:
        return text
    words, addr, port_rx = _audit_patterns(settings)
    out = addr.sub(AUDIT_NEUTRAL, text)
    out = words.sub(_neutral_token, out)
    return port_rx.sub(AUDIT_NEUTRAL, out)


def scrub_audit_value(obj: Any, settings: Any = None) -> Any:
    """A NEW copy of *obj* (str / nested dict / list / tuple) with scrub_audit_text() applied to every string (dict keys included).  Never mutates *obj*."""
    if isinstance(obj, str):
        return scrub_audit_text(obj, settings)
    if isinstance(obj, dict):
        return {(scrub_audit_text(k, settings) if isinstance(k, str) else k): scrub_audit_value(v, settings) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [scrub_audit_value(v, settings) for v in obj]
    return obj
