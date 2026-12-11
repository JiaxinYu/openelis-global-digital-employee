"""T33-BR5-1-08: keyed (HMAC) hash of the patient/accession reference written to audit rows.

An unkeyed hash of "INF" + 6 digits can be enumerated by anyone who can read the audit rows, so the reference is HMAC-SHA256'd with a secret that is
independent of BRIDGE_SHARED_SECRET (a leak or rotation of one must not affect the other).

Environment (read only from the process environment; never logged, never put in exceptions or audit content):
  DE_AUDIT_HMAC_KEY            current key: >= 32 bytes, not a placeholder.  New records always use it.
  DE_AUDIT_HMAC_KEY_PREVIOUS   optional, comma separated list of older keys: used ONLY by verify_ref() to match old records.

Fail-closed: when the current key is missing or weak, ``current_key()`` returns None, the single-patient lookup answers DATA_UNAVAILABLE (503) and a
warning that contains no key material is logged once.  There is deliberately no random per-process fallback (audit rows would become unverifiable) and
no derivation from any other secret.

Every audit record carries ``key_id`` = first 8 hex of HMAC(key, "oe-de-audit-key-id-v1"): it identifies the key without allowing the key to be recovered.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import os
import threading
from typing import List, NamedTuple, Optional, Tuple

logger = logging.getLogger(__name__)

ENV_CURRENT = "DE_AUDIT_HMAC_KEY"
ENV_PREVIOUS = "DE_AUDIT_HMAC_KEY_PREVIOUS"
MIN_KEY_BYTES = 32
_PLACEHOLDER_WORDS = ("generate", "changeme", "change-me", "change_me", "change me", "placeholder", "example", "dev-only", "your-key", "your_key", "replace", "secret", "password", "xxxx", "todo")
_MAC_DOMAIN = b"oe-de-audit-ref-v1"
_KID_DOMAIN = b"oe-de-audit-key-id-v1"


class AuditKeyUnavailable(RuntimeError):
    """Raised when a digest is requested but no usable DE_AUDIT_HMAC_KEY is configured (the message never contains key material)."""


class AuditKey(NamedTuple):
    key_id: str
    mac_key: bytes


def weak_reason(raw: str) -> Optional[str]:
    """None when acceptable, else a short reason that never repeats the value."""
    if not raw:
        return "empty"
    if len(raw.encode("utf-8")) < MIN_KEY_BYTES:
        return "shorter than %d bytes" % MIN_KEY_BYTES
    low = raw.lower()
    if any(w in low for w in _PLACEHOLDER_WORDS):
        return "looks like a placeholder"
    if len(set(raw)) < 8:
        return "too little variety"
    return None


def _make(raw: str) -> AuditKey:
    b = raw.encode("utf-8")
    return AuditKey(hmac.new(b, _KID_DOMAIN, hashlib.sha256).hexdigest()[:8], hmac.new(b, _MAC_DOMAIN, hashlib.sha256).digest())


_LOCK = threading.Lock()
_CACHE: Tuple[Optional[Tuple[str, str]], Optional[AuditKey], Tuple[AuditKey, ...]] = (None, None, ())
_WARNED: set = set()


def _warn_once(tag: str, msg: str) -> None:
    if tag not in _WARNED:
        _WARNED.add(tag)
        logger.warning(msg)


def reset_for_tests() -> None:
    global _CACHE
    with _LOCK:
        _CACHE = (None, None, ())
        _WARNED.clear()


def _load() -> Tuple[Optional[AuditKey], Tuple[AuditKey, ...]]:
    global _CACHE
    raw_cur = os.environ.get(ENV_CURRENT, "").strip()
    raw_prev = os.environ.get(ENV_PREVIOUS, "").strip()
    sig = (raw_cur, raw_prev)
    with _LOCK:
        if _CACHE[0] == sig:
            return _CACHE[1], _CACHE[2]
        cur: Optional[AuditKey] = None
        if not raw_cur:
            _warn_once("cur-missing", "%s is not set: single-patient lookups are disabled (DATA_UNAVAILABLE) until a key of at least %d bytes is configured." % (ENV_CURRENT, MIN_KEY_BYTES))
        else:
            why = weak_reason(raw_cur)
            if why:
                _warn_once("cur-weak", "%s is rejected (%s): single-patient lookups are disabled (DATA_UNAVAILABLE)." % (ENV_CURRENT, why))
            else:
                cur = _make(raw_cur)
        prev: List[AuditKey] = []
        for i, part in enumerate(p.strip() for p in raw_prev.split(",") if p.strip()):
            why = weak_reason(part)
            if why:
                _warn_once("prev-%d" % i, "entry %d of %s is ignored (%s)." % (i + 1, ENV_PREVIOUS, why))
                continue
            k = _make(part)
            if (cur is None or k.key_id != cur.key_id) and all(k.key_id != q.key_id for q in prev):
                prev.append(k)
        _CACHE = (sig, cur, tuple(prev))
        return cur, tuple(prev)


def current_key() -> Optional[AuditKey]:
    return _load()[0]


def key_available() -> bool:
    return current_key() is not None


def _digest(k: AuditKey, ref: str) -> str:
    return hmac.new(k.mac_key, ref.strip().upper().encode("utf-8"), hashlib.sha256).hexdigest()[:16]


def ref_digest(ref: str) -> Tuple[str, str]:
    """(key_id, 16-hex digest) with the CURRENT key; raises AuditKeyUnavailable when it is missing or weak."""
    k = current_key()
    if k is None:
        raise AuditKeyUnavailable("audit HMAC key is not configured")
    return k.key_id, _digest(k, ref)


def verify_ref(ref: str, digest: str, key_id: Optional[str] = None) -> bool:
    """True when ``digest`` is the audit hash of ``ref`` under the current key, else under a previous key (only the one named by ``key_id`` when given)."""
    cur, prev = _load()
    digest = (digest or "").strip().lower()
    for k in ([cur] if cur else []) + list(prev):
        if key_id and k.key_id != key_id:
            continue
        if hmac.compare_digest(_digest(k, ref), digest):
            return True
    return False
