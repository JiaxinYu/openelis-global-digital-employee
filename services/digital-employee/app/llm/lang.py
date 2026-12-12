"""Reply-language handling for the LLM prompt.

The browser sends the OpenELIS locale ("Select Locale") with every chat request. Only a *language name from this
table* is ever placed in a prompt - the raw client string is validated and never interpolated, so the locale cannot
be used to inject instructions.  Canned (non-LLM) texts keep using the coarse zh-TW / en switch (``user_ctx.locale``).
"""
from __future__ import annotations

import re
from typing import Optional

_CODE_RE = re.compile(r"^[A-Za-z]{2,3}(?:[-_][A-Za-z0-9]{2,8}){0,2}$")

# base language -> English name used in the prompt
_LANGUAGE_NAMES = {
    "en": "English", "fr": "French", "es": "Spanish", "pt": "Portuguese", "de": "German", "ru": "Russian",
    "uk": "Ukrainian", "ro": "Romanian", "bg": "Bulgarian", "ar": "Arabic", "sw": "Swahili", "vi": "Vietnamese",
    "id": "Indonesian", "mg": "Malagasy", "lg": "Luganda", "am": "Amharic", "ta": "Tamil", "si": "Sinhala",
    "ja": "Japanese", "ko": "Korean", "it": "Italian", "nl": "Dutch", "hi": "Hindi", "th": "Thai",
}
_TRADITIONAL = {"TW", "HK", "MO", "Hant"}


def canonical_reply_locale(raw: Optional[str]) -> str:
    """Validated BCP-47-ish code ("fr", "fr-MG", "zh-TW", "zh-CN"); anything malformed or unknown -> "en"."""
    if not raw or not isinstance(raw, str):
        return "en"
    s = raw.strip()
    if not _CODE_RE.match(s):
        return "en"
    lang, *rest = s.replace("_", "-").split("-")
    lang = lang.lower()
    if lang != "zh" and lang not in _LANGUAGE_NAMES:
        return "en"
    parts = [lang]
    for p in rest:
        parts.append(p.upper() if len(p) == 2 else p.title() if len(p) == 4 else p.lower())
    return "-".join(parts)


def language_name(raw: Optional[str]) -> str:
    """Language the assistant must answer in, e.g. "French (fr)", "Traditional Chinese (zh-TW)"."""
    code = canonical_reply_locale(raw)
    lang, *rest = code.split("-")
    if lang == "zh":
        if any(p in _TRADITIONAL for p in rest):
            return "Traditional Chinese (zh-TW)"
        return "Simplified Chinese (zh-CN)"
    return f"{_LANGUAGE_NAMES[lang]} ({lang})"
