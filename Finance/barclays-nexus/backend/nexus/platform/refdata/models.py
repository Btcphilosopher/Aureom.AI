from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Boolean, Date, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from nexus.core.db import Base, Rate, uuid_pk


class Desk(Base):
    __tablename__ = "desk"
    __table_args__ = {"schema": "refdata"}

    id: Mapped[uuid.UUID] = uuid_pk()
    code: Mapped[str] = mapped_column(String(32), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    asset_class: Mapped[str] = mapped_column(String(32))  # RATES, FX, COMMODITIES, ...
    region: Mapped[str] = mapped_column(String(8))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class Currency(Base):
    __tablename__ = "currency"
    __table_args__ = {"schema": "refdata"}

    code: Mapped[str] = mapped_column(String(3), primary_key=True)
    name: Mapped[str] = mapped_column(String(64))
    minor_units: Mapped[int] = mapped_column(Integer, default=2)


class FxReferenceRate(Base):
    """Reference rates used only for GBP-equivalent aggregation on dashboards.

    Not market data and not used for pricing. Phase 3 replaces the source with the market-data service.
    """

    __tablename__ = "fx_reference_rate"
    __table_args__ = (UniqueConstraint("currency", "as_of", name="uq_fx_reference_rate_ccy_asof"), {"schema": "refdata"})

    id: Mapped[uuid.UUID] = uuid_pk()
    currency: Mapped[str] = mapped_column(ForeignKey("refdata.currency.code"))
    as_of: Mapped[date] = mapped_column(Date)
    gbp_per_unit: Mapped[Decimal] = mapped_column(Rate)
    source: Mapped[str] = mapped_column(String(32), default="SYNTHETIC")
    created_at: Mapped[datetime]
