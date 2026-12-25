"""Passwords (scrypt), session tokens, one-time codes (RFC 6238) and encryption of stored credentials."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote

from cryptography.fernet import Fernet, InvalidToken

SCRYPT = {"n": 2**15, "r": 8, "p": 1, "maxmem": 64 * 1024 * 1024}
MIN_PASSWORD = 12


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, dklen=32, **SCRYPT)
    return "$".join(("scrypt", str(SCRYPT["n"]), str(SCRYPT["r"]), str(SCRYPT["p"]), base64.b64encode(salt).decode(), base64.b64encode(digest).decode()))


def check_password(password: str, stored: str | None) -> bool:
    """Constant work whether or not the account exists."""
    if not stored:
        hashlib.scrypt(password.encode(), salt=b"\0" * 16, dklen=32, **SCRYPT)
        return False
    _, n, r, p, salt, digest = stored.split("$")
    made = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p), dklen=32, maxmem=SCRYPT["maxmem"])
    return hmac.compare_digest(made, base64.b64decode(digest))


def password_problem(password: str, email: str = "") -> str | None:
    if len(password) < MIN_PASSWORD:
        return f"The password needs at least {MIN_PASSWORD} characters"
    if len(set(password)) < 5:
        return "The password repeats too few characters"
    if email and email.split("@")[0].lower() in password.lower():
        return "The password must not contain the e-mail name"
    return None


def new_token() -> tuple[str, str]:
    """A session token and what is stored of it."""
    token = secrets.token_urlsafe(32)
    return token, token_hash(token)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# --- One-time codes ---


def totp_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode()


def hotp(secret: bytes, counter: int, digits: int = 6, algorithm: str = "sha1") -> str:
    mac = hmac.new(secret, struct.pack(">Q", counter), algorithm).digest()
    at = mac[-1] & 0x0F
    return str((struct.unpack(">I", mac[at : at + 4])[0] & 0x7FFFFFFF) % 10**digits).zfill(digits)


def check_totp(secret: str, code: str, last_step: int | None, now: float | None = None) -> int | None:
    """The time step a code belongs to, or None. A step already used is refused, so a code works once."""
    step = int((time.time() if now is None else now) // 30)
    key = base64.b32decode(secret)
    for candidate in (step, step - 1, step + 1):
        if last_step is not None and candidate <= last_step:
            continue
        if hmac.compare_digest(hotp(key, candidate), code.strip().replace(" ", "")):
            return candidate
    return None


def totp_uri(secret: str, account: str) -> str:
    return f"otpauth://totp/{quote('GENII Energy')}:{quote(account)}?secret={secret}&issuer={quote('GENII Energy')}"


# --- Stored credentials ---


class Vault:
    def __init__(self, key: bytes) -> None:
        self._fernet = Fernet(key)

    def seal(self, text: str) -> str:
        return self._fernet.encrypt(text.encode()).decode()

    def open(self, sealed: str) -> str:
        try:
            return self._fernet.decrypt(sealed.encode()).decode()
        except InvalidToken:
            raise RuntimeError("A stored credential cannot be read with this encryption key") from None
