import datetime as dt
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import EmailStr, Field
from sqlalchemy import select

from backend.companies.performance import Performance, performance
from backend.core.db import now
from backend.core.deps import Db, Principal, audit, notify, require
from backend.core.errors import ApiError, not_found
from backend.core.models import Carrier, Company, CompanyAccount, CompanyKind, Role, Shipper, User, Verification
from backend.core.permissions import ASSIGNABLE
from backend.core.schemas import CompanyRef, Currency, In, Num, Out, Page
from backend.core.security import hash_password

router = APIRouter(prefix="/companies", tags=["companies"])


class CarrierOut(Out):
    licence_no: str
    licence_valid_until: dt.date
    insurance_policy_no: str
    insurance_amount: Num
    insurance_currency: str
    insurance_valid_until: dt.date


class ShipperOut(Out):
    credit_limit: Num
    credit_currency: str
    payment_terms_days: int


class CompanyOut(CompanyRef):
    kind: str
    vat_id: str
    registration_no: str | None
    currency: str
    time_zone: str
    account_type: str
    location_sharing: str
    gps_retention_days: int
    document_retention_days: int
    created_at: dt.datetime
    carrier: CarrierOut | None = None
    shipper: ShipperOut | None = None
    performance: Performance | None = None


def _detail(db, company: Company, *, private: bool) -> CompanyOut:
    out = CompanyOut.model_validate(company)
    if carrier := db.get(Carrier, company.id):
        # Licence and insurance are visible to trading partners so that offers can be compared.
        out.carrier = CarrierOut.model_validate(carrier)
        out.performance = performance(db, [company.id])[company.id]
    if private and (shipper := db.get(Shipper, company.id)):
        out.shipper = ShipperOut.model_validate(shipper)
    return out


@router.get("")
def directory(
    db: Db,
    page: Annotated[Page, Depends()],
    me: Principal = require("company:read"),
    kind: CompanyKind | None = None,
    verification: Verification | None = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
) -> list[CompanyOut]:
    query = select(Company).order_by(Company.legal_name)
    # Only the platform sees companies that have not been verified.
    if not me.is_admin:
        query = query.where(Company.verification == Verification.verified)
    elif verification:
        query = query.where(Company.verification == verification)
    if kind:
        query = query.where(Company.kind == kind)
    if q:
        query = query.where(Company.legal_name.icontains(q, autoescape=True))
    found = db.scalars(query.limit(page.limit).offset(page.offset))
    # Verification needs the licence and the insurance next to each other.
    return [_detail(db, c, private=True) if me.is_admin else CompanyOut.model_validate(c) for c in found]


@router.get("/me")
def my_company(db: Db, me: Principal = require("company:read")) -> CompanyOut:
    return _detail(db, me.company, private=True)


class CompanyPatch(In):
    location_sharing: Literal["none", "approximate", "exact"] | None = None
    gps_retention_days: int | None = Field(None, ge=1, le=730)
    document_retention_days: int | None = Field(None, ge=365, le=3650)
    currency: Currency | None = None


@router.patch("/me")
def update_my_company(body: CompanyPatch, db: Db, me: Principal = require("company:write")) -> CompanyOut:
    changes = body.model_dump(exclude_none=True)
    for field, value in changes.items():
        setattr(me.company, field, value)
    audit(db, me, "company.updated", "company", me.company.id, **changes)
    return _detail(db, me.company, private=True)


class Member(Out):
    user_id: uuid.UUID
    full_name: str
    email: str
    role: str


@router.get("/me/members")
def members(db: Db, me: Principal = require("company:write")) -> list[Member]:
    rows = db.scalars(
        select(CompanyAccount)
        .join(User)
        .where(CompanyAccount.company_id == me.company.id, User.is_active)
        .order_by(User.full_name)
    )
    return [Member(user_id=a.user_id, full_name=a.user.full_name, email=a.user.email, role=a.role.code) for a in rows]


class NewMember(In):
    email: EmailStr
    full_name: str = Field(min_length=2, max_length=160)
    initial_password: str = Field(min_length=12, max_length=128)
    role: str


@router.post("/me/members", status_code=201)
def add_member(body: NewMember, db: Db, me: Principal = require("company:write")) -> Member:
    if body.role not in ASSIGNABLE[me.company.kind]:
        raise ApiError(422, "validation_error", "role")
    email = body.email.lower()
    # An existing person must not be attached to a company, or have a password set, by a third party.
    if db.scalar(select(User.id).where(User.email == email)):
        raise ApiError(409, "email_taken")
    user = User(email=email, full_name=body.full_name, password_hash=hash_password(body.initial_password))
    db.add(user)
    db.flush()
    role = db.scalar(select(Role).where(Role.code == body.role))
    db.add(CompanyAccount(user_id=user.id, company_id=me.company.id, role_id=role.id))
    audit(db, me, "member.added", "user", user.id, role=body.role)
    return Member(user_id=user.id, full_name=user.full_name, email=email, role=body.role)


@router.delete("/me/members/{user_id}", status_code=204)
def remove_member(user_id: uuid.UUID, db: Db, me: Principal = require("company:write")) -> None:
    account = db.scalar(
        select(CompanyAccount).where(CompanyAccount.user_id == user_id, CompanyAccount.company_id == me.company.id)
    )
    if account is None:
        raise not_found()
    if user_id == me.user.id:
        raise ApiError(409, "conflict")
    db.delete(account)
    audit(db, me, "member.removed", "user", user_id)


@router.get("/{company_id}")
def company(company_id: uuid.UUID, db: Db, me: Principal = require("company:read")) -> CompanyOut:
    row = db.get(Company, company_id)
    if row is None or (row.verification != Verification.verified and not me.is_admin and row.id != me.company.id):
        raise not_found()
    return _detail(db, row, private=me.is_admin or row.id == me.company.id)


class VerificationIn(In):
    verification: Literal["verified", "rejected", "suspended"]
    # What was checked: register extract, licence, insurance certificate.
    evidence: str = Field(min_length=5, max_length=500)


@router.post("/{company_id}/verification")
def verify(
    company_id: uuid.UUID, body: VerificationIn, db: Db, me: Principal = require("platform:admin")
) -> CompanyOut:
    row = db.get(Company, company_id)
    if row is None or row.kind == CompanyKind.platform:
        raise not_found()
    row.verification = Verification(body.verification)
    row.verified_at, row.verified_by = now(), me.user.id
    audit(db, me, f"company.{body.verification}", "company", row.id, evidence=body.evidence)
    notify(db, row.id, f"company_{body.verification}")
    return _detail(db, row, private=True)


class CreditIn(In):
    credit_limit: float = Field(ge=0)
    credit_currency: Currency = "EUR"
    payment_terms_days: int = Field(ge=0, le=120)


@router.put("/{company_id}/credit")
def set_credit(company_id: uuid.UUID, body: CreditIn, db: Db, me: Principal = require("platform:admin")) -> CompanyOut:
    shipper = db.get(Shipper, company_id)
    if shipper is None:
        raise not_found()
    for field, value in body.model_dump().items():
        setattr(shipper, field, value)
    audit(db, me, "company.credit_changed", "company", company_id, **body.model_dump())
    db.flush()
    db.refresh(shipper)
    return _detail(db, db.get(Company, company_id), private=True)
