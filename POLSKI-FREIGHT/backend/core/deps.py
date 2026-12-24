"""Request-scoped identity, authorisation and helpers shared by every router."""

import dataclasses
import uuid
from typing import Annotated, Any

import jwt
from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.core.db import get_db
from backend.core.errors import ApiError, language
from backend.core.models import AuditLog, Company, CompanyAccount, Notification, User, Verification
from backend.core.security import decode_access_token

Db = Annotated[Session, Depends(get_db)]
Lang = Annotated[str, Depends(language)]


@dataclasses.dataclass
class Principal:
    user: User
    company: Company
    role: str
    permissions: frozenset[str]
    ip: str | None = None

    def can(self, permission: str) -> bool:
        return permission in self.permissions

    @property
    def is_admin(self) -> bool:
        return "platform:admin" in self.permissions


def load_principal(db: Session, token: str) -> Principal:
    try:
        user_id, company_id = decode_access_token(token)
    except (jwt.InvalidTokenError, ValueError):
        raise ApiError(401, "session_expired") from None
    # Membership and role are read on every request, so revoking access takes effect at once.
    account = db.scalar(
        select(CompanyAccount).where(CompanyAccount.user_id == user_id, CompanyAccount.company_id == company_id)
    )
    if account is None or not account.user.is_active:
        raise ApiError(401, "session_expired")
    if account.company.verification == Verification.suspended:
        raise ApiError(403, "forbidden", "company_suspended")
    return Principal(
        account.user, account.company, account.role.code, frozenset(p.code for p in account.role.permissions)
    )


def current(request: Request, db: Db) -> Principal:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise ApiError(401, "not_authenticated")
    principal = load_principal(db, token)
    principal.ip = request.client.host if request.client else None
    return principal


Me = Annotated[Principal, Depends(current)]


def require(*permissions: str, verified: bool = False):
    """Dependency that admits a principal holding any of the given permissions."""

    def check(me: Me) -> Principal:
        if not me.permissions.intersection(permissions):
            raise ApiError(403, "forbidden")
        if verified and me.company.verification != Verification.verified:
            raise ApiError(403, "company_not_verified")
        return me

    return Depends(check)


def audit(db: Session, me: Principal | None, action: str, entity: str, entity_id: uuid.UUID | str, **data: Any) -> None:
    db.add(
        AuditLog(
            user_id=me.user.id if me else None,
            company_id=me.company.id if me else None,
            action=action,
            entity=entity,
            entity_id=str(entity_id),
            ip=me.ip if me else None,
            data={k: v if isinstance(v, int | float | bool | list | dict | None) else str(v) for k, v in data.items()},
        )
    )


def notify(db: Session, company_id: uuid.UUID, code: str, **data: Any) -> None:
    """Queued in the same transaction; the notification engine delivers after commit."""
    db.add(Notification(company_id=company_id, code=code, data={k: str(v) for k, v in data.items()}))
