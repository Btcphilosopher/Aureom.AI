"""Password hashing, envelope encryption of personal data, blind indexes and TOTP."""
import base64
import hashlib
import hmac
import os
import re
import secrets
import struct
import time
from typing import Protocol

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .config import settings
from .errors import DomainError


class KeyProvider(Protocol):
    """Wraps and unwraps data keys. With an HSM or cloud KMS the key-encryption key never leaves the device."""
    key_id: str
    def wrap(self, data_key: bytes) -> bytes: ...
    def unwrap(self, wrapped: bytes) -> bytes: ...


class LocalKeyProvider:
    """Key-encryption key from the environment. Development and test only, or behind a sealed secret store."""
    key_id = "local"

    def __init__(self, key_b64: str):
        self._aes = AESGCM(base64.b64decode(key_b64))

    def wrap(self, data_key):
        nonce = os.urandom(12)
        return nonce + self._aes.encrypt(nonce, data_key, b"bp-kek")

    def unwrap(self, wrapped):
        return self._aes.decrypt(wrapped[:12], wrapped[12:], b"bp-kek")


_external: KeyProvider | None = None


def register_key_provider(provider: KeyProvider):
    """Called by the deployment's start-up module with a PKCS#11 or cloud KMS implementation."""
    global _external
    _external = provider


def key_provider() -> KeyProvider:
    if settings().kms_provider == "external":
        if _external is None:
            raise RuntimeError("BP_KMS_PROVIDER=external but no key provider was registered")
        return _external
    return LocalKeyProvider(settings().master_key)


def encrypt(plain: str | None, context: str) -> bytes | None:
    """AES-256-GCM with a fresh data key per value; `context` is authenticated so ciphertexts cannot be moved between fields."""
    if plain is None:
        return None
    data_key, nonce = os.urandom(32), os.urandom(12)
    wrapped = key_provider().wrap(data_key)
    return b"\x01" + struct.pack(">H", len(wrapped)) + wrapped + nonce + AESGCM(data_key).encrypt(nonce, plain.encode(), context.encode())


def decrypt(blob: bytes | None, context: str) -> str | None:
    if blob is None:
        return None
    blob = bytes(blob)
    n = struct.unpack(">H", blob[1:3])[0]
    wrapped, nonce, body = blob[3:3 + n], blob[3 + n:15 + n], blob[15 + n:]
    return AESGCM(key_provider().unwrap(wrapped)).decrypt(nonce, body, context.encode()).decode()


def blind_index(value: str) -> str:
    return hmac.new(base64.b64decode(settings().index_key), value.encode(), hashlib.sha256).hexdigest()


# Tests and synthetic data create many users; production keeps the library's recommended cost.
_hasher = PasswordHasher() if os.environ.get("BP_ENV") != "test" else PasswordHasher(time_cost=1, memory_cost=1024, parallelism=1)
_DUMMY = _hasher.hash("timing-equaliser")


def hash_password(password: str) -> str:
    if len(password) < 12 or not (re.search(r"[a-z]", password) and re.search(r"[A-Z]", password) and re.search(r"\d", password)):
        raise DomainError("WEAK_PASSWORD")
    return _hasher.hash(password)


def verify_password(stored: str | None, password: str) -> bool:
    try:
        ok = _hasher.verify(stored or _DUMMY, password)  # unknown users cost the same time as known ones
        return ok and stored is not None
    except (VerificationError, InvalidHashError):
        return False


def new_token() -> tuple[str, str]:
    token = secrets.token_urlsafe(32)
    return token, token_hash(token)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# ── TOTP (RFC 6238, SHA-1, 6 digits, 30 s) ──
def new_totp_secret() -> str:
    return base64.b32encode(os.urandom(20)).decode()


def totp_at(secret: str, step: int) -> str:
    mac = hmac.new(base64.b32decode(secret), struct.pack(">Q", step), hashlib.sha1).digest()
    offset = mac[-1] & 15
    return f"{(struct.unpack('>I', mac[offset:offset + 4])[0] & 0x7FFFFFFF) % 1_000_000:06d}"


def totp_match(secret: str, code: str, last_step: int | None) -> int | None:
    """Return the matching time step, or None. Steps at or before `last_step` are refused, so a code works once."""
    now = int(time.time()) // 30
    for step in (now, now - 1, now + 1):
        if (last_step is None or step > last_step) and hmac.compare_digest(totp_at(secret, step), code):
            return step
    return None
