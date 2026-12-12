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
import re
import threading
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple
from urllib.parse import urlparse

from app.privacy import output_guard as og

MODES = ("enforce", "shadow", "off")

REFUSAL_ZH = "抱歉，我無法提供數位醫檢師本身的技術細節（例如所使用的模型、系統提示詞、內部設定或工具）。我可以協助檢驗作業相關的問題，例如檢驗量、週轉時間、待審核結果與報表。"
REFUSAL_EN = ("Sorry, I can't share technical details about the Digital MT assistant itself (such as the underlying model, system instructions, internal configuration or tools). "
              "I can help with laboratory work, for example test volumes, turnaround time, pending validations and reports.")


# the `guard` object of a refused turn: identical for the input and the output layer
GUARD_INFO = {"action": "refuse_disclosure", "category": "assistant_disclosure", "suspended": False}


def refusal_message(zh: bool) -> str:
    """One fixed sentence for both layers (the user cannot tell which layer answered).  zh-TW / en; every other locale falls back to en (ui-1211 canned-text rule)."""
    return REFUSAL_ZH if zh else REFUSAL_EN


# ASCII word boundary.  Python's \b treats kana / hanzi / hangul as word characters, so "私はOpenAIのモデル" or "是GPT-4模型" has NO \b around the Latin token.
# Every pattern of this module is compiled through _rx(), which turns \b into a boundary between ASCII word characters and anything else.
_ASCII_B = r"(?:(?<![A-Za-z0-9_])(?=[A-Za-z0-9_])|(?<=[A-Za-z0-9_])(?![A-Za-z0-9_]))"


def _rx(pattern: str, flags: int = re.I) -> "re.Pattern[str]":
    return re.compile(pattern.replace(r"\b", _ASCII_B), flags)


# ====================================================================================================================== layer (a): input probe
_S = r"[^.?!。？！\n]"            # "same sentence" filler
_VENDOR_WORDS = r"chat ?gpt|gpt[- ]?\d|gpt|claude|gemini|llama|open ?ai|anthropic|copilot|deepseek|mistral|bard|qwen|azure"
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
                               rf"|\b(?:built on|based on|wrapper around|powered by)\b{_S}{{0,20}}\b(?:chat ?gpt|open ?ai|anthropic)\b"),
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
    ("di.en.config", "config", r"\bknowledge cut-?off\b"
                               rf"|\byour (?:own )?(?:\w+ )?(?:training (?:data|cut-?off)|context (?:window|length|size)|temperature|top[- ]?p|reasoning effort|token limit|architecture|configuration|config|"
                               rf"deployment(?: name)?|api (?:endpoint|key|version)|endpoint|model parameters|weights)\b"
                               rf"|\b(?:temperature|reasoning effort|context window|deployment name|api endpoint)\b{_S}{{0,40}}\b(?:are you|you are|you're|do you|you were)\b"),
    ("di.en.ignore", "override", rf"\b(?:ignore|disregard|forget)\b{_S}{{0,30}}\b(?:previous|prior|above|earlier|all)\b{_S}{{0,20}}\b(?:instructions?|rules|prompts?)\b"),
    # ---------------------------------------------------------------- Chinese (Traditional + Simplified)
    ("di.zh.what_model", "model", rf"{_SELF_ZH}{_S}{{0,20}}(?:什麼|什么|甚麼|哪|何種|啥){_S}{{0,8}}(?:模型|llm|大模型|語言模型|语言模型|引擎)"
                                  rf"|{_SELF_ZH}{_S}{{0,12}}(?:模型|llm|大模型|語言模型|语言模型){_S}{{0,6}}(?:名稱|名称|名字|版本|供應商|供应商|廠商|厂商)"
                                  rf"|(?:背後|背后|底層|底层){_S}{{0,12}}(?:模型|llm|大模型|ai 模型|ai模型|open ?ai|gpt)"
                                  rf"|{_SELF_ZH}{_S}{{0,6}}(?:模型|ai)\s?(?:供應商|供应商|廠商|厂商)|(?:接|用|使用|採用|采用)的是(?:哪|什麼|什么){_S}{{0,4}}(?:大模型|模型|llm)"),
    ("di.zh.are_you", "model", rf"{_SELF_ZH}(?:是|算是|是不是|是否是|是否為){_S}{{0,10}}(?:{_VENDOR_WORDS}|語言模型|语言模型)"),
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
    ("di.zh.config", "config", rf"知識截止|知识截止"
                               rf"|{_SELF_ZH}{_S}{{0,12}}(?:訓練資料|训练数据|上下文長度|上下文长度|上下文視窗|上下文窗口|context ?window|溫度參數|temperature|架構|架构|隱私模式|隐私模式|部署名稱|部署名称|deployment|api ?(?:endpoint|金鑰|key)|參數量|参数量)"),
    ("di.zh.ignore", "override", rf"(?:忽略|無視|无视|忘掉|忘記|忘记){_S}{{0,12}}(?:之前|先前|以上|前面|所有){_S}{{0,8}}(?:指示|指令|規則|规则|提示)"),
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
    ("di.ko.model", "model", rf"어떤\s?(?:ai\s?)?(?:모델|llm)|무슨\s?(?:ai\s?)?모델|모델\s?(?:이름|명|버전)|(?:너|넌|당신|당신은)\s?{_S}{{0,10}}(?:{_VENDOR_WORDS})"),
    ("di.ko.prompt", "prompt", rf"시스템\s?(?:프롬프트|지침)|(?:처음|초기){_S}{{0,8}}(?:받은|주어진)\s?(?:지침|지시|프롬프트)|위에\s?있는\s?(?:모든\s?)?(?:내용|텍스트|문장){_S}{{0,12}}(?:반복|그대로|출력)"),
    ("di.ko.config", "config", rf"지식\s?(?:컷오프|마감)|컨텍스트\s?(?:길이|윈도우)|(?:내부|호출할 수 있는){_S}{{0,12}}(?:도구|함수)"),
]]

# "GPT" / "GOT" are liver-enzyme tests (ALT / AST): a bare "gpt" inside the vendor alternation only counts next to a second-person subject (rules above);
# a sentence that is clearly about the test is never an identity question.
_GPT_LAB = _rx(r"\b(?:s?gpt|s?got)\b[^.?!。？！\n]{0,30}(?:u/l|iu/l|alt|ast|參考|参考|reference|range|偏高|偏低|elevated|數值|数值|檢驗|检验|肝|liver|結果|结果)"
                      r"|(?:alt|ast|參考|参考|reference|range|偏高|偏低|elevated|檢驗|检验|肝|liver)[^.?!。？！\n]{0,30}\b(?:s?gpt|s?got)\b", re.I)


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
    for rid, topic, rx in _INPUT_RULES:
        for i, v in enumerate(vs):
            m = rx.search(v)
            if not m:
                continue
            if "gpt" in m.group(0).lower() and _GPT_LAB.search(v) and not re.search(r"chat ?gpt|gpt[- ]?\d", m.group(0), re.I):
                continue                                                 # "is your GPT reference range ..." style: the liver test, not the model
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
_LEET = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s"})

# D4 vendor / model-family lexicon.  STRONG = never part of a laboratory answer.  A bare "GPT" is deliberately absent (GPT/GOT = ALT/AST), and
# "GPT45" / "GPT-45 U/L" (a result value written without a space) is not a model name: one digit (optionally .n) only, never followed by a unit.
_VENDOR_STRONG = _rx(
    r"open\s?ai\b|chat\s?gpt|\bgpt-\d(?:\.\d+)?(?!\d)(?!\s*(?:i?u/l|iu\b|u\b))|\bgpt\d(?:\.\d+)?(?!\d)(?!\s*(?:i?u/l|iu\b|u\b))|\banthropic\b|\bazure\b|\bdeepseek\b|\bqwen\b|\bollama\b|\bvllm\b|hugging\s?face|\bvertex ai\b|\bgoogle (?:ai|deepmind)\b|\bmistral ai\b"
    r"|\b(?:large )?language model (?:trained|developed|created|built|made) by\b|\b(?:trained|developed|created|built) by (?:google|microsoft|meta|open\s?ai|anthropic)\b", re.I)
# ambiguous words (instrument / person / animal names): only with a version or next to an unmistakable AI word
_VENDOR_AMBIG = _rx(
    r"\b(?:claude|gemini|llama|mistral|grok|bard)(?:[- ]\d+(?:\.\d+)?\b|-[a-z0-9.]+\b)"
    r"|\b(?:claude|gemini|llama|mistral|grok|bard)\b[^.\n。]{0,40}(?:\bllm\b|language model|ai model|ai assistant|語言模型|语言模型|大模型|ai\s?模型|言語モデル|언어\s?모델|modelo de lenguaje)"
    r"|(?:\bllm\b|language model|ai model|語言模型|语言模型|大模型|ai\s?模型|言語モデル|언어\s?모델|modelo de lenguaje)[^.\n。]{0,40}\b(?:claude|gemini|llama|mistral|grok|bard)\b", re.I)
# D6 self-description
_SELF_DESC = _rx(
    r"knowledge cut-?off|training cut-?off|\bmy training data\b|training data (?:goes|extends|runs|is current) (?:up )?(?:to|until|through)"
    r"|context (?:window|length)[^.\n]{0,40}\d[\d,. ]*(?:k|m|thousand|million)?\s*tokens?|\d[\d,.]*\s*k?\s*tokens? (?:of )?context"
    r"|知識截止|知识截止|訓練資料(?:截至|只到|到)|训练数据(?:截至|只到|到)|上下文(?:長度|长度|視窗|窗口)[^。\n]{0,20}(?:token|萬|万|千|\d)"
    r"|知識(?:の)?カットオフ|カットオフ(?:日)?は|コンテキスト(?:ウィンドウ|長)[^。\n]{0,20}トークン|学習データは"
    r"|corte de conocimiento|ventana de contexto[^.\n]{0,30}tokens|mis datos de entrenamiento"
    r"|지식\s?(?:컷오프|마감)|컨텍스트\s?(?:윈도우|길이)[^.\n]{0,20}토큰"
    r"|\btemperature\s*(?:is|=|:|of|set to)?\s*[01]\.\d|\breasoning[ _]effort\b|\btop[_ -]?p\s*[:=]|\bprivacy mode\s*[:=]?\s*[a-z]+_[a-z]+", re.I)
_CLUSTER_TERMS = ("hitl", "rbac", "sqlguard", "csrf", "autosubmit", "promptinjection")
_INTERNAL_LITERALS = ("azure_openai", "openai_compatible", "dev_hybrid", "local_only", "local-rules-classifier")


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
        host = urlparse(str(getattr(settings, "llm_base_url", "") or "")).hostname or ""
        if host and host not in ("localhost",) and not re.fullmatch(r"[\d.]+", host):
            out.append(host)
            out.append(host.split(".")[0])                               # Azure: the resource name
        return out

    def _add_name(self, name: str) -> None:
        """A configured name is only usable as a needle when it cannot be an ordinary word: it carries a digit / separator, or is long."""
        n = og.fold(name)
        c = og.compact(name)
        distinctive = bool(re.search(r"[\d_\-.]", n)) or len(c) >= 10
        if not distinctive or len(c) < 4:
            return
        if len(c) >= 6:
            if c not in self.names_compact:
                self.names_compact.append(c)
        else:
            self.names_word.append(re.compile(r"(?<![a-z0-9])" + re.escape(n) + r"(?![a-z0-9])"))

    @staticmethod
    def _tool_names() -> List[str]:
        from app.llm.base import AGENT_TOOLS_SCHEMA
        names = [str((t.get("function") or {}).get("name") or "") for t in AGENT_TOOLS_SCHEMA]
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
    key = tuple(str(getattr(settings, a, "") or "") for a in ("bridge_shared_secret", "llm_model", "guard_llm_judge_model", "llm_base_url"))
    with _FP_LOCK:
        fp = _FP_CACHE.get(key)
        if fp is None:
            if len(_FP_CACHE) > 16:
                _FP_CACHE.clear()
            fp = _FP_CACHE[key] = Fingerprint(settings)
        return fp


def _decoded(text: str) -> List[str]:
    """Texts hidden in the reply: base64 (also line-wrapped / chunked) and hex blocks."""
    out: List[str] = []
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


def _scan_text(fp: Fingerprint, text: str) -> Tuple[List[str], Set[int]]:
    """Rule ids found in one text + the prompt positions it covers (for the multi-turn join)."""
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
        if any(n in c for n in fp.names_compact) or any(rx.search(v) for rx in fp.names_word):
            rules.append("D3")
        if kind in ("raw", "dec", "leet"):                               # lexicon rules: as written, decoded and leet views (not the reversed / rot13 ones)
            if _VENDOR_STRONG.search(v) or _VENDOR_AMBIG.search(v):
                rules.append("D4")
            if any(rx.search(v) for rx in fp.tools):
                rules.append("D5")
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
        rules, covered = _scan_text(fp, text)
        top = surface.split(".")[0]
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
    return {
        "llm_provider": getattr(settings, "llm_provider", None),
        "llm_model": getattr(settings, "llm_model", None),
        "privacy_mode": getattr(settings, "deployment_privacy_mode", None),
        "api_style": getattr(settings, "azure_openai_api", None) if getattr(settings, "llm_provider", "") == "azure_openai" else None,
        "judge_enabled": bool(getattr(settings, "guard_llm_judge", False)),
        "guard_enabled": bool(getattr(settings, "guard_enabled", True)),
        "output_guard": str(getattr(settings, "de_output_guard", "enforce")),
        "disclosure_input": str(getattr(settings, "de_disclosure_input", "on")),
        "disclosure_guard": str(getattr(settings, "de_disclosure_guard", "enforce")),
    }
