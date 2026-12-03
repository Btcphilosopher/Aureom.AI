from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field

from nexus.modules.deal.models import PRODUCT_FAMILIES, Stage

_CCY = r"^[A-Z]{3}$"


class TransactionCreate(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    client_id: uuid.UUID
    desk_id: uuid.UUID
    product_family: str = Field(json_schema_extra={"enum": list(PRODUCT_FAMILIES)})
    product_type: str = Field(min_length=2, max_length=120)
    description: str | None = Field(default=None, max_length=4000)
    notional: Decimal | None = Field(default=None, gt=0, max_digits=28, decimal_places=6)
    currency: str | None = Field(default=None, pattern=_CCY)
    effective_date: date | None = None
    maturity_date: date | None = None
    terms: dict[str, Any] = Field(default_factory=dict, description="Structured economic terms (free-form until the Phase 3 package builder)")
    indicative_revenue: Decimal | None = Field(default=None, ge=0, max_digits=28, decimal_places=6)
    indicative_revenue_currency: str | None = Field(default=None, pattern=_CCY)


class TransactionAmend(BaseModel):
    """Only the fields sent are changed. Economic fields bump ``version`` and invalidate approvals."""

    expected_row_version: int
    title: str | None = Field(default=None, min_length=3, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    desk_id: uuid.UUID | None = None
    product_family: str | None = None
    product_type: str | None = Field(default=None, min_length=2, max_length=120)
    notional: Decimal | None = Field(default=None, gt=0, max_digits=28, decimal_places=6)
    currency: str | None = Field(default=None, pattern=_CCY)
    effective_date: date | None = None
    maturity_date: date | None = None
    terms: dict[str, Any] | None = None
    indicative_revenue: Decimal | None = Field(default=None, ge=0, max_digits=28, decimal_places=6)
    indicative_revenue_currency: str | None = Field(default=None, pattern=_CCY)


class TransitionRequest(BaseModel):
    target: str = Field(json_schema_extra={"enum": [s.value for s in Stage]})
    expected_row_version: int
    reason: str | None = Field(default=None, max_length=2000)
    trade_date: date | None = None


class TransactionSummary(BaseModel):
    id: uuid.UUID
    reference: str
    title: str
    client_id: uuid.UUID
    client_name: str
    client_reference: str
    desk_id: uuid.UUID
    desk_code: str
    owner_id: uuid.UUID
    owner_name: str
    product_family: str
    product_type: str
    stage: str
    version: int
    row_version: int
    notional: Decimal | None
    currency: str | None
    effective_date: date | None
    maturity_date: date | None
    trade_date: date | None
    indicative_revenue: Decimal | None
    indicative_revenue_currency: str | None
    created_at: datetime
    updated_at: datetime
    stage_entered_at: datetime
    is_synthetic: bool


class TransactionPage(BaseModel):
    items: list[TransactionSummary]
    total: int
    page: int
    page_size: int


class TransitionOption(BaseModel):
    target: str
    label: str
    kind: str
    permitted: bool
    allowed: bool
    blockers: list[str]
    requires_reason: bool
    requires_trade_date: bool
    required_permission: str


class EventOut(BaseModel):
    sequence: int
    event_type: str
    from_stage: str | None
    to_stage: str | None
    version: int
    actor_name: str | None
    occurred_at: datetime
    summary: str
    data: dict[str, Any]


class ClientBrief(BaseModel):
    id: uuid.UUID
    reference: str
    legal_name: str
    status: str
    kyc_status: str
    risk_classification: str
    internal_credit_rating: str | None
    country_of_incorporation: str


class TransactionDetail(TransactionSummary):
    description: str | None
    terms: dict[str, Any]
    closure_reason: str | None
    client: ClientBrief
    events: list[EventOut]
    transitions: list[TransitionOption]
    can_amend: bool
    terms_locked_reason: str | None
    lifecycle: list[str]
