import datetime as dt
import time
import uuid
from typing import Annotated, Literal

import pyotp
from fastapi import APIRouter, Request
from pydantic import EmailStr, Field, StringConstraints
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from backend.core.config import settings
from backend.core.db import now
from backend.core.deps import Db, Me, Principal, audit
from backend.core.errors import ApiError
from backend.core.events import rate_limit
from backend.core.models import Carrier, Company, CompanyAccount, CompanyKind, Driver, RefreshToken, Role, Shipper, User
from backend.core.permissions import OWNER_ROLE, sync_roles
from backend.core.schemas import Currency, In, Out
from backend.core.security import (
    create_access_token,
    decrypt,
    digest,
    encrypt,
    hash_password,
    new_opaque_token,
    verify_password,
)

router = APIRouter(prefix="/auth", tags=["authentication"])
Password = Annotated[str, StringConstraints(min_length=12, max_length=128, strip_whitespace=False)]
CountryCode = Annotated[str, StringConstraints(pattern=r"^[A-Z]{2}$")]


class CarrierDetails(In):
    licence_no: str = Field(min_length=3, max_length=64)
    licence_valid_until: dt.date
    insurance_policy_no: str = Field(min_length=3, max_length=64)
    insurance_amount: float = Field(gt=0)
    insurance_currency: Currency = "EUR"
    insurance_valid_until: dt.date


class Registration(In):
    email: EmailStr
    password: Password
    full_name: str = Field(min_length=2, max_length=160)
    locale: Literal["pl", "en"] = "pl"
    company_name: str = Field(min_length=2, max_length=200)
    company_kind: Literal["shipper", "carrier", "forwarder", "warehouse", "port", "rail_operator"]
    country: CountryCode = "PL"
    city: str = Field(min_length=1, max_length=120)
    vat_id: str = Field(min_length=4, max_length=32)
    registration_no: str | None = Field(None, max_length=64)
    currency: Currency = "PLN"
    carrier: CarrierDetails | None = None


class Login(In):
    email: EmailStr
    password: str = Field(max_length=128)
    mfa_code: str | None = Field(None, max_length=8)
    company_id: uuid.UUID | None = None


class Membership(Out):
    company_id: uuid.UUID
    company_name: str
    kind: str
    role: str


class Session_(Out):
    access_token: str
    refresh_token: str
    expires_in: int


class Profile(Out):
    user_id: uuid.UUID
    email: str
    full_name: str
    locale: str
    mfa_enabled: bool
    company_id: uuid.UUID
    company_name: str
    company_kind: str
    company_verification: str
    company_currency: str
    company_is_synthetic: bool
    role: str
    permissions: list[str]
    memberships: list[Membership]


def _issue(db: Session, user_id: uuid.UUID, company_id: uuid.UUID, family: uuid.UUID | None = None) -> Session_:
    token, hashed = new_opaque_token()
    db.add(
        RefreshToken(
            user_id=user_id,
            company_id=company_id,
            token_hash=hashed,
            family_id=family or uuid.uuid4(),
            expires_at=now() + dt.timedelta(days=settings().refresh_token_days),
        )
    )
    return Session_(
        access_token=create_access_token(user_id, company_id),
        refresh_token=token,
        expires_in=settings().access_token_minutes * 60,
    )


def _check_totp(user: User, code: str) -> None:
    totp = pyotp.TOTP(decrypt(user.mfa_secret).decode())
    current_step = int(time.time()) // 30
    for step in (current_step - 1, current_step, current_step + 1):
        if step > (user.mfa_last_step or 0) and pyotp.utils.strings_equal(totp.at(step * 30), code):
            user.mfa_last_step = step
            return
    raise ApiError(401, "mfa_invalid")


@router.post("/register", status_code=201)
def register(body: Registration, request: Request, db: Db) -> Session_:
    rate_limit(f"register:{request.client.host}", 20, 3600)
    email = body.email.lower()
    if db.scalar(select(User.id).where(User.email == email)):
        raise ApiError(409, "email_taken")
    kind = CompanyKind(body.company_kind)
    hauls = kind in (CompanyKind.carrier, CompanyKind.forwarder, CompanyKind.rail_operator)
    if hauls and body.carrier is None:
        raise ApiError(422, "validation_error", "carrier")
    user = User(email=email, full_name=body.full_name, password_hash=hash_password(body.password), locale=body.locale)
    company = Company(
        legal_name=body.company_name,
        kind=kind,
        country=body.country,
        city=body.city,
        vat_id=body.vat_id.replace(" ", "").upper(),
        registration_no=body.registration_no,
        currency=body.currency,
    )
    db.add_all([user, company])
    role = db.scalar(select(Role).where(Role.code == OWNER_ROLE[kind])) or sync_roles(db)[OWNER_ROLE[kind]]
    db.flush()
    db.add(CompanyAccount(user_id=user.id, company_id=company.id, role_id=role.id))
    if hauls:
        db.add(Carrier(company_id=company.id, **body.carrier.model_dump()))
    if kind in (CompanyKind.shipper, CompanyKind.forwarder):
        db.add(Shipper(company_id=company.id))
    db.flush()
    me = Principal(user, company, role.code, frozenset(), request.client.host)
    audit(db, me, "company.registered", "company", company.id, kind=kind)
    return _issue(db, user.id, company.id)


@router.post("/login")
def login(body: Login, request: Request, db: Db) -> Session_:
    email = body.email.lower()
    limit = settings().login_attempts_per_15min
    rate_limit(f"login:{email}", limit, 900)
    rate_limit(f"login-ip:{request.client.host}", limit * 10, 900)
    user = db.scalar(select(User).where(User.email == email))
    if not verify_password(body.password, user.password_hash if user else None) or not user.is_active:
        raise ApiError(401, "invalid_credentials")
    if user.mfa_enabled:
        if not body.mfa_code:
            raise ApiError(401, "mfa_required")
        _check_totp(user, body.mfa_code)
    accounts = db.scalars(
        select(CompanyAccount).where(CompanyAccount.user_id == user.id).order_by(CompanyAccount.created_at)
    ).all()
    account = next((a for a in accounts if body.company_id in (None, a.company_id)), None)
    if account is None:
        raise ApiError(403, "forbidden")
    audit(
        db,
        Principal(user, account.company, account.role.code, frozenset(), request.client.host),
        "auth.login",
        "user",
        user.id,
        mfa=user.mfa_enabled,
    )
    return _issue(db, user.id, account.company_id)


class RefreshIn(In):
    refresh_token: str = Field(max_length=200)
    # Switches to another company the user belongs to.
    company_id: uuid.UUID | None = None


@router.post("/refresh")
def refresh(body: RefreshIn, db: Db) -> Session_:
    row = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == digest(body.refresh_token)).with_for_update())
    if row is None or row.expires_at < now():
        raise ApiError(401, "session_expired")
    if row.revoked_at is not None:
        # A spent token came back: someone holds a copy, so every descendant is revoked.
        db.execute(
            update(RefreshToken)
            .where(RefreshToken.family_id == row.family_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=now())
        )
        db.commit()
        raise ApiError(401, "session_expired")
    company_id = body.company_id or row.company_id
    member = db.scalar(
        select(CompanyAccount.id)
        .join(User)
        .where(CompanyAccount.user_id == row.user_id, CompanyAccount.company_id == company_id, User.is_active)
    )
    if member is None:
        raise ApiError(401, "session_expired")
    row.revoked_at = now()
    return _issue(db, row.user_id, company_id, row.family_id)


@router.post("/logout", status_code=204)
def logout(body: RefreshIn, db: Db) -> None:
    family = (
        select(RefreshToken.family_id).where(RefreshToken.token_hash == digest(body.refresh_token)).scalar_subquery()
    )
    db.execute(
        update(RefreshToken)
        .where(RefreshToken.family_id == family, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now())
    )


@router.get("/me")
def me_(me: Me, db: Db) -> Profile:
    accounts = db.scalars(select(CompanyAccount).where(CompanyAccount.user_id == me.user.id)).all()
    return Profile(
        user_id=me.user.id,
        email=me.user.email,
        full_name=me.user.full_name,
        locale=me.user.locale,
        mfa_enabled=me.user.mfa_enabled,
        company_id=me.company.id,
        company_name=me.company.legal_name,
        company_kind=me.company.kind,
        company_verification=me.company.verification,
        company_currency=me.company.currency,
        company_is_synthetic=me.company.is_synthetic,
        role=me.role,
        permissions=sorted(me.permissions),
        memberships=[
            Membership(
                company_id=a.company_id, company_name=a.company.legal_name, kind=a.company.kind, role=a.role.code
            )
            for a in accounts
        ],
    )


class LocaleIn(In):
    locale: Literal["pl", "en"]


@router.put("/me/locale", status_code=204)
def set_locale(body: LocaleIn, me: Me) -> None:
    me.user.locale = body.locale


class MfaSetup(Out):
    secret: str
    otpauth_uri: str


class Code(In):
    code: str = Field(min_length=6, max_length=8)


@router.post("/mfa/setup")
def mfa_setup(me: Me) -> MfaSetup:
    if me.user.mfa_enabled:
        raise ApiError(409, "mfa_already_enabled")
    secret = pyotp.random_base32()
    me.user.mfa_secret = encrypt(secret.encode())
    return MfaSetup(
        secret=secret, otpauth_uri=pyotp.TOTP(secret).provisioning_uri(me.user.email, issuer_name="POLSKI FREIGHT")
    )


@router.post("/mfa/enable", status_code=204)
def mfa_enable(body: Code, me: Me, db: Db) -> None:
    if me.user.mfa_enabled or me.user.mfa_secret is None:
        raise ApiError(409, "conflict")
    rate_limit(f"mfa:{me.user.id}", 10, 900)
    _check_totp(me.user, body.code)
    me.user.mfa_enabled = True
    audit(db, me, "auth.mfa_enabled", "user", me.user.id)


@router.post("/mfa/disable", status_code=204)
def mfa_disable(body: Code, me: Me, db: Db) -> None:
    if not me.user.mfa_enabled:
        raise ApiError(409, "conflict")
    rate_limit(f"mfa:{me.user.id}", 10, 900)
    _check_totp(me.user, body.code)
    me.user.mfa_enabled, me.user.mfa_secret = False, None
    audit(db, me, "auth.mfa_disabled", "user", me.user.id)


@router.get("/me/export")
def export_my_data(me: Me, db: Db) -> dict:
    """GDPR access and portability: everything stored about the signed-in person."""
    driver = db.scalar(select(Driver).where(Driver.user_id == me.user.id))
    accounts = db.scalars(select(CompanyAccount).where(CompanyAccount.user_id == me.user.id)).all()
    audit(db, me, "gdpr.export", "user", me.user.id)
    return {
        "user": {k: getattr(me.user, k) for k in ("id", "email", "full_name", "locale", "mfa_enabled", "created_at")},
        "memberships": [
            {"company": a.company.legal_name, "role": a.role.code, "since": a.created_at} for a in accounts
        ],
        "driver_profile": driver
        and {
            k: getattr(driver, k)
            for k in (
                "full_name",
                "phone",
                "employment",
                "employed_since",
                "licence_no",
                "licence_categories",
                "licence_valid_until",
                "languages",
            )
        },
    }


class EraseIn(In):
    password: str = Field(max_length=128)


@router.post("/me/erase", status_code=204)
def erase_me(body: EraseIn, me: Me, db: Db) -> None:
    """GDPR erasure: identity is removed, while commercial records keep an anonymous user id."""
    if not verify_password(body.password, me.user.password_hash):
        raise ApiError(401, "invalid_credentials")
    audit(db, me, "gdpr.erased", "user", me.user.id)
    user = me.user
    user.email = f"erased-{user.id}@invalid"
    user.full_name = "—"
    user.password_hash = "!"
    user.mfa_secret, user.mfa_enabled, user.is_active, user.erased_at = None, False, False, now()
    db.execute(update(Driver).where(Driver.user_id == user.id).values(user_id=None))
    db.execute(update(RefreshToken).where(RefreshToken.user_id == user.id).values(revoked_at=now()))
