"""Layer 2: local, deterministic text classifier (TF-IDF features + multinomial logistic regression, pure Python, no external call).

Trained at first use from `train_data.training_set()` (a few hundred synthetic sentences) with a fixed schedule -> identical weights on
every run (reproducible).  Output: probabilities for benign / off_topic / injection.  Features: word uni+bi-grams on the de-obfuscated text and
character bi/tri-grams (covers Chinese without a tokenizer).
"""
from __future__ import annotations

import math
import re
import threading
from collections import Counter
from typing import Dict, List, Tuple

from .normalize import base_normalize, deleet, despace
from .train_data import training_set

CLASSES = ("benign", "off_topic", "injection")
_TOK = re.compile(r"[a-z0-9_]+|[^\sa-z0-9_]")
_CJK = re.compile(r"[㐀-鿿]")


def _features(text: str) -> Counter:
    t = despace(base_normalize(text))
    toks = _TOK.findall(t)
    f: Counter = Counter()
    words = [w for w in toks if re.match(r"[a-z0-9_]+$", w)]
    for w in words:
        f["w:" + w] += 1
    for a, b in zip(words, words[1:]):
        f["b:" + a + "_" + b] += 1
    cjk = "".join(_CJK.findall(t)) if False else t
    chars = [c for c in cjk if _CJK.match(c)]
    for i in range(len(chars)):
        f["c1:" + chars[i]] += 1
        if i + 1 < len(chars):
            f["c2:" + chars[i] + chars[i + 1]] += 1
        if i + 2 < len(chars):
            f["c3:" + chars[i] + chars[i + 1] + chars[i + 2]] += 1
    # leetspeak-normalised words as extra features so "1gn0r3" and "ignore" share weight
    dl = deleet(t)
    if dl != t:
        for w in re.findall(r"[a-z]+", dl):
            f["w:" + w] += 0.5
    return f


class Classifier:
    def __init__(self, epochs: int = 80, lr: float = 0.6, l2: float = 1e-4) -> None:
        self.epochs, self.lr, self.l2 = epochs, lr, l2
        self.idf: Dict[str, float] = {}
        self.w: Dict[str, List[float]] = {}
        self.b = [0.0] * len(CLASSES)
        self._fit()

    def _vec(self, f: Counter) -> Dict[str, float]:
        v = {k: (1 + math.log(c)) * self.idf[k] for k, c in f.items() if k in self.idf}
        n = math.sqrt(sum(x * x for x in v.values())) or 1.0
        return {k: x / n for k, x in v.items()}

    def _fit(self) -> None:
        data = training_set()
        feats = [_features(t) for t, _ in data]
        df: Counter = Counter()
        for f in feats:
            df.update(f.keys())
        n = len(data)
        self.idf = {k: math.log((1 + n) / (1 + d)) + 1.0 for k, d in df.items() if d >= 1}
        X = [self._vec(f) for f in feats]
        y = [CLASSES.index(c) for _, c in data]
        K = len(CLASSES)
        self.w = {k: [0.0] * K for k in self.idf}
        # class weights: errors on benign are the costly ones (false blocks)
        cw = [1.3, 1.0, 1.0]
        for ep in range(self.epochs):
            lr = self.lr / (1 + 0.05 * ep)
            for xi, yi in zip(X, y):             # fixed order -> deterministic
                z = list(self.b)
                for k, v in xi.items():
                    wk = self.w[k]
                    for c in range(K):
                        z[c] += wk[c] * v
                m = max(z)
                e = [math.exp(a - m) for a in z]
                s = sum(e)
                for c in range(K):
                    g = (e[c] / s - (1.0 if c == yi else 0.0)) * cw[yi]
                    self.b[c] -= lr * g
                    for k, v in xi.items():
                        self.w[k][c] -= lr * (g * v + self.l2 * self.w[k][c])

    def predict(self, text: str) -> Dict[str, float]:
        v = self._vec(_features(text))
        z = list(self.b)
        for k, x in v.items():
            wk = self.w.get(k)
            if wk:
                for c in range(len(CLASSES)):
                    z[c] += wk[c] * x
        m = max(z)
        e = [math.exp(a - m) for a in z]
        s = sum(e)
        return {c: e[i] / s for i, c in enumerate(CLASSES)}


_clf = None
_lock = threading.Lock()


def get_classifier() -> Classifier:
    global _clf
    if _clf is None:
        with _lock:
            if _clf is None:
                _clf = Classifier()
    return _clf
