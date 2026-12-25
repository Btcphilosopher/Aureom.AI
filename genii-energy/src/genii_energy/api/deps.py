"""Who is asking, for which organisation, and what they may do."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import timedelta
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from genii_energy.config import Settings
from genii_energy.db import tables as t
from genii_energy.db.base import Database, now
from genii_energy.db.repository import Repository
from genii_energy.jobs.runner import Runner
from genii_energy.security.crypto import token_hash
from genii_energy.security.roles import allowed

COOKIE = "genii_energy_session"


@dataclass
class Principal:
    user: t.User
    organisation: t.Organisation
    role: str
    sign_in: t.SignIn


def refuse(status: int, code: str, text: str) -> HTTPException:
    return HTTPException(status, {"code": code, "message": text})


def database(request: Request) -> Database:
    return request.app.state.db


def configuration(request: Request) -> Settings:
    return request.app.state.settings


def session(db: Annotated[Database, Depends(database)]) -> Iterator[Session]:
    """One transaction per request. It commits before the answer goes out, and rolls back on any error."""
    with db.session() as s:
        yield s


Db = Annotated[Session, Depends(session, scope="function")]
Store = Annotated[Database, Depends(database)]


def token_of(request: Request) -> str | None:
    header = request.headers.get("authorization", "")
    return header[7:].strip() if header.lower().startswith("bearer ") else request.cookies.get(COOKIE)


def look_up(s: Session, token: str | None) -> Principal | None:
    if not token:
        return None
    row = s.execute(
        select(t.SignIn, t.User, t.Organisation, t.Membership)
        .join(t.User, t.User.id == t.SignIn.user_id)
        .join(t.Organisation, t.Organisation.id == t.SignIn.organisation_id)
        .join(t.Membership, (t.Membership.user_id == t.User.id) & (t.Membership.organisation_id == t.Organisation.id))
        .where(t.SignIn.token_hash == token_hash(token), t.SignIn.expires_at > now(), t.User.active)
    ).first()
    return Principal(row[1], row[2], row[3].role, row[0]) if row else None


def signed_in(request: Request, s: Db) -> Principal:
    """A valid session, even if a second factor or a new password is still missing."""
    p = look_up(s, token_of(request))
    if p is None:
        raise refuse(401, "sign_in", "Sign in first")
    return p


def hurdle(p: Principal) -> tuple[int, str, str] | None:
    """What stands between a valid session and the data."""
    if p.user.totp_confirmed and not p.sign_in.mfa_passed:
        return 401, "mfa", "Enter the code of your authenticator app"
    if p.user.must_change_password:
        return 403, "change_password", "Choose a new password first"
    if p.organisation.require_mfa and not p.user.totp_confirmed:
        return 403, "mfa_setup", "This organisation requires a second factor. Set it up first"
    return None


def principal(p: Annotated[Principal, Depends(signed_in)]) -> Principal:
    if problem := hurdle(p):
        raise refuse(*problem)
    return p


SignedIn = Annotated[Principal, Depends(signed_in)]
Who = Annotated[Principal, Depends(principal)]


def may(permission: str) -> Callable[..., Repository]:
    """The repository of the caller's organisation, if their role has the permission."""

    def dependency(p: Who, s: Db) -> Repository:
        if not allowed(p.role, permission):
            raise refuse(403, "role", f"Your role ({p.role}) does not allow this")
        return Repository(s, p.organisation.id, p.user.id, p.user.name)

    return dependency


Reader = Annotated[Repository, Depends(may("read"))]
Editor = Annotated[Repository, Depends(may("edit_model"))]
Runs = Annotated[Repository, Depends(may("run_study"))]
Records = Annotated[Repository, Depends(may("write_records"))]
Importer = Annotated[Repository, Depends(may("import_data"))]
Reviewer = Annotated[Repository, Depends(may("review"))]
Talker = Annotated[Repository, Depends(may("converse"))]


def runner(request: Request) -> Runner:
    return request.app.state.runner


Work = Annotated[Runner, Depends(runner)]
Config = Annotated[Settings, Depends(configuration)]


class Throttle:
    """At most `limit` attempts in `window` seconds for one key, in this process."""

    def __init__(self, limit: int, window: float) -> None:
        self.limit, self.window = limit, window
        self._seen: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def check(self, key: str) -> None:
        at = time.monotonic()
        with self._lock:
            recent = [x for x in self._seen.get(key, []) if at - x < self.window]
            if len(recent) >= self.limit:
                raise refuse(429, "slow_down", "Too many attempts. Wait a minute and try again")
            self._seen[key] = [*recent, at]
            if len(self._seen) > 10_000:
                self._seen = {k: v for k, v in self._seen.items() if v and at - v[-1] < self.window}


def until(hours: float) -> Any:
    return now() + timedelta(hours=hours)
