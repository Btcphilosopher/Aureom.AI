from __future__ import annotations

import uuid
from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field

from nexus.modules.crm.models import CLIENT_STATUSES, CLIENT_TYPES, KYC_STATUSES, RISK_CLASSES


class ClientCreate(BaseModel):
    legal_name: str = Field(min_length=2, max_length=200)
    short_name: str | None = Field(default=None, max_length=80)
    lei: str | None = Field(default=None, description="ISO 17442 Legal Entity Identifier")
    registration_number: str | None = Field(default=None, max_length=40)
    country_of_incorporation: str = Field(pattern=r"^[A-Z]{2}$")
    registered_address: str | None = None
    industry_sector: str = Field(min_length=2, max_length=64)
    client_type: str = Field(json_schema_extra={"enum": list(CLIENT_TYPES)})
    risk_classification: str = Field(default="MEDIUM", json_schema_extra={"enum": list(RISK_CLASSES)})
    internal_credit_rating: str | None = Field(default=None, max_length=8)
    relationship_manager_id: uuid.UUID | None = None
    parent_id: uuid.UUID | None = None
    is_restricted: bool = False
    notes: str | None = None


class ClientUpdate(BaseModel):
    expected_row_version: int
    short_name: str | None = None
    registered_address: str | None = None
    industry_sector: str | None = None
    risk_classification: str | None = None
    internal_credit_rating: str | None = None
    relationship_manager_id: uuid.UUID | None = None
    is_restricted: bool | None = None
    notes: str | None = None
    # Compliance-only fields (client.kyc_manage)
    status: str | None = Field(default=None, json_schema_extra={"enum": list(CLIENT_STATUSES)})
    kyc_status: str | None = Field(default=None, json_schema_extra={"enum": list(KYC_STATUSES)})
    kyc_review_due: date | None = None


class ClientSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    reference: str
    legal_name: str
    short_name: str | None
    lei: str | None
    country_of_incorporation: str
    industry_sector: str
    client_type: str
    status: str
    kyc_status: str
    kyc_review_due: date | None
    risk_classification: str
    internal_credit_rating: str | None
    relationship_manager_id: uuid.UUID | None
    relationship_manager_name: str | None = None
    is_restricted: bool
    is_synthetic: bool


class ClientDetail(ClientSummary):
    registration_number: str | None
    registered_address: str | None
    parent_id: uuid.UUID | None
    parent_name: str | None = None
    notes: str | None
    created_at: datetime
    updated_at: datetime
    row_version: int


class ClientPage(BaseModel):
    items: list[ClientSummary]
    total: int
    page: int
    page_size: int
