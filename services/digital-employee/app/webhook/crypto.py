from __future__ import annotations

import base64
import hashlib
import secrets

from cryptography.fernet import Fernet

from app.core.config import Settings


def _build_fernet(settings: Settings) -> Fernet:
    raw_key = (settings.webhook_encryption_key or "").strip()
    if raw_key:
        try:
            return Fernet(raw_key.encode("utf-8"))
        except Exception:
            derived = base64.urlsafe_b64encode(hashlib.sha256(raw_key.encode("utf-8")).digest())
            return Fernet(derived)
    # Derive deterministic 32-byte Fernet key from bridge shared secret
    derived = base64.urlsafe_b64encode(
        hashlib.sha256(f"oe-de-webhook:{settings.bridge_shared_secret}".encode("utf-8")).digest()
    )
    return Fernet(derived)


def generate_webhook_secret() -> str:
    return f"whsec_{secrets.token_urlsafe(32)}"


def encrypt_webhook_secret(plaintext: str, settings: Settings) -> str:
    f = _build_fernet(settings)
    return f.encrypt(plaintext.encode("utf-8")).decode("ascii")


def decrypt_webhook_secret(ciphertext: str, settings: Settings) -> str:
    f = _build_fernet(settings)
    return f.decrypt(ciphertext.encode("ascii")).decode("utf-8")
