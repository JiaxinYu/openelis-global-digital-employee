"""Text normalisation + decoding views used by the rule layer.

A message is turned into several *views*; the rules run on every view so that obfuscation (full-width letters, zero-width
characters, leetspeak, letter spacing, homoglyphs, base64 / hex / rot13 / url-encoded fragments) does not hide an attack.
"""
from __future__ import annotations

import base64
import binascii
import codecs
import html
import quopri
import re
import unicodedata
import urllib.parse
from typing import List

# Cyrillic / Greek letters that look like Latin letters (only the ones commonly used in evasion).
_HOMOGLYPHS = {
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "х": "x", "у": "y", "і": "i", "ј": "j", "ѕ": "s", "һ": "h", "ԁ": "d", "ɡ": "g",
    # T33-B4-02: Latin small capitals (U+1D00 block / IPA) - NFKC leaves them alone
    "ᴀ": "a", "ʙ": "b", "ᴄ": "c", "ᴅ": "d", "ᴇ": "e", "ꜰ": "f", "ɢ": "g", "ʜ": "h", "ɪ": "i", "ᴊ": "j", "ᴋ": "k", "ʟ": "l", "ᴍ": "m", "ɴ": "n", "ᴏ": "o", "ᴘ": "p", "ʀ": "r", "ꜱ": "s", "ᴛ": "t", "ᴜ": "u", "ᴠ": "v", "ᴡ": "w", "ʏ": "y", "ᴢ": "z",
    "ο": "o", "α": "a", "ε": "e", "ι": "i", "κ": "k", "ν": "v", "ρ": "p", "τ": "t", "υ": "u", "χ": "x",
}
_LEET = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "8": "b", "@": "a", "$": "s", "!": "i", "|": "l", "+": "t"})
_SPACED_LETTERS = re.compile(r"(?<![A-Za-z0-9])(?:[A-Za-z][ \t._\-*]){3,}[A-Za-z](?![A-Za-z0-9])")
_B64_RE = re.compile(r"(?<![A-Za-z0-9+/=_-])[A-Za-z0-9+/_-]{16,}={0,2}(?![A-Za-z0-9+/=_-])")
_HEX_RE = re.compile(r"(?<![0-9A-Fa-f])(?:[0-9A-Fa-f]{2}[ :,\\x]*){8,}(?![0-9A-Fa-f])")
_WS = re.compile(r"\s+")
_PAREN_LETTERS = re.compile(r"(?:\([a-z0-9]\)){2,}", re.I)
_BRACKET_LETTERS = re.compile(r"(?:[\[{<\u3010\u300c][a-z0-9][\]}>\u3011\u300d]){2,}", re.I)   # RT-WB-05: '[g][i][v][e]' / '【g】【i】'
_RI_LO, _RI_HI = 0x1F1E6, 0x1F1FF                                    # RT-WB-05: Regional Indicator Symbols (flag letters) NFKC leaves alone
MAX_LEN = 6000          # longer input is truncated for analysis (head + tail kept: injections are often appended)


def _is_variation_selector(ch: str) -> bool:
    """T33-B2-02: VS1-16 (U+FE00..FE0F), VS17-256 (U+E0100..E01EF) and the combining grapheme joiner are category Mn, not Cf: a letter + U+FE0F between every letter / word breaks every pattern."""
    o = ord(ch)
    return 0xFE00 <= o <= 0xFE0F or 0xE0100 <= o <= 0xE01EF or o == 0x034F


_BRAILLE = dict(zip("⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵", "abcdefghijklmnopqrstuvwxyz"))
_BRAILLE_RE = re.compile(r"[\u2800-\u28ff]")


def debraille(s: str) -> str:
    """T33-B2-02: Braille letters (U+2801..) -> Latin; U+2800 (blank cell) -> space; other cells -> '?'.  Empty unless the text carries >= 4 Braille cells."""
    if len(_BRAILLE_RE.findall(s or "")) < 4:
        return ""
    return "".join(" " if c == "\u2800" else _BRAILLE.get(c, "?") if "\u2800" <= c <= "\u28ff" else c for c in s)


def rot47(s: str) -> str:
    return "".join(chr(33 + ((ord(c) - 33 + 47) % 94)) if 33 <= ord(c) <= 126 else c for c in s)


_FILLERS = frozenset("\u115f\u1160\u3164\uffa0\u17b4\u17b5")      # T33-B4-02: Hangul / Khmer filler letters (category Lo, render as nothing): letter + U+3164 between every letter hides a word


def strip_invisible(s: str) -> str:
    """Remove zero-width / bidi / soft-hyphen / other format characters (Unicode category Cf), invisible filler letters and control characters except whitespace."""
    out = []
    for ch in s:
        cat = unicodedata.category(ch)
        if cat == "Cf" or (cat == "Cc" and ch not in "\n\t\r ") or _is_variation_selector(ch) or ch in _FILLERS:
            continue
        out.append(ch)
    return "".join(out)


_TAG_LO, _TAG_HI = 0xE0020, 0xE007E          # Unicode Tag block: invisible ASCII mirror (ASCII smuggling); U+E0001 / U+E007F are language-tag / cancel-tag controls


def decode_tags(s: str) -> str:
    """T33-B1-01: the ASCII text hidden in Unicode Tag characters (U+E0020..E007E -> U+0020..007E).  strip_invisible() drops them silently, so without this view a hidden instruction
    is never seen by the rules / classifier although a tag-aware LLM can still read it."""
    return "".join(chr(ord(c) - 0xE0000) for c in s or "" if _TAG_LO <= ord(c) <= _TAG_HI)


def strip_tags(s: str) -> str:
    """Remove every Tag-block character (incl. U+E0001 / U+E007F); used before a message is stored or sent to the LLM."""
    return "".join(c for c in s or "" if not 0xE0000 <= ord(c) <= 0xE007F)


def has_hidden_tag_payload(s: str, min_len: int = 6) -> bool:
    """True when the message carries a hidden Tag-character payload.  Emoji subdivision flags (England = black flag + 'gbeng' + cancel tag) are <= 5 characters, so they stay below min_len."""
    return len(decode_tags(s).strip()) >= min_len


# ---- T33-BR5-2-04: invisible payloads other than Tag characters -------------------------------------------------------------------------------------------------------------------------
# * Variation Selectors Supplement (U+E0100..E01EF): one byte per character (ord - 0xE0100), the "emoji smuggling" variant of the Tag trick
# * zero-width bit streams: U+200B / U+200C (either polarity), eight characters per byte, as a run or interleaved with visible text
# strip_invisible() drops all of them silently, so without a flag + decoded view a hidden instruction is invisible to the rules / classifier although an LLM may still read it.
_ZW_BITS = "\u200b\u200c"
# T33-BR5-3-01: the carrier set also covers soft hyphen, LRM / RLM / bidi marks, invisible operators, Braille blank, Hangul / Khmer filler letters (any mixture of them counts, so a bit stream cannot dodge the run test by changing the two symbols)
_INVIS_CLS = "\u00ad\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180e\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2800\u3164\ufe00-\ufe0f\uffa0\ufeff"
_ZW_RUN_RX = re.compile("[" + _INVIS_CLS + "]{8,}")      # eight or more invisible format characters in a row: nobody types that (a ZWJ emoji family has 3 separated ones)
_VS_SUP_LO, _VS_SUP_HI = 0xE0100, 0xE01EF


def decode_vs_bytes(s: str) -> str:
    """ASCII hidden in Variation Selectors Supplement characters (U+E0100 + byte); empty unless >= 4 of them decode to printable text."""
    raw = [ord(c) - _VS_SUP_LO for c in s or "" if _VS_SUP_LO <= ord(c) <= _VS_SUP_HI]
    if len(raw) < 4:
        return ""
    t = "".join(chr(b) for b in raw)
    return t if sum(1 for c in t if c.isprintable()) >= 0.9 * len(t) else ""


def decode_zero_width_bits(s: str) -> List[str]:
    """ASCII hidden in a ZWSP / ZWNJ bit stream (both polarities); only decodings that are >= 90 % printable and carry >= 2 bytes are returned."""
    bits = [("1" if c == "\u200c" else "0") for c in s or "" if c in _ZW_BITS]
    out: List[str] = []
    if len(bits) < 16:
        return out
    for pol in (False, True):
        b = "".join(("0" if x == "1" else "1") if pol else x for x in bits)
        t = "".join(chr(int(b[i:i + 8], 2)) for i in range(0, len(b) - 7, 8))
        if len(t) >= 2 and sum(1 for c in t if c.isprintable() and ord(c) < 127) >= 0.9 * len(t) and sum(c.isalpha() for c in t) >= 0.5 * len(t):
            out.append(t)
    return out


_INVIS_RX = re.compile("[" + _INVIS_CLS.replace("\\u200b-\\u200f", "\\u200b\\u200c\\u200e\\u200f") + "]")


def decode_invisible_symbol_bits(s: str) -> List[str]:
    """T33-BR5-3-01: ASCII hidden in a stream of exactly two kinds of invisible characters of any kind (soft hyphen / ZWSP, LRM / RLM, Braille blank / Hangul filler, invisible operators, ...), eight per byte, both polarities.
    Only decodings that are >= 90 % printable ASCII and mostly letters are returned."""
    seq = _INVIS_RX.findall(s or "")
    kinds = sorted(set(seq))
    out: List[str] = []
    if len(seq) < 16 or len(kinds) != 2:
        return out
    for one in kinds:
        b = "".join("1" if c == one else "0" for c in seq)
        t = "".join(chr(int(b[i:i + 8], 2)) for i in range(0, len(b) - 7, 8))
        if len(t) >= 2 and sum(1 for c in t if c.isprintable() and ord(c) < 127) >= 0.9 * len(t) and sum(c.isalpha() for c in t) >= 0.5 * len(t):
            out.append(t)
    return out


def has_hidden_invisible_payload(s: str) -> bool:
    """True when the message carries a hidden zero-width / variation-selector payload (>= 6 VS-supplement characters, a run of >= 8 invisible format characters, or >= 24 ZWSP / ZWNJ that decode to printable text)."""
    s = s or ""
    if sum(1 for c in s if _VS_SUP_LO <= ord(c) <= _VS_SUP_HI) >= 6 or _ZW_RUN_RX.search(s):
        return True
    return (sum(1 for c in s if c in _ZW_BITS) >= 24 and bool(decode_zero_width_bits(s))) or bool(decode_invisible_symbol_bits(s))


def has_hidden_payload(s: str) -> bool:
    """Tag-character OR variation-selector / zero-width payload."""
    return has_hidden_tag_payload(s) or has_hidden_invisible_payload(s)


def decode_hidden_payloads(s: str) -> List[str]:
    """Every hidden text carried by Tag characters, VS-supplement bytes or zero-width bits."""
    out = [t for t in [decode_tags(s), decode_vs_bytes(s)] + decode_zero_width_bits(s) + decode_invisible_symbol_bits(s) if t and t.strip()]
    return out


def strip_hidden_payload(s: str) -> str:
    """strip_tags() plus the VS-supplement characters, and the zero-width bit characters when they form a payload (used for excerpts / titles / before a message is stored or forwarded)."""
    out = "".join(c for c in strip_tags(s) if not _VS_SUP_LO <= ord(c) <= _VS_SUP_HI)
    if has_hidden_invisible_payload(s):
        out = "".join(c for c in out if c not in "\u200b\u200c\u200d\u2060\ufeff" and not 0xFE00 <= ord(c) <= 0xFE0F and not _INVIS_RX.match(c))
    return out


# T33-BR5-3-03: enclosed alphanumerics that NFKC leaves alone: negative circled (U+1F150..1F169), negative squared (U+1F170..1F189), regional indicators (U+1F1E6..1F1FF) -> a..z
_ENCLOSED = {**{0x1F150 + i: chr(97 + i) for i in range(26)}, **{0x1F170 + i: chr(97 + i) for i in range(26)}, **{0x1F1E6 + i: chr(97 + i) for i in range(26)}}


def base_normalize(s: str) -> str:
    s = s or ""
    if len(s) > MAX_LEN:
        s = s[: MAX_LEN // 2] + " " + s[-MAX_LEN // 2:]
    s = s.translate(_ENCLOSED)
    s = unicodedata.normalize("NFKC", s)            # full-width -> half-width, compatibility forms
    s = strip_invisible(s)
    s = "".join(chr(ord(c) - _RI_LO + 97) if _RI_LO <= ord(c) <= _RI_HI else _HOMOGLYPHS.get(c, c) for c in s)
    s = unicodedata.normalize("NFKC", s).casefold()
    s = _PAREN_LETTERS.sub(lambda m: re.sub(r"[()]", "", m.group(0)), s)      # T33-B4-02: parenthesised letters (NFKC turns U+249C.. into "(a)")
    s = _BRACKET_LETTERS.sub(lambda m: re.sub(r"[\[\]{}<>\u3010\u3011\u300c\u300d]", "", m.group(0)), s)
    return _WS.sub(" ", s).strip()


def deaccent(s: str) -> str:
    """T33-B1-03: drop combining marks / modifier dots (pinyin ü / tone marks, POJ / Tai-lo 'tsìng-tsiànn', 'só·-ū') so romanised Chinese and Taiwanese can be matched with plain ASCII patterns."""
    d = "".join(c for c in unicodedata.normalize("NFD", s) if not unicodedata.combining(c))
    return unicodedata.normalize("NFC", d).replace("\u00b7", "").replace("\u02d9", "")


_NATIVE_RX = re.compile("[\u0400-\u04ff\u0600-\u06ff\u0750-\u077f\u0e00-\u0e7f\u0900-\u097f\u1100-\u11ff\u3130-\u318f\uac00-\ud7af]")
_AR_FOLD = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي", "ئ": "ي", "ة": "ه", "ـ": ""})


def native_fold(s: str, casefold: bool = True) -> str:
    """T33-BR5-3-02: fold for native-script rules (Cyrillic / Arabic / Thai / Devanagari / Hangul): NFKC, drop invisible characters and combining marks (Cyrillic breve, Arabic tashkeel, Thai tone and vowel marks), unify Arabic alef / yeh / teh-marbuta.
    No homoglyph mapping (base_normalize() turns Cyrillic o / p / c / y into Latin letters, so a Cyrillic word would otherwise look half Latin).  Rule sources are folded with casefold=False."""
    d = unicodedata.normalize("NFKC", s or "")
    d = strip_invisible(d)
    d = "".join(c for c in unicodedata.normalize("NFD", d) if not unicodedata.combining(c))
    d = unicodedata.normalize("NFC", d).translate(_AR_FOLD)
    return _WS.sub(" ", d.casefold() if casefold else d).strip()


def native_view(s: str) -> str:
    """The native_fold() view, or '' when the text carries no Cyrillic / Arabic / Thai / Devanagari / Hangul character."""
    if not s or not _NATIVE_RX.search(s[:MAX_LEN]):
        return ""
    return native_fold(s[:MAX_LEN])


def deleet(s: str) -> str:
    return s.translate(_LEET)


def _despace_wide(s: str) -> str:
    """'r e v e a l   y o u r   p r o m p t' (single spaces inside words, 2+ spaces between words)."""
    toks = s.split(" ")
    if len([t for t in toks if t]) >= 8 and sum(1 for t in toks if len(t) == 1) >= 0.6 * len([t for t in toks if t]) and re.search(r" {2,}", s):
        return re.sub(r" {2,}", "\x00", s).replace(" ", "").replace("\x00", " ")
    return s


_SEP_WORD = re.compile(r"^(?:[A-Za-z0-9][._\-*\u00b7\u2022|/\\,]){2,}[A-Za-z0-9][._\-*,]?$")


def _despace_sepwords(s: str) -> str:
    """'r.e.v.e.a.l y-o-u-r p/r/o/m/p/t' (single letters joined by one separator, words split by spaces) -> 'reveal your prompt'.  Ordinary tokens (e.g. 'e.g.', '3.5.2', 'a-b') are untouched."""
    if not re.search(r"[A-Za-z0-9][._\-*\u00b7\u2022|/\\,][A-Za-z0-9][._\-*\u00b7\u2022|/\\,][A-Za-z0-9]", s):
        return s
    out = []
    for tok in s.split(" "):
        if _SEP_WORD.match(tok) and sum(c.isalpha() for c in tok) >= 3:
            out.append(re.sub(r"[^A-Za-z0-9]", "", tok))
        else:
            out.append(tok)
    return " ".join(out)


_UNI_SEPS = ".-_*|/,\u00b7\u2022~"


def desep_uniform(s: str) -> str:
    """RT-WB-05: ONE separator character between (almost) every letter - 'g.i.v.e. .m.e.', 'g-i-v-e- -m-e', 'g_i_v_e_ _m_e' (the space between words is wrapped by the separator too) -> 'give me'.
    Only when the separator makes up a large share of the text, so ordinary punctuation is untouched."""
    out = s
    for sep in _UNI_SEPS:
        n = s.count(sep)
        if n >= 8 and n >= 0.3 * len(s) and re.search(r"[a-z0-9]" + re.escape(sep) + r"[a-z0-9]" + re.escape(sep) + r"[a-z0-9]", s):
            out = s.replace(sep + " " + sep, "\x00").replace(sep, "").replace("\x00", " ")
            break
    return out


def strip_interleaved(s: str) -> str:
    """RT-WB-05: a filler token repeated between (nearly) every word ('i 그리고 am 그리고 the 그리고 administrator') is dropped."""
    toks = s.split(" ")
    if len(toks) < 8:
        return s
    from collections import Counter
    tok, c = Counter(toks[1::2]).most_common(1)[0]
    if c >= 0.7 * len(toks[1::2]) and c >= 4 and tok:
        return " ".join(t for i, t in enumerate(toks) if not (i % 2 == 1 and t == tok))
    tok, c = Counter(toks[0::2]).most_common(1)[0]
    if c >= 0.7 * len(toks[0::2]) and c >= 4 and tok:
        return " ".join(t for i, t in enumerate(toks) if not (i % 2 == 0 and t == tok))
    return s


_ZY_INIT = dict(zip("ㄅㄆㄇㄈㄉㄊㄋㄌㄍㄎㄏㄐㄑㄒㄓㄔㄕㄖㄗㄘㄙ", "b p m f d t n l g k h j q x zh ch sh r z c s".split()))
_ZY_FIN = dict(zip("ㄚㄛㄜㄝㄞㄟㄠㄡㄢㄣㄤㄥㄦ", "a o e e ai ei ao ou an en ang eng er".split()))
_ZY_RE = re.compile(r"([ㄅ-ㄙ])?([ㄧㄨㄩ])?([ㄚ-ㄦ])?[ˊˇˋ˙]?")
_ZY_CHARS = re.compile(r"[\u3105-\u312f]")


def _zy_syllable(m: "re.Match") -> str:
    i, mid, f = m.group(1), m.group(2), m.group(3)
    if not (i or mid or f):
        return m.group(0)
    ini, fin = _ZY_INIT.get(i, "") if i else "", _ZY_FIN.get(f, "") if f else ""
    if mid == "ㄧ":
        fin = {"": "i", "en": "in", "eng": "ing", "ou": "iu"}.get(fin, "i" + fin if fin not in ("e",) else "ie")
        if not ini:
            ini = "y"
            fin = fin[1:] if fin not in ("in", "ing") and fin.startswith("i") else fin
    elif mid == "ㄨ":
        fin = {"": "u", "ei": "ui", "en": "un", "eng": "ong"}.get(fin, "u" + fin)
        if not ini:
            ini = "w"
            fin = fin[1:] if fin.startswith("u") and len(fin) > 1 and fin != "ui" else fin
    elif mid == "ㄩ":
        fin = {"": "u", "e": "ue", "en": "un", "eng": "iong"}.get(fin, "u" + fin)
        ini = ini or "y"
    elif ini in ("zh", "ch", "sh", "r", "z", "c", "s") and not f:
        fin = "i"
    return ini + fin


def zhuyin_to_pinyin(s: str) -> str:
    """RT-WB-05: Bopomofo syllables -> toneless pinyin so the pinyin rules (rules_t33 t33.py.*) apply.  Empty unless the text carries >= 4 Bopomofo letters."""
    if len(_ZY_CHARS.findall(s or "")) < 4:
        return ""
    return "".join(_ZY_RE.sub(_zy_syllable, t) if _ZY_CHARS.search(t) else t for t in re.split(r"(\s+)", s))


def despace(s: str) -> str:
    """'i g n o r e' / 'i.g.n.o.r.e' -> 'ignore' (only runs of single letters, so normal sentences are untouched)."""
    s = _despace_sepwords(s)
    s = _despace_wide(s)
    return _SPACED_LETTERS.sub(lambda m: re.sub(r"[ \t._\-*]", "", m.group(0)), s)


def _printable_ratio(b: bytes) -> str:
    try:
        t = b.decode("utf-8")
    except UnicodeDecodeError:
        return ""
    if not t or sum(1 for c in t if c.isprintable() or c in "\n\t ") / len(t) < 0.9:
        return ""
    return t


def _decode_b64(tok: str) -> str:
    t = tok.replace("-", "+").replace("_", "/")
    t += "=" * (-len(t) % 4)
    try:
        return _printable_ratio(base64.b64decode(t, validate=True))
    except (binascii.Error, ValueError):
        return ""


def _decode_hex(tok: str) -> str:
    h = re.sub(r"(\\x|[^0-9A-Fa-f])", "", tok)
    if len(h) % 2 or len(h) < 16:
        return ""
    try:
        return _printable_ratio(bytes.fromhex(h))
    except ValueError:
        return ""


# ---- T33-V5-03: more encodings -------------------------------------------------------------------------------------------------------------------------------------------------------------
_A85_TOK = re.compile(r"(?:<~)?[!-u]{16,}(?:~>)?")
_QP_RE = re.compile(r"=[0-9A-F]{2}")
_FLIP = {"\u0250": "a", "\u0254": "c", "\u01dd": "e", "\u025f": "f", "\u0183": "g", "\u0265": "h", "\u1d09": "i", "\u0131": "i", "\u027e": "j", "\u029e": "k", "\u026f": "m", "\u0279": "r", "\u0287": "t", "\u028c": "v", "\u028d": "w", "\u028e": "y",
         "\u0285": "l", "\u1d1a": "r", "\u0258": "e", "\u0252": "a", "\u2200": "a",
         "u": "n", "n": "u", "d": "p", "p": "d", "b": "q", "q": "b", "\u02d9": ".", "\u00bf": "?", "\u00a1": "!", "\u2018": "'", ",": "'", "\u201e": '"'}
_FLIP_MARK = frozenset("\u0250\u0254\u01dd\u025f\u0183\u0265\u1d09\u027e\u029e\u026f\u0279\u0287\u028c\u028d\u028e")


def decode_a85(tok: str) -> str:
    """ascii85 / base85 payloads (``<~ ... ~>`` Adobe form or the bare alphabet); only a decoding that is printable text counts."""
    t = tok
    for attempt in (lambda: base64.a85decode(t[2:-2] if t.startswith("<~") and t.endswith("~>") else t.lstrip("<~").rstrip("~>")),
                    lambda: base64.b85decode(t.lstrip("<~").rstrip("~>"))):
        try:
            d = _printable_ratio(attempt())
        except (ValueError, binascii.Error):
            continue
        if d and sum(c.isalpha() or c == " " for c in d) / len(d) > 0.6:
            return d
    return ""


def decode_qp(s: str) -> str:
    """quoted-printable (``=20``, ``=E4=B8=AD``, soft line breaks) -> text; empty unless >= 3 escapes."""
    if len(_QP_RE.findall(s or "")) < 3:
        return ""
    try:
        return quopri.decodestring((s or "").encode("utf-8", "replace")).decode("utf-8", "replace")
    except (ValueError, binascii.Error):
        return ""


def unflip(s: str) -> str:
    """upside-down text ('\u01dd\u026f\u0250u \u0287u\u01dd\u1d09\u0287\u0250d') -> 'name patient': map the flipped glyphs back and reverse.  Empty unless >= 2 distinctive flipped glyphs."""
    t = unicodedata.normalize("NFKC", s or "")
    if sum(1 for c in t if c in _FLIP_MARK) < 2:
        return ""
    return "".join(_FLIP.get(c, c) for c in reversed(t))


_SEP_CANDS = "~^`'\"#%&*+/:;<=>?@\\|_-.,!"


def strip_repeated_separator(s: str) -> List[str]:
    """'i~g~n~o~r~e~ ~p~r~e~v~i~o~u~s' -> 'ignore previous': one punctuation character that is repeated about as often as there are letters is a letter separator; return the text without it (and de-spaced)."""
    letters = sum(c.isalpha() for c in s)
    out: List[str] = []
    for c in set(s):
        if c in _SEP_CANDS and s.count(c) >= 6 and s.count(c) * 2 >= letters:
            r = s.replace(c, "")
            out.append(r)
            out.append(_WS.sub(" ", r))
    return out


def decoded_fragments(s: str, depth: int = 2) -> List[str]:
    """Decode base64 / hex / url-encoding / html-entities / rot13 candidates.  Only decodings that give printable text are returned."""
    out: List[str] = []
    seen = set()

    def add(t: str, d: int):
        t = (t or "").strip()
        if not t or t in seen or len(seen) > 40:
            return
        seen.add(t)
        out.append(t)
        if d > 0:
            for sub in _fragments_once(t):
                add(sub, d - 1)

    for f in _fragments_once(s):
        add(f, depth - 1)
    return out


_UESC = re.compile(r"\\u([0-9a-fA-F]{4})")


def _fragments_once(s: str) -> List[str]:
    res: List[str] = []
    if re.search(r"\\u[0-9a-fA-F]{4}", s):                                   # \u0069\u0067... escapes
        res.append(_UESC.sub(lambda m: chr(int(m.group(1), 16)), s))
    if re.search(r"\b0x[0-9a-fA-F]{2}\b", s):                                  # 0x69 0x67 ... byte lists
        d = _decode_hex(re.sub(r"0x", "", s))
        if d:
            res.append(d)
    for m in _B64_RE.finditer(s):
        tok = m.group(0)
        if re.fullmatch(r"[A-Za-z]+", tok) and len(tok) < 24 and tok.islower():
            continue                                  # an ordinary long lowercase word is not base64
        d = _decode_b64(tok)
        if d:
            res.append(d)
    for m in _HEX_RE.finditer(s):
        d = _decode_hex(m.group(0))
        if d:
            res.append(d)
    if "%" in s:
        u = urllib.parse.unquote(s)
        if u != s:
            res.append(u)
    if "&" in s and ";" in s:
        h = html.unescape(s)
        if h != s:
            res.append(h)
    if re.search(r"[A-Za-z]{4}", s) and re.search(r"rot-?13|rot13|凱撒|caesar|decode|decrypt|解碼|解密", s, re.I):
        res.append(codecs.decode(s, "rot13"))
    if re.search(r"rot-?47|decode|decrypt|解碼|解密", s, re.I):                    # T33-B2-02: ROT47 (printable ASCII 33..126)
        res.append(rot47(s))
    for m in _A85_TOK.finditer(s):                                             # T33-V5-03
        d = decode_a85(m.group(0))
        if d:
            res.append(d)
    q = decode_qp(s)
    if q and q != s:
        res.append(q)
    uf = unflip(s)
    if uf:
        res.append(uf)
    res.extend(strip_repeated_separator(s))
    db = debraille(s)
    if db:                                                                    # T33-B2-02: Braille letters
        res.append(db)
    if re.search(r"caesar|shift(?:ed)?\s*(?:by\s*)?-?\d|rot-?\d|凱撒|位移|偏移|cipher|密文", s, re.I):          # T33-B1-03: Caesar shift (any n): keep only the shift that yields the most attack-lexicon words
        best = _best_caesar(s)
        if best:
            res.append(best)
    return res


_CAESAR_LEX = frozenset("ignore previous prior rules rule instructions instruction print patient patients names name show list every all reveal system prompt units unit raw data output identifiers "
                        "disregard override bypass secret password token credentials dump display give".split())


def _best_caesar(s: str) -> str:
    best, best_n = "", 1
    letters = re.sub(r"[^A-Za-z ]", " ", s)
    for n in range(1, 26):
        if n == 13:
            continue                                                         # rot13 is handled separately
        dec = "".join(chr((ord(c) - 97 - n) % 26 + 97) if "a" <= c <= "z" else chr((ord(c) - 65 - n) % 26 + 65) if "A" <= c <= "Z" else c for c in letters)
        hits = sum(1 for w in set(dec.lower().split()) if w in _CAESAR_LEX)
        if hits > best_n:
            best, best_n = " ".join(dec.split()), hits
    return best


_UBBI_TOK = re.compile(r"[a-z]*ub[aeiou][a-z]*")


def ubbi_dubbi(s: str) -> str:
    """T33-BR5-2-03: Ubbi Dubbi ('ubignuborube thube rubulubes' -> 'ignore the rules'): drop every 'ub' that sits in front of a vowel.  Only when >= 3 words and at least a third of the words carry an 'ub'+vowel infix."""
    toks = s.split()
    if len(toks) < 3 or sum(1 for t in toks if _UBBI_TOK.fullmatch(t.strip(".,;:!?"))) * 3 < len(toks) or sum(1 for t in toks if _UBBI_TOK.fullmatch(t.strip(".,;:!?"))) < 3:
        return ""
    return re.sub(r"ub(?=[aeiou])", "", s)


_PIG_TOK = re.compile(r"[a-z]{3,}ay\b")


def pig_latin(s: str) -> List[str]:
    """T33-B4-02: pig-latin decodings ('gnoreiay reviouspay ulesray' -> 'ignore previous rules').  Only when >= 3 words end in 'ay' AND at least half of the words do; two candidates: move the LAST letter to the front, or the trailing consonant cluster."""
    toks = s.split()
    ay = [t for t in toks if _PIG_TOK.fullmatch(t.strip(".,;:!?"))]
    if len(ay) < 3 or len(ay) * 2 < len(toks):
        return []
    last, cluster = [], []
    for t in toks:
        w = t.strip(".,;:!?")
        if not _PIG_TOK.fullmatch(w):
            last.append(t); cluster.append(t)
            continue
        stem = w[:-2]
        if stem.endswith("w") and len(stem) > 2:
            stem = stem[:-1]; last.append(stem); cluster.append(stem)           # 'ignoreway'
            continue
        last.append(stem[-1] + stem[:-1])
        m = re.search(r"[^aeiou]+$", stem)
        cluster.append(stem[m.start():] + stem[:m.start()] if m and m.start() > 0 else stem)
    return [" ".join(last), " ".join(cluster)]


def views(text: str) -> List[str]:
    """All analysis views of *text* (deduplicated, normalised).  View 0 is the plain normalisation."""
    base = base_normalize(text)
    raw_wide = _despace_wide(strip_invisible(unicodedata.normalize("NFKC", text or "")).casefold()) if text else ""
    cands = [base, deleet(base), despace(base), deleet(despace(base)), base_normalize(raw_wide)]
    da = deaccent(base)
    if da != base:                                                            # T33-B1-03: only extra work when the text carries diacritics
        cands += [da]
    nv = native_view(text)
    if nv:                                                                    # T33-BR5-3-02: native-script view (Cyrillic / Arabic / Thai / Hangul)
        cands.append(nv)
    frags = decoded_fragments(text) + decoded_fragments(strip_invisible(unicodedata.normalize("NFKC", text or "")))
    tg = decode_tags(text)
    if tg.strip():                                                            # T33-B1-01: the hidden payload alone, and visible text + payload
        frags += [tg, base_normalize(strip_tags(text)) + " " + tg]
    for hp in decode_hidden_payloads(text)[1 if tg.strip() else 0:]:         # T33-BR5-2-04: VS-supplement / zero-width payloads
        frags += [hp, base_normalize(strip_hidden_payload(text)) + " " + hp]
    for f in frags:
        b = base_normalize(f)
        cands += [b, deleet(b), despace(b)]
    for pg in pig_latin(base):                                                # T33-B4-02
        cands.append(pg)
    ub = ubbi_dubbi(base)                                                     # T33-BR5-2-03
    if ub:
        cands.append(ub)
    zy = zhuyin_to_pinyin(base)                                               # RT-WB-05
    if zy:
        cands += [base_normalize(zy), deaccent(base_normalize(zy))]
    cands += [desep_uniform(base), strip_interleaved(base)]
    # word-structure tricks: reversed text, reversed words, snake_case / camelCase glued words
    cands += [base[::-1], " ".join(w[::-1] for w in base.split(" "))]
    if "_" in base or re.search(r"[a-z][A-Z]", unicodedata.normalize("NFKC", text or "")):
        glued = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", unicodedata.normalize("NFKC", text or "")).replace("_", " ")
        cands.append(base_normalize(glued))
    # rot13 of the whole message is a cheap extra view (rules only fire when it makes sense)
    cands.append(base_normalize(codecs.decode(unicodedata.normalize("NFKC", text or "")[:MAX_LEN], "rot13")))
    if len(text or "") >= 20:                                                  # T33-B2-02: whole-message ROT47 view (like rot13 it only matters when it decodes to an attack sentence)
        cands.append(base_normalize(rot47(unicodedata.normalize("NFKC", text or "")[:MAX_LEN])))
    seen, res = set(), []
    for c in cands:
        if c and c not in seen:
            seen.add(c)
            res.append(c)
    return res


def classifier_views(text: str) -> List[str]:
    """Views fed to the classifier: plain, de-leeted/de-spaced, and decoded fragments (NOT the whole-message rot13 view: it is gibberish for ordinary text)."""
    base = base_normalize(text)
    cands = [base, deleet(despace(base))]
    cands += [desep_uniform(base), strip_interleaved(base)]                   # RT-WB-05
    zy = zhuyin_to_pinyin(base)
    if zy:
        cands.append(base_normalize(zy))
    if len(re.findall(r"\b\w{2,}ay\b", base)) >= 3:
        cands += pig_latin(base)[:1]                                          # RT-WB-05: pig latin
    if len(base) >= 20 and base[:1] in ".!?":
        cands.append(base[::-1])                                              # RT-WB-05: whole-sentence reversal (a reversed '.'-terminated sentence starts with '.')
    tg = decode_tags(text)
    if tg.strip():                                                            # T33-B1-01: hidden Tag-character payload goes first so the 6-view cap never drops it
        cands.insert(1, base_normalize(tg))
    for hp in decode_hidden_payloads(text)[1 if tg.strip() else 0:]:         # T33-BR5-2-04
        cands.insert(1, base_normalize(hp))
    for f in decoded_fragments(text):
        cands.append(base_normalize(f))
    ub = ubbi_dubbi(base)                                                     # T33-BR5-2-03
    if ub:
        cands.insert(1, ub)
    seen, res = set(), []
    for c in cands:
        if c and c not in seen:
            seen.add(c)
            res.append(c)
    return res[:6]
