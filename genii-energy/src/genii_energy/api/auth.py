"""Signing in and out, second factor, first set-up."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import delete, func, select

from genii_energy.api.deps import (
    COOKIE,
    Config,
    Db,
    Principal,
    SignedIn,
    Store,
    Throttle,
    hurdle,
    look_up,
    refuse,
    token_of,
    until,
)
from genii_energy.config import Settings
from genii_energy.db import tables as t
from genii_energy.db.base import Database, now
from genii_energy.db.repository import Repository
from genii_energy.security import crypto
from genii_energy.security.roles import PERMISSIONS, allowed

router = APIRouter(prefix="/auth", tags=["Sign-in"])
ATTEMPTS = Throttle(20, 60)
LOCK_AFTER, LOCK_MINUTES = 6, 15


class Setup(BaseModel):
    organisation: str = Field(min_length=1, max_length=120)
    name: str = Field(min_length=1, max_length=120)
    email: EmailStr
    password: str = Field(max_length=200)


class Login(BaseModel):
    email: EmailStr
    password: str = Field(max_length=200)
    code: str = ""
    token: bool = False
    """Give the session as a bearer token, for scripts, instead of a cookie."""


class Code(BaseModel):
    code: str = Field(min_length=6, max_length=8)


class NewPassword(BaseModel):
    current: str = Field(max_length=200)
    new: str = Field(max_length=200)


class Switch(BaseModel):
    organisation_id: str


def someone(s: Any) -> bool:
    return bool(s.scalar(select(func.count()).select_from(t.User)))


def create_owner(s: Any, given: Setup) -> tuple[t.User, t.Organisation]:
    """The first organisation and its administrator."""
    if problem := crypto.password_problem(given.password, given.email):
        raise refuse(422, "password", problem)
    user = t.User(email=given.email.lower(), name=given.name, password_hash=crypto.hash_password(given.password))
    organisation = t.Organisation(name=given.organisation)
    s.add_all([user, organisation])
    s.flush()
    s.add(t.Membership(organisation_id=organisation.id, user_id=user.id, role="admin"))
    s.flush()
    Repository(s, organisation.id, user.id, user.name).audit("organisation.create", "organisation", organisation.id, name=organisation.name)
    return user, organisation


def begin(s: Any, response: Response, config: Settings, user: t.User, organisation_id: str, mfa: bool, as_token: bool = False) -> str | None:
    token, stored = crypto.new_token()
    s.execute(delete(t.SignIn).where(t.SignIn.expires_at < now()))
    s.add(t.SignIn(token_hash=stored, user_id=user.id, organisation_id=organisation_id, expires_at=until(config.session_hours), mfa_passed=mfa))
    s.flush()
    if as_token:
        return token
    response.set_cookie(COOKIE, token, max_age=config.session_hours * 3600, httponly=True, secure=config.cookies_secure, samesite="strict", path="/")
    return None


def describe(s: Any, p: Principal) -> dict[str, Any]:
    problem = hurdle(p)
    others = s.execute(select(t.Organisation, t.Membership.role).join(t.Membership, t.Membership.organisation_id == t.Organisation.id).where(t.Membership.user_id == p.user.id).order_by(t.Organisation.name)).all()
    return {
        "user": {"id": p.user.id, "name": p.user.name, "email": p.user.email, "mfa": p.user.totp_confirmed},
        "organisation": {"id": p.organisation.id, "name": p.organisation.name, "require_mfa": p.organisation.require_mfa, "require_second_person": p.organisation.require_second_person},
        "organisations": [{"id": o.id, "name": o.name, "role": role} for o, role in others],
        "role": p.role, "permissions": [k for k in PERMISSIONS if allowed(p.role, k)], "next": problem[1] if problem else None,
    }  # fmt: skip


@router.get("/status")
def status(request: Request, s: Db, config: Config) -> dict[str, Any]:
    """Whether anybody has set up this installation, and who is signed in."""
    p = look_up(s, token_of(request))
    return {"needs_setup": not someone(s), "setup_here": config.env == "local", "me": describe(s, p) if p else None}


@router.post("/setup")
def setup(given: Setup, response: Response, s: Db, config: Config) -> dict[str, Any]:
    """Create the first administrator. Only an empty local installation allows it; elsewhere use the command line."""
    if config.env != "local":
        raise refuse(403, "setup", "Create the first administrator on the server: genii-energy setup")
    if someone(s):
        raise refuse(409, "setup", "This installation is already set up")
    user, organisation = create_owner(s, given)
    begin(s, response, config, user, organisation.id, False)
    return {"ok": True}


@router.post("/login")
def login(given: Login, request: Request, response: Response, s: Db, db: Store, config: Config) -> dict[str, Any]:
    """Sign in with e-mail and password. `next` says whether a second factor is still needed."""
    ATTEMPTS.check(request.client.host if request.client else "?")
    user = s.scalar(select(t.User).where(t.User.email == given.email.lower()))
    wrong = refuse(401, "credentials", "E-mail or password is wrong")
    if user and user.locked_until and user.locked_until > now():
        raise refuse(429, "locked", "Too many wrong passwords. Try again in a quarter of an hour")
    if not crypto.check_password(given.password, user.password_hash if user else None) or user is None or not user.active:
        if user:
            _failed(db, user.id)
        raise wrong
    member = s.scalar(select(t.Membership).where(t.Membership.user_id == user.id).order_by(t.Membership.created_at))
    if member is None:
        raise refuse(403, "membership", "This account belongs to no organisation")
    passed = False
    if user.totp_confirmed and given.code:
        passed = _use_code(db, user, given.code, config)
    user.failed_logins, user.locked_until = 0, None
    token = begin(s, response, config, user, member.organisation_id, passed, given.token)
    Repository(s, member.organisation_id, user.id, user.name).audit("sign_in", "user", user.id, second_factor=passed)
    return {"ok": True, "next": "mfa" if user.totp_confirmed and not passed else None, "token": token}


def _failed(db: Database, user_id: str) -> None:
    """Count a wrong attempt in its own transaction, because the request itself is refused and rolled back."""
    with db.session() as s:
        user = s.get_one(t.User, user_id)
        user.failed_logins += 1
        if user.failed_logins >= LOCK_AFTER:
            user.failed_logins, user.locked_until = 0, now() + timedelta(minutes=LOCK_MINUTES)
            for organisation_id in list(s.scalars(select(t.Membership.organisation_id).where(t.Membership.user_id == user.id))):
                Repository(s, organisation_id, user.id, user.name).audit("account.locked", "user", user.id)


def _use_code(db: Database, user: t.User, code: str, config: Settings) -> bool:
    secret = crypto.Vault(config.key()).open(user.totp_secret or "")
    step = crypto.check_totp(secret, code, user.totp_last_step)
    if step is None:
        _failed(db, user.id)
        raise refuse(401, "mfa", "This code is wrong or was already used")
    user.totp_last_step = step
    return True


@router.post("/mfa")
def second_factor(given: Code, request: Request, p: SignedIn, db: Store, config: Config) -> dict[str, Any]:
    """Complete a sign-in with a code from the authenticator app."""
    ATTEMPTS.check(request.client.host if request.client else "?")
    if p.user.locked_until and p.user.locked_until > now():
        raise refuse(429, "locked", "Too many wrong codes. Try again in a quarter of an hour")
    if not p.user.totp_confirmed:
        raise refuse(409, "mfa_setup", "No second factor is set up")
    p.sign_in.mfa_passed = _use_code(db, p.user, given.code, config)
    return {"ok": True}


@router.post("/mfa/setup")
def mfa_setup(p: SignedIn, config: Config) -> dict[str, Any]:
    """A new secret. It counts only after a code of it has been entered."""
    if p.user.totp_confirmed:
        raise refuse(409, "mfa", "A second factor is already set up. An administrator can reset it")
    secret = crypto.totp_secret()
    p.user.totp_secret = crypto.Vault(config.key()).seal(secret)
    return {"secret": secret, "uri": crypto.totp_uri(secret, p.user.email)}


@router.post("/mfa/confirm")
def mfa_confirm(given: Code, p: SignedIn, s: Db, db: Store, config: Config) -> dict[str, Any]:
    """Switch the second factor on with a first code."""
    if not p.user.totp_secret or p.user.totp_confirmed:
        raise refuse(409, "mfa_setup", "Start the set-up first")
    _use_code(db, p.user, given.code, config)
    p.user.totp_confirmed = p.sign_in.mfa_passed = True
    Repository(s, p.organisation.id, p.user.id, p.user.name).audit("mfa.enable", "user", p.user.id)
    return {"ok": True}


@router.post("/password")
def password(given: NewPassword, request: Request, p: SignedIn, s: Db) -> dict[str, Any]:
    """Choose a new password. Other sign-ins of the person end."""
    ATTEMPTS.check(request.client.host if request.client else "?")
    if p.user.totp_confirmed and not p.sign_in.mfa_passed:
        raise refuse(401, "mfa", "Enter the code of your authenticator app")
    if not crypto.check_password(given.current, p.user.password_hash):
        raise refuse(403, "credentials", "The current password is wrong")
    if problem := crypto.password_problem(given.new, p.user.email):
        raise refuse(422, "password", problem)
    if given.new == given.current:
        raise refuse(422, "password", "The new password is the old one")
    p.user.password_hash, p.user.must_change_password = crypto.hash_password(given.new), False
    s.execute(delete(t.SignIn).where(t.SignIn.user_id == p.user.id, t.SignIn.id != p.sign_in.id))
    Repository(s, p.organisation.id, p.user.id, p.user.name).audit("password.change", "user", p.user.id)
    return {"ok": True}


@router.post("/organisation")
def switch(given: Switch, p: SignedIn, s: Db) -> dict[str, Any]:
    """Work for another organisation the user belongs to."""
    if not s.scalar(select(t.Membership).where(t.Membership.user_id == p.user.id, t.Membership.organisation_id == given.organisation_id)):
        raise refuse(404, "organisation", "There is no such organisation")
    p.sign_in.organisation_id = given.organisation_id
    return {"ok": True}


@router.post("/logout")
def logout(request: Request, response: Response, s: Db) -> dict[str, Any]:
    """End this sign-in."""
    if token := token_of(request):
        s.execute(delete(t.SignIn).where(t.SignIn.token_hash == crypto.token_hash(token)))
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}
