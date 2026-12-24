import datetime as dt
import hashlib
import hmac
import secrets
import uuid

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from cryptography.fernet import Fernet

from backend.core.config import settings

_hasher = PasswordHasher()
# Verified when the account does not exist, so response time does not reveal registered e-mails.
_DUMMY_HASH = _hasher.hash(secrets.token_hex(16))


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, hashed: str | None) -> bool:
    try:
        return _hasher.verify(hashed or _DUMMY_HASH, password) and hashed is not None
    except (VerificationError, InvalidHashError):
        return False


def create_access_token(user_id: uuid.UUID, company_id: uuid.UUID) -> str:
    issued = dt.datetime.now(dt.UTC)
    claims = {
        "sub": str(user_id),
        "cid": str(company_id),
        "iat": issued,
        "typ": "access",
        "exp": issued + dt.timedelta(minutes=settings().access_token_minutes),
    }
    return jwt.encode(claims, settings().secret_key, algorithm="HS256")


def decode_access_token(token: str) -> tuple[uuid.UUID, uuid.UUID]:
    claims = jwt.decode(token, settings().secret_key, algorithms=["HS256"], options={"require": ["exp", "sub", "cid"]})
    if claims.get("typ") != "access":
        raise jwt.InvalidTokenError("wrong token type")
    return uuid.UUID(claims["sub"]), uuid.UUID(claims["cid"])


def new_opaque_token() -> tuple[str, str]:
    token = secrets.token_urlsafe(48)
    return token, digest(token)


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def encrypt(data: bytes) -> bytes:
    return Fernet(settings().encryption_key).encrypt(data)


def decrypt(data: bytes) -> bytes:
    return Fernet(settings().encryption_key).decrypt(data)


def valid_signature(secret: str, body: bytes, signature: str) -> bool:
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


# No 0/O/1/I/L: references are read out over the phone.
_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"


def reference(prefix: str, length: int = 8) -> str:
    """Random rather than sequential, so public tracking references cannot be enumerated."""
    return f"PF-{prefix}-" + "".join(secrets.choice(_ALPHABET) for _ in range(length))
