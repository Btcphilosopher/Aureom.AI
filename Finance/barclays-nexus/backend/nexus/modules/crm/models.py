from __future__ import annotations

import uuid
from datetime import date, datetime

from sqlalchemy import Boolean, CheckConstraint, Date, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from nexus.core import clock
from nexus.core.db import Base, uuid_pk

CLIENT_TYPES = ("CORPORATE", "FINANCIAL_INSTITUTION", "FUND", "PENSION_SCHEME", "INSURER", "SOVEREIGN", "PUBLIC_SECTOR")
CLIENT_STATUSES = ("PROSPECT", "ONBOARDING", "ACTIVE", "SUSPENDED", "OFFBOARDED")
KYC_STATUSES = ("NOT_STARTED", "IN_PROGRESS", "APPROVED", "EXPIRED", "REJECTED")
RISK_CLASSES = ("LOW", "MEDIUM", "HIGH")


class LegalEntity(Base):
    """Core client record (Phase 1). Phase 2 adds UBOs, KYC cases, documents, permissions and limits."""

    __tablename__ = "legal_entity"
    __table_args__ = (
        CheckConstraint(f"client_type IN {CLIENT_TYPES}", name="client_type_valid"),
        CheckConstraint(f"status IN {CLIENT_STATUSES}", name="status_valid"),
        CheckConstraint(f"kyc_status IN {KYC_STATUSES}", name="kyc_status_valid"),
        CheckConstraint(f"risk_classification IN {RISK_CLASSES}", name="risk_class_valid"),
        CheckConstraint("lei IS NULL OR length(lei) = 20", name="lei_length"),
        Index("ix_legal_entity_name_trgm", "legal_name", postgresql_using="gin",
              postgresql_ops={"legal_name": "gin_trgm_ops"}),
        {"schema": "crm"},
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    reference: Mapped[str] = mapped_column(String(16), unique=True)
    legal_name: Mapped[str] = mapped_column(String(200), unique=True)
    short_name: Mapped[str | None] = mapped_column(String(80))
    lei: Mapped[str | None] = mapped_column(String(20), unique=True)
    registration_number: Mapped[str | None] = mapped_column(String(40))
    country_of_incorporation: Mapped[str] = mapped_column(String(2))
    registered_address: Mapped[str | None] = mapped_column(Text)
    industry_sector: Mapped[str] = mapped_column(String(64))
    client_type: Mapped[str] = mapped_column(String(32))
    parent_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("crm.legal_entity.id"))

    status: Mapped[str] = mapped_column(String(16), default="PROSPECT")
    kyc_status: Mapped[str] = mapped_column(String(16), default="NOT_STARTED")
    kyc_review_due: Mapped[date | None] = mapped_column(Date)
    risk_classification: Mapped[str] = mapped_column(String(8), default="MEDIUM")
    internal_credit_rating: Mapped[str | None] = mapped_column(String(8))
    relationship_manager_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("iam.user.id"))

    # Information barrier: visible only to holders of client.read_restricted and the covering RM.
    is_restricted: Mapped[bool] = mapped_column(Boolean, default=False)
    is_synthetic: Mapped[bool] = mapped_column(Boolean, default=False)
    notes: Mapped[str | None] = mapped_column(Text)

    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("iam.user.id"))
    created_at: Mapped[datetime] = mapped_column(default=clock.now)
    updated_at: Mapped[datetime] = mapped_column(default=clock.now)
    row_version: Mapped[int] = mapped_column(Integer, default=1)
