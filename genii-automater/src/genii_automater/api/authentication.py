"""Who is calling: passwords, sign-in sessions, API keys, and the checks around them."""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import time
from collections import defaultdict, deque
from datetime import timedelta
from typing import Any

from fastapi import Request, WebSocket
from sqlalchemy import func, select

from ..core.errors import GeniiError, NotFound, PermissionDenied, ValidationFailed
from ..core.runtime import Runtime
from ..security.permissions import ROLE_SCOPES, Identity
from ..storage.models import ApiToken, Organisation, User, new_id, utcnow
from ..storage.repositories import Accounts

COOKIE = "genii_session"
MIN_PASSWORD = 12
_N, _R, _P = 2**15, 8, 1


class Unauthenticated(GeniiError):
    code = "unauthenticated"


class TooManyAttempts(GeniiError):
    code = "too_many_attempts"


def hash_password(password: str) -> str:
    if len(password) < MIN_PASSWORD:
        raise ValidationFailed(f"use a password of at least {MIN_PASSWORD} characters")
    salt = os.urandom(16)
    return f"scrypt${_N}${_R}${_P}${_b64(salt)}${_b64(_derive(password, salt, _N, _R, _P))}"


def check_password(password: str, stored: str | None) -> bool:
    """Takes as long for an unknown account as for a known one."""
    if not stored:
        _derive(password, b"0" * 16, _N, _R, _P)
        return False
    _, n, r, p, salt, digest = stored.split("$")
    return hmac.compare_digest(
        _derive(password, base64.b64decode(salt), int(n), int(r), int(p)), base64.b64decode(digest)
    )


def _derive(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, maxmem=2**27, dklen=32)


def _b64(value: bytes) -> str:
    return base64.b64encode(value).decode()


class Throttle:
    """Limits failed sign-ins per account and per address, in this process."""

    def __init__(self, limit: int = 8, window: float = 900.0) -> None:
        self.limit, self.window = limit, window
        self._failures: dict[str, deque[float]] = defaultdict(deque)

    def check(self, *keys: str) -> None:
        now = time.monotonic()
        for k in keys:
            q = self._failures[k]
            while q and now - q[0] > self.window:
                q.popleft()
            if len(q) >= self.limit:
                raise TooManyAttempts("too many failed attempts; try again in a few minutes")

    def failed(self, *keys: str) -> None:
        if len(self._failures) > 10_000:
            self._failures.clear()
        for k in keys:
            self._failures[k].append(time.monotonic())

    def succeeded(self, *keys: str) -> None:
        for k in keys:
            self._failures.pop(k, None)


class Authentication:
    def __init__(self, runtime: Runtime) -> None:
        self.rt = runtime
        self.accounts = Accounts(runtime.db)
        self.throttle = Throttle()
        #: Shown in the terminal of whoever starts the server, so that nobody else can claim a new installation.
        self.setup_code = secrets.token_urlsafe(18)

    # --- first use ---

    def setup_required(self) -> bool:
        with self.rt.db.session() as s:
            return not s.scalar(select(func.count()).select_from(User).where(User.password_hash.is_not(None)))

    def set_up(self, code: str, organisation: str, name: str, email: str, password: str, client: str) -> str:
        """Create the first administrator. Possible once, and only with the code from the server's terminal."""
        self.throttle.check(client)
        if not hmac.compare_digest(code.encode(), self.setup_code.encode()):
            self.throttle.failed(client)
            raise PermissionDenied("the setup code is not right; it is shown where the server was started")
        hashed = hash_password(password)
        if "@" not in email:
            raise ValidationFailed("enter an email address")
        with self.rt.db.session() as s:
            if s.scalar(select(func.count()).select_from(User).where(User.password_hash.is_not(None))):
                raise PermissionDenied("this installation is already set up")
            # The command line may have created a local operator already. That account becomes the administrator's.
            user = s.scalar(select(User).where(User.role == "admin").order_by(User.created_at).limit(1))
            if user is not None:
                user.email, user.name, user.password_hash = email.strip().lower(), name.strip(), hashed
                s.get_one(Organisation, user.org_id).name = organisation.strip() or "My organisation"
                ident = user.id
            else:
                ident = ""
        if not ident:
            org = self.accounts.create_org(organisation.strip() or "My organisation")
            ident = self.accounts.create_user(org, email, name.strip(), "admin", hashed).user_id
        return self._issue(ident, "sign-in", hours=self.rt.settings.session_hours)[1]

    # --- signing in ---

    def sign_in(self, email: str, password: str, client: str) -> str:
        email = email.strip().lower()
        self.throttle.check(client, email)
        with self.rt.db.session() as s:
            user = s.scalar(select(User).where(User.email == email))
        if not check_password(password, user.password_hash if user else None) or user is None or user.disabled:
            self.throttle.failed(client, email)
            if user:
                self.rt.audit.record(user.org_id, user.id, "account.sign_in_failed", client=client)
            raise Unauthenticated("the email address or password is not right")
        self.throttle.succeeded(email)
        self.rt.audit.record(user.org_id, user.id, "account.signed_in", client=client)
        return self._issue(user.id, "sign-in", hours=self.rt.settings.session_hours)[1]

    def change_password(self, identity: Identity, current: str, new: str) -> None:
        user = self.accounts.user(identity.org_id, identity.user_id)
        self.throttle.check(user.email)
        if user.password_hash and not check_password(current, user.password_hash):
            self.throttle.failed(user.email)
            raise PermissionDenied("the current password is not right")
        self.set_password(identity.org_id, identity.user_id, new, actor=identity.user_id)

    def set_password(self, org_id: str, user_id: str, password: str, *, actor: str) -> None:
        """Also ends every session of the account."""
        hashed = hash_password(password)
        self.accounts.user(org_id, user_id)
        with self.rt.db.session() as s:
            s.get_one(User, user_id).password_hash = hashed
            for t in s.scalars(select(ApiToken).where(ApiToken.user_id == user_id, ApiToken.label == "sign-in")):
                t.revoked = True
            self.rt.audit.record(org_id, actor, "account.password_changed", session=s, user_id=user_id)

    # --- tokens ---

    def _issue(
        self, user_id: str, label: str, *, hours: float | None, scopes: list[str] | None = None
    ) -> tuple[str, str]:
        token = f"gna_{secrets.token_urlsafe(32)}"
        with self.rt.db.session() as s:
            row = ApiToken(
                id=new_id("key"), user_id=user_id, label=label, token_hash=_digest(token), scopes=scopes,
                expires_at=utcnow() + timedelta(hours=hours) if hours else None,
            )  # fmt: skip
            s.add(row)
            return row.id, token

    def create_key(self, identity: Identity, label: str, scopes: list[str] | None, days: int | None) -> dict[str, Any]:
        """An API key for the caller. It can hold fewer permissions than its owner, never more."""
        if not label.strip() or label.strip() == "sign-in":
            raise ValidationFailed("give the key a name")
        held = {str(s) for s in identity.scopes}
        if extra := set(scopes or []) - held:
            raise PermissionDenied(f"you do not hold: {', '.join(sorted(extra))}")
        narrowed = (
            scopes if scopes is not None else (sorted(held) if identity.scopes != ROLE_SCOPES[identity.role] else None)
        )
        ident, token = self._issue(identity.user_id, label.strip(), hours=days * 24 if days else None, scopes=narrowed)
        self.rt.audit.record(
            identity.org_id, identity.user_id, "key.created", key_id=ident, name=label, scopes=narrowed, days=days
        )
        return {"id": ident, "label": label.strip(), "token": token, "scopes": narrowed}

    def keys(self, identity: Identity) -> list[dict[str, Any]]:
        with self.rt.db.session() as s:
            rows = s.scalars(select(ApiToken).where(ApiToken.user_id == identity.user_id, ApiToken.label != "sign-in", ApiToken.revoked.is_(False)).order_by(ApiToken.created_at.desc()))  # fmt: skip
            return [
                {
                    "id": r.id,
                    "label": r.label,
                    "scopes": r.scopes,
                    "created_at": r.created_at.isoformat(),
                    "expires_at": r.expires_at.isoformat() if r.expires_at else None,
                }
                for r in rows
            ]

    def revoke_key(self, identity: Identity, key_id: str) -> None:
        with self.rt.db.session() as s:
            row = s.scalar(select(ApiToken).where(ApiToken.id == key_id, ApiToken.user_id == identity.user_id))
            if row is None:
                raise NotFound("no such key")
            row.revoked = True
            self.rt.audit.record(identity.org_id, identity.user_id, "key.revoked", session=s, key_id=key_id)

    def sign_out(self, token: str) -> None:
        with self.rt.db.session() as s:
            if row := s.scalar(select(ApiToken).where(ApiToken.token_hash == _digest(token))):
                row.revoked = True

    def identify(self, token: str) -> Identity:
        with self.rt.db.session() as s:
            found = s.execute(select(ApiToken, User).join(User, User.id == ApiToken.user_id).where(ApiToken.token_hash == _digest(token))).first()  # fmt: skip
        if found is None:
            raise Unauthenticated("sign in to continue")
        row, user = found
        if row.revoked or user.disabled or (row.expires_at and row.expires_at < utcnow()):
            raise Unauthenticated("this session has ended; sign in again")
        return Identity.for_role(user.id, user.org_id, user.role, user.name, user.email, limit=row.scopes)


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def token_from(conn: Request | WebSocket) -> tuple[str, bool]:
    """The caller's token and whether it came from the browser's cookie."""
    scheme, _, value = conn.headers.get("authorization", "").partition(" ")
    if scheme.lower() == "bearer" and value:
        return value.strip(), False
    return conn.cookies.get(COOKIE, ""), True


def current_identity(request: Request) -> Identity:
    """FastAPI dependency. Every endpoint but health, sign-in and webhooks depends on it."""
    token, cookie = token_from(request)
    if not token:
        raise Unauthenticated("sign in to continue")
    # Another site can make a browser send a form with cookies, but not with a header of its own.
    if cookie and request.method not in ("GET", "HEAD") and not request.headers.get("x-genii"):
        raise PermissionDenied("this request did not come from the control centre")
    identity: Identity = request.app.state.auth.identify(token)
    return identity


def same_origin(socket: WebSocket) -> bool:
    """Browsers let any page open a socket with cookies, so a cookie only counts from our own pages."""
    origin = socket.headers.get("origin", "")
    allowed = {f"{s}://{socket.headers.get('host', '')}" for s in ("http", "https")}
    return origin in allowed | set(socket.app.state.rt.settings.cors_origins)
