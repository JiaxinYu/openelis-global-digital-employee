"""M3: bridge nonce de-duplication (replay protection).

The bridge signs every request with a fresh uuid4 nonce.  The timestamp window alone (BRIDGE_MAX_SKEW_SECONDS) still allows a captured
header set to be replayed inside the window; remembering each nonce for >= 2x the window closes that: the 2nd use is refused.
  memory backend: process-local dict + TTL (single worker).  db backend: agent_meta.bridge_nonces (primary key = hash of nonce),
  shared by several workers / replicas.  Capacity exhaustion fails CLOSED (503) instead of forgetting old nonces.
"""
from __future__ import annotations

import hashlib
import threading
import time
from typing import Dict, Optional

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.core.config import Settings
from app.core.errors import AgentError


def nonce_ttl_seconds(settings: Settings) -> int:
    return max(int(settings.bridge_max_skew_seconds) * 2, int(settings.bridge_nonce_min_ttl_seconds))


def _hash(nonce: str) -> str:
    return hashlib.sha256(nonce.encode("utf-8")).hexdigest()


class NonceStore:
    def __init__(self, ttl: int, max_entries: int = 200000, engine=None, backend: str = "memory") -> None:
        self.ttl, self.max_entries, self.engine, self.backend = ttl, max_entries, engine, backend
        self._seen: Dict[str, float] = {}
        self._lock = threading.Lock()
        self._last_purge = 0.0

    def check_and_store(self, nonce: str, now: Optional[float] = None) -> bool:
        """True = first use (accepted).  False = replay."""
        now = time.time() if now is None else now
        key = _hash(nonce)
        if self.backend == "db" and self.engine is not None:
            return self._db_check(key, now)
        with self._lock:
            if len(self._seen) >= self.max_entries or now - self._last_purge > self.ttl / 2:
                self._seen = {k: v for k, v in self._seen.items() if v > now}
                self._last_purge = now
            if key in self._seen and self._seen[key] > now:
                return False
            if len(self._seen) >= self.max_entries:
                raise AgentError(code="BRIDGE_NONCE_STORE_FULL", status_code=503, message="Replay-protection store is full.",
                                 localized_message="重放防護儲存已滿，暫時拒絕請求。")
            self._seen[key] = now + self.ttl
            return True

    def _db_check(self, key: str, now: float) -> bool:
        with self.engine.begin() as conn:
            if now - self._last_purge > self.ttl / 2:
                conn.execute(text("DELETE FROM agent_meta.bridge_nonces WHERE expires_at < now()"))
                self._last_purge = now
            try:
                with conn.begin_nested():
                    conn.execute(text("INSERT INTO agent_meta.bridge_nonces (nonce_hash, expires_at) "
                                      "VALUES (:h, now() + (:ttl * interval '1 second'))"), {"h": key, "ttl": self.ttl})
            except IntegrityError:
                return False
        return True


_store: Optional[NonceStore] = None
_store_lock = threading.Lock()


def get_nonce_store(settings: Settings) -> NonceStore:
    global _store
    ttl = nonce_ttl_seconds(settings)
    with _store_lock:
        if _store is None or _store.ttl != ttl or _store.backend != settings.bridge_nonce_backend:
            engine = None
            if settings.bridge_nonce_backend == "db":
                from app.db.session import get_db_manager
                engine = get_db_manager().agent_engine
            _store = NonceStore(ttl, settings.bridge_nonce_max_entries, engine, settings.bridge_nonce_backend)
        return _store


def reset_nonce_store() -> None:
    global _store
    with _store_lock:
        _store = None
