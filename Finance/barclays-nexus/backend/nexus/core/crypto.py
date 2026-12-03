"""Field-level encryption and token helpers.

Sensitive values stored in the database (e.g. TOTP secrets) are encrypted with a key derived from
``NEXUS_SECRET_KEY`` using HKDF. In production the secret comes from a secrets manager (see SECURITY.md).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from nexus.core.config import get_settings


@lru_cache
def _fernet(secret: str) -> Fernet:
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=b"nexus-field-encryption", info=b"v1").derive(
        secret.encode()
    )
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt_field(plaintext: str) -> str:
    return _fernet(get_settings().secret_key).encrypt(plaintext.encode()).decode()


def decrypt_field(ciphertext: str) -> str:
    try:
        return _fernet(get_settings().secret_key).decrypt(ciphertext.encode()).decode()
    except InvalidToken as exc:  # pragma: no cover - indicates key rotation without re-encryption
        raise RuntimeError("Unable to decrypt field: encryption key mismatch") from exc


def new_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def hmac_hex(value: str, purpose: str) -> str:
    key = hashlib.sha256((get_settings().secret_key + "|" + purpose).encode()).digest()
    return hmac.new(key, value.encode(), hashlib.sha256).hexdigest()
