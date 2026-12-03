"""The Nexus Transaction Record (NTR) — the spine every module attaches to."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import BigInteger, Boolean, CheckConstraint, Date, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from nexus.core import clock
from nexus.core.db import Base, Money, uuid_pk


class Stage(StrEnum):
    ORIGINATION = "ORIGINATION"
    STRUCTURING = "STRUCTURING"
    PRICING = "PRICING"
    RISK_REVIEW = "RISK_REVIEW"
    DOCUMENTATION = "DOCUMENTATION"
    EXECUTION = "EXECUTION"
    LIVE = "LIVE"
    MATURED = "MATURED"
    TERMINATED = "TERMINATED"
    CLOSED = "CLOSED"
    CANCELLED = "CANCELLED"


PRE_TRADE_STAGES = (
    Stage.ORIGINATION, Stage.STRUCTURING, Stage.PRICING, Stage.RISK_REVIEW, Stage.DOCUMENTATION, Stage.EXECUTION,
)
TERMS_EDITABLE_STAGES = (Stage.ORIGINATION, Stage.STRUCTURING, Stage.PRICING)
# A pre-trade transaction untouched for this long is "stale" (dashboard alert and list filter share it).
STALE_AFTER_DAYS = 21
TERMINAL_STAGES = (Stage.CLOSED, Stage.CANCELLED)

PRODUCT_FAMILIES = ("FX", "RATES", "COMMODITIES", "EQUITIES", "CREDIT", "INFLATION", "STRUCTURED", "MULTI_ASSET")


class Transaction(Base):
    __tablename__ = "transaction"
    __table_args__ = (
        CheckConstraint(f"stage IN {tuple(s.value for s in Stage)}", name="stage_valid"),
        CheckConstraint(f"product_family IN {PRODUCT_FAMILIES}", name="product_family_valid"),
        CheckConstraint("notional IS NULL OR notional > 0", name="notional_positive"),
        CheckConstraint("version >= 1 AND row_version >= 1", name="versions_positive"),
        CheckConstraint("stage NOT IN ('LIVE','MATURED','TERMINATED') OR trade_date IS NOT NULL", name="live_has_trade_date"),
        Index("ix_transaction_stage", "stage"),
        Index("ix_transaction_client", "client_id"),
        Index("ix_transaction_desk", "desk_id"),
        Index("ix_transaction_title_trgm", "title", postgresql_using="gin", postgresql_ops={"title": "gin_trgm_ops"}),
        {"schema": "deal"},
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    reference: Mapped[str] = mapped_column(String(24), unique=True)
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    client_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("crm.legal_entity.id"))
    desk_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("refdata.desk.id"))
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("iam.user.id"))

    product_family: Mapped[str] = mapped_column(String(16))
    product_type: Mapped[str] = mapped_column(String(120))
    stage: Mapped[str] = mapped_column(String(16), default=Stage.ORIGINATION.value)

    # version: economic-terms version (approvals bind to it). row_version: optimistic-locking counter.
    version: Mapped[int] = mapped_column(Integer, default=1)
    row_version: Mapped[int] = mapped_column(Integer, default=1)

    notional: Mapped[Decimal | None] = mapped_column(Money)
    currency: Mapped[str | None] = mapped_column(ForeignKey("refdata.currency.code"))
    effective_date: Mapped[date | None] = mapped_column(Date)
    maturity_date: Mapped[date | None] = mapped_column(Date)
    trade_date: Mapped[date | None] = mapped_column(Date)
    terms: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)

    # Estimates only — never realised P&L. Phase 3 replaces with the profitability engine's output.
    indicative_revenue: Mapped[Decimal | None] = mapped_column(Money)
    indicative_revenue_currency: Mapped[str | None] = mapped_column(ForeignKey("refdata.currency.code"))

    closure_reason: Mapped[str | None] = mapped_column(Text)
    is_synthetic: Mapped[bool] = mapped_column(Boolean, default=False)

    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("iam.user.id"))
    created_at: Mapped[datetime] = mapped_column(default=clock.now)
    updated_at: Mapped[datetime] = mapped_column(default=clock.now)
    stage_entered_at: Mapped[datetime] = mapped_column(default=clock.now)


class TransactionEvent(Base):
    """Append-only business history of a transaction (protected by a DB trigger)."""

    __tablename__ = "transaction_event"
    __table_args__ = (
        UniqueConstraint("transaction_id", "sequence", name="uq_transaction_event_seq"),
        {"schema": "deal"},
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    transaction_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("deal.transaction.id"), index=True)
    sequence: Mapped[int] = mapped_column(Integer)
    event_type: Mapped[str] = mapped_column(String(32))
    from_stage: Mapped[str | None] = mapped_column(String(16))
    to_stage: Mapped[str | None] = mapped_column(String(16))
    version: Mapped[int] = mapped_column(Integer)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("iam.user.id"))
    actor_name: Mapped[str | None] = mapped_column(String(120))
    occurred_at: Mapped[datetime] = mapped_column(default=clock.now)
    summary: Mapped[str] = mapped_column(String(255))
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
