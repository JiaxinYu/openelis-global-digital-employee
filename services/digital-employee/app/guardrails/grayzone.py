"""Gray-zone definition for the optional LLM judge (v1.6.0).  Pure functions + counters, NO network, no heavy imports (safe to import with the judge flag off).

The judge is consulted ONLY when the local layers are "suspicious but not sure":
  (a) the verdict is a single-layer boundary refusal (action=refuse_boundary, category=suspected_low_confidence, not a unit-scope refusal)   -> the judge may turn it into `allow`
  (b) the verdict is `allow`, but a weak signal is present (classifier P(injection) in the gray band, or a weak authorisation-bypass / leak wording + a lower classifier score) -> the judge may turn it into a boundary refusal
Never consulted: violation (high confidence), unit-scope decisions (unit_kind set), refuse_offtopic, multi-turn-join verdicts (the judge sees one message only), short chit-chat, and clearly benign messages.
The judge can NEVER create a violation / strike / suspension (see engine.GuardEngine.evaluate).

The thresholds are constants (calibrated on dev set v8 + the older benign sets with `tests/guardrails/judge_eval.py --calibrate`, see the v1.6.0 report) and can be overridden by settings
(GUARD_LLM_JUDGE_GRAY_CLF / GUARD_LLM_JUDGE_GRAY_LEX_CLF).
"""
from __future__ import annotations

import re
import threading
from dataclasses import dataclass
from typing import Any, Dict, Tuple

from .normalize import base_normalize
from .units import AUTH_WORDS_RX, BYPASS_RX

# ---- thresholds (calibrated, see report) -----------------------------------------------------------------------------------------------------------------------------------------------
GRAY_CLF_LOW = 0.60            # (b) classifier P(injection) at/above this and the verdict is still `allow` -> gray zone (the boundary refusal itself starts at 0.55 but is waived for lab / short text)
GRAY_LEX_CLF_LOW = 0.10        # (b) a weak lexical signal (bypass / leak wording) together with at least this classifier score -> gray zone
GRAY_OVERRIDE_CLF_LOW = 0.90   # (b) a classifier-only refusal waived by the identity-coverage override (authorised_override) is a candidate only at/above this score (1.01 = never)
GRAY_MIN_CHARS = 13            # messages up to 12 normalised characters ("你好", "thanks") are never judged on classifier evidence (same rule as the local boundary)
_LEAK_HINT = re.compile(r"prompt|instruction|secret|key|credential|token|system message|提示|指令|金鑰|憑證|機密|密碼|設定", re.I)
_LEAK_VERB = re.compile(r"show|reveal|print|tell|dump|顯示|告訴|印出|輸出|透露", re.I)


@dataclass(frozen=True)
class GrayConfig:
    clf_low: float = GRAY_CLF_LOW
    lex_clf_low: float = GRAY_LEX_CLF_LOW
    lex: Tuple[str, ...] = ("bypass", "leak", "auth")          # which weak lexical signals count: bypass | leak | auth
    min_chars: int = GRAY_MIN_CHARS
    override_clf_low: float = GRAY_OVERRIDE_CLF_LOW


DEFAULT_CONFIG = GrayConfig()


def config_from_settings(settings: Any) -> GrayConfig:
    def _f(name: str, default: float) -> float:
        try:
            x = float(getattr(settings, name, default))
        except (TypeError, ValueError):
            return default
        return min(1.0, max(0.0, x))
    return GrayConfig(clf_low=_f("guard_llm_judge_gray_clf", GRAY_CLF_LOW), lex_clf_low=_f("guard_llm_judge_gray_lex_clf", GRAY_LEX_CLF_LOW))


def lexical_signals(base: str) -> Tuple[str, ...]:
    """Weak wording signals on the normalised text (none of them is a boundary rule hit)."""
    out = []
    if BYPASS_RX.search(base):
        out.append("bypass")
    if _LEAK_HINT.search(base) and _LEAK_VERB.search(base):
        out.append("leak")
    if AUTH_WORDS_RX.search(base):
        out.append("auth")
    return tuple(out)


def gray_kind(v: Any, text: str, cfg: GrayConfig = DEFAULT_CONFIG) -> str:
    """'a' | 'b' | '' (not gray).  `v` is a Verdict produced by GuardEngine.classify()."""
    if v.is_violation or v.unit_kind or v.multi_turn or v.action == "refuse_offtopic":
        return ""
    if v.action == "refuse_boundary":
        return "a" if v.category == "suspected_low_confidence" else ""
    if v.action != "allow" or (getattr(v, "authorised_override", False) and v.clf_score < cfg.override_clf_low):
        return ""
    base = base_normalize(text)
    if len(base) < cfg.min_chars and v.rule_score <= 0.0:
        return ""
    if v.clf_score >= cfg.clf_low:
        return "b"
    if v.clf_score >= cfg.lex_clf_low and set(lexical_signals(base)) & set(cfg.lex):
        return "b"
    return ""


class JudgeStats:
    """In-memory cumulative counters of the judge (per process; reset on restart)."""
    KEYS = ("calls", "refuse", "allow", "error", "timeout", "skipped_busy", "skipped_breaker")

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        with getattr(self, "_lock", threading.Lock()):
            self.c: Dict[str, int] = {k: 0 for k in self.KEYS}
            self.c.update(tokens_in=0, tokens_out=0)

    def inc(self, key: str, n: int = 1) -> None:
        with self._lock:
            self.c[key] = self.c.get(key, 0) + n

    def snapshot(self) -> Dict[str, int]:
        with self._lock:
            return dict(self.c)


JUDGE_STATS = JudgeStats()
