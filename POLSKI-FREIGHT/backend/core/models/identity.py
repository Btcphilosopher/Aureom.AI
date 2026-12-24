import datetime as dt
import enum
import uuid
from decimal import Decimal

from sqlalchemy import Boolean, Column, ForeignKey, String, Table, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.core.models.base import Base, Entity, choice


class CompanyKind(enum.StrEnum):
    shipper = "shipper"
    carrier = "carrier"
    forwarder = "forwarder"
    warehouse = "warehouse"
    port = "port"
    rail_operator = "rail_operator"
    platform = "platform"


class Verification(enum.StrEnum):
    pending = "pending"
    verified = "verified"
    rejected = "rejected"
    suspended = "suspended"


class AccountType(enum.StrEnum):
    standard = "standard"
    premium = "premium"
    enterprise = "enterprise"


class LocationSharing(enum.StrEnum):
    none = "none"
    approximate = "approximate"
    exact = "exact"


class User(Entity):
    __tablename__ = "users"
    email: Mapped[str] = mapped_column(String(254), unique=True)
    full_name: Mapped[str] = mapped_column(String(160))
    password_hash: Mapped[str] = mapped_column(String(255))
    locale: Mapped[str] = mapped_column(String(5), default="pl")
    mfa_secret: Mapped[bytes | None]
    mfa_enabled: Mapped[bool] = mapped_column(default=False)
    # Last accepted TOTP step: a code cannot be replayed within its validity window.
    mfa_last_step: Mapped[int | None]
    is_active: Mapped[bool] = mapped_column(default=True)
    erased_at: Mapped[dt.datetime | None]


role_permissions = Table(
    "role_permissions",
    Base.metadata,
    Column("role_id", ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True),
    Column("permission_id", ForeignKey("permissions.id", ondelete="CASCADE"), primary_key=True),
)


class Permission(Entity):
    __tablename__ = "permissions"
    code: Mapped[str] = mapped_column(String(64), unique=True)


class Role(Entity):
    __tablename__ = "roles"
    code: Mapped[str] = mapped_column(String(64), unique=True)
    permissions: Mapped[list[Permission]] = relationship(secondary=role_permissions, lazy="selectin")


class Company(Entity):
    __tablename__ = "companies"
    __table_args__ = (UniqueConstraint("country", "vat_id"),)
    legal_name: Mapped[str] = mapped_column(String(200), index=True)
    kind: Mapped[CompanyKind] = mapped_column(choice(CompanyKind))
    country: Mapped[str] = mapped_column(String(2))
    city: Mapped[str] = mapped_column(String(120))
    vat_id: Mapped[str] = mapped_column(String(32))
    registration_no: Mapped[str | None] = mapped_column(String(64))
    time_zone: Mapped[str] = mapped_column(String(64), default="Europe/Warsaw")
    currency: Mapped[str] = mapped_column(String(3), default="PLN")
    account_type: Mapped[AccountType] = mapped_column(choice(AccountType), default=AccountType.standard)
    verification: Mapped[Verification] = mapped_column(choice(Verification), default=Verification.pending, index=True)
    verified_at: Mapped[dt.datetime | None]
    verified_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    # What the public tracking page may reveal about this carrier's vehicles.
    location_sharing: Mapped[LocationSharing] = mapped_column(
        choice(LocationSharing), default=LocationSharing.approximate
    )
    gps_retention_days: Mapped[int] = mapped_column(default=90)
    # Polish accounting records are generally kept five years after the tax year.
    document_retention_days: Mapped[int] = mapped_column(default=2190)
    is_synthetic: Mapped[bool] = mapped_column(Boolean, default=False)


class CompanyAccount(Entity):
    __tablename__ = "company_accounts"
    __table_args__ = (UniqueConstraint("user_id", "company_id"),)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    company_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("companies.id"), index=True)
    role_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("roles.id"))
    user: Mapped[User] = relationship()
    company: Mapped[Company] = relationship()
    role: Mapped[Role] = relationship(lazy="joined")


class RefreshToken(Entity):
    __tablename__ = "refresh_tokens"
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    company_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("companies.id"))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    # Every rotation stays in one family; reusing a spent token revokes the whole family.
    family_id: Mapped[uuid.UUID] = mapped_column(index=True)
    expires_at: Mapped[dt.datetime]
    revoked_at: Mapped[dt.datetime | None]


class Carrier(Base):
    __tablename__ = "carriers"
    company_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("companies.id"), primary_key=True)
    licence_no: Mapped[str] = mapped_column(String(64))
    licence_valid_until: Mapped[dt.date]
    insurance_policy_no: Mapped[str] = mapped_column(String(64))
    insurance_amount: Mapped[Decimal]
    insurance_currency: Mapped[str] = mapped_column(String(3), default="EUR")
    insurance_valid_until: Mapped[dt.date]
    company: Mapped[Company] = relationship()


class Shipper(Base):
    __tablename__ = "shippers"
    company_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("companies.id"), primary_key=True)
    credit_limit: Mapped[Decimal] = mapped_column(default=Decimal("20000"))
    credit_currency: Mapped[str] = mapped_column(String(3), default="EUR")
    payment_terms_days: Mapped[int] = mapped_column(default=30)
    company: Mapped[Company] = relationship()
