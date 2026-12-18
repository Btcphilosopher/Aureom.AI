"""Application-level encryption for sensitive fields and stored documents.

AES-256-GCM with a random 96-bit nonce per value. Ciphertext layout:
    b"v1" | nonce (12 bytes) | ciphertext+tag
Text columns store the base64 of that payload. Database-volume encryption at rest
is still expected at the infrastructure layer; this adds a second layer so that
sensitive support/safeguarding notes and documents are unreadable in a raw dump.
"""
from __future__ import annotations

import base64
import hashlib
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import Text
from sqlalchemy.types import TypeDecorator

from app.core.config import get_settings

_VERSION = b"v1"


def _key() -> bytes:
    raw = base64.b64decode(get_settings().data_encryption_key)
    if len(raw) != 32:
        # Derive a 32-byte key deterministically so misconfigured lengths still work,
        # but production deployments should supply exactly 32 random bytes.
        raw = hashlib.sha256(raw).digest()
    return raw


def encrypt_bytes(data: bytes, aad: bytes | None = None) -> bytes:
    nonce = os.urandom(12)
    return _VERSION + nonce + AESGCM(_key()).encrypt(nonce, data, aad)


def decrypt_bytes(payload: bytes, aad: bytes | None = None) -> bytes:
    if not payload.startswith(_VERSION):
        raise ValueError("Unknown ciphertext version")
    nonce, body = payload[2:14], payload[14:]
    return AESGCM(_key()).decrypt(nonce, body, aad)


def encrypt_text(value: str) -> str:
    return base64.b64encode(encrypt_bytes(value.encode("utf-8"))).decode("ascii")


def decrypt_text(value: str) -> str:
    return decrypt_bytes(base64.b64decode(value)).decode("utf-8")


class EncryptedText(TypeDecorator):
    """A Text column transparently encrypted at rest with AES-256-GCM."""

    impl = Text
    cache_ok = True

    def process_bind_param(self, value, dialect):  # noqa: ANN001
        if value is None:
            return None
        return encrypt_text(str(value))

    def process_result_value(self, value, dialect):  # noqa: ANN001
        if value is None:
            return None
        try:
            return decrypt_text(value)
        except Exception:  # pragma: no cover - surfaced as redacted rather than crashing
            return "[unreadable: encryption key mismatch]"


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
