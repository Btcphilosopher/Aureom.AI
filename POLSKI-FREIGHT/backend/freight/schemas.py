import datetime as dt
import uuid
from decimal import Decimal
from typing import Literal

from pydantic import AwareDatetime, Field, model_validator

from backend.core.models import PricingModel, VehicleType
from backend.core.schemas import CompanyRef, Currency, In, LocationOut, Num, Out

Requirement = Literal[
    "tail_lift",
    "side_loading",
    "rear_loading",
    "crane",
    "forklift_on_site",
    "ramp",
    "straps",
    "time_slot",
    "driver_assist",
]
Equipment = Literal["tail_lift", "adr", "gps", "coil_well", "straps", "pallet_exchange", "forklift", "gdp", "atp"]


class CargoIn(In):
    origin_id: uuid.UUID
    destination_id: uuid.UUID
    collect_at: AwareDatetime
    deliver_by: AwareDatetime
    description: str = Field(min_length=3, max_length=500)
    weight_kg: int = Field(gt=0, le=60000)
    volume_m3: Decimal = Field(gt=0, le=200)
    pallets: int = Field(0, ge=0, le=66)
    loading_requirements: list[Requirement] = []
    unloading_requirements: list[Requirement] = []
    vehicle_types: list[VehicleType] = []
    equipment: list[Equipment] = []
    temp_min_c: Decimal | None = Field(None, ge=-40, le=40)
    temp_max_c: Decimal | None = Field(None, ge=-40, le=40)
    adr_class: Literal["1", "2", "3", "4.1", "4.2", "4.3", "5.1", "5.2", "6.1", "6.2", "7", "8", "9"] | None = None
    pricing_model: PricingModel = PricingModel.fixed
    price: Decimal | None = Field(None, gt=0, le=1_000_000)
    unit_rate: Decimal | None = Field(None, gt=0, le=100_000)
    currency: Currency = "EUR"
    payment_terms_days: int = Field(30, ge=0, le=60)
    instructions: str | None = Field(None, max_length=2000)
    instant_booking: bool = False
    premium: bool = False
    draft: bool = False

    @model_validator(mode="after")
    def coherent(self):
        if self.origin_id == self.destination_id:
            raise ValueError("origin and destination must differ")
        if self.deliver_by <= self.collect_at:
            raise ValueError("deliver_by must be after collect_at")
        if None not in (self.temp_min_c, self.temp_max_c) and self.temp_min_c > self.temp_max_c:
            raise ValueError("temp_min_c must not exceed temp_max_c")
        return self


class CargoOut(Out):
    id: uuid.UUID
    reference: str
    company: CompanyRef
    origin: LocationOut
    destination: LocationOut
    collect_at: dt.datetime
    deliver_by: dt.datetime
    description: str
    weight_kg: int
    volume_m3: Num
    pallets: int
    loading_requirements: list[str]
    unloading_requirements: list[str]
    vehicle_types: list[str]
    equipment: list[str]
    temp_min_c: Num | None
    temp_max_c: Num | None
    adr_class: str | None
    pricing_model: str
    price: Num | None
    unit_rate: Num | None
    currency: str
    distance_km: Num | None
    payment_terms_days: int
    instructions: str | None
    instant_booking: bool
    premium: bool
    status: str
    created_at: dt.datetime
    # Filled for the listing's owner only.
    active_offers: int | None = None


class VehicleBrief(Out):
    id: uuid.UUID
    registration: str
    type: str
    capacity_kg: int
    volume_m3: Num
    pallet_places: int
    equipment: list[str]
    temp_min_c: Num | None
    temp_max_c: Num | None


class AvailabilityIn(In):
    vehicle_id: uuid.UUID
    current_location_id: uuid.UUID
    next_location_id: uuid.UUID | None = None
    destination_id: uuid.UUID | None = None
    available_from: AwareDatetime
    available_until: AwareDatetime
    available_weight_kg: int | None = Field(None, gt=0)
    available_volume_m3: Decimal | None = Field(None, gt=0)
    preferred_countries: list[str] = Field([], max_length=20)
    rate_per_km: Decimal = Field(gt=0, le=100)
    minimum_charge: Decimal = Field(Decimal(0), ge=0)
    currency: Currency = "EUR"
    premium: bool = False


class AvailabilityOut(Out):
    id: uuid.UUID
    reference: str
    company: CompanyRef
    vehicle: VehicleBrief
    current_location: LocationOut
    next_location: LocationOut | None
    destination: LocationOut | None
    available_from: dt.datetime
    available_until: dt.datetime
    available_weight_kg: int
    available_volume_m3: Num
    preferred_countries: list[str]
    rate_per_km: Num
    minimum_charge: Num
    currency: str
    premium: bool
    status: str


class OfferIn(In):
    """Leave price and unit_rate out to accept the advertised price."""

    pricing_model: PricingModel | None = None
    price: Decimal | None = Field(None, gt=0, le=1_000_000)
    unit_rate: Decimal | None = Field(None, gt=0, le=100_000)
    currency: Currency | None = None
    vehicle_id: uuid.UUID | None = None
    collect_at: AwareDatetime | None = None
    deliver_at: AwareDatetime | None = None
    conditions: str | None = Field(None, max_length=2000)
    valid_hours: int = Field(72, ge=1, le=720)


class CounterIn(In):
    price: Decimal = Field(gt=0, le=1_000_000)
    collect_at: AwareDatetime | None = None
    deliver_at: AwareDatetime | None = None
    conditions: str | None = Field(None, max_length=2000)


class OfferOut(Out):
    id: uuid.UUID
    listing_id: uuid.UUID
    listing_reference: str
    lane: str
    carrier: CompanyRef
    vehicle_id: uuid.UUID | None
    pricing_model: str
    price: Num
    unit_rate: Num | None
    currency: str
    collect_at: dt.datetime
    deliver_at: dt.datetime
    conditions: str | None
    status: str
    proposed_by: str
    valid_until: dt.datetime
    created_at: dt.datetime
    # Comparison data for the shipper.
    price_eur: float | None = None
    price_per_km_eur: float | None = None
    carrier_score: float | None = None
    carrier_shipments: int | None = None
    insurance_amount: Num | None = None
    insurance_currency: str | None = None
    insurance_valid_until: dt.date | None = None
    licence_valid_until: dt.date | None = None


class OfferEventOut(Out):
    created_at: dt.datetime
    action: str
    actor_company_id: uuid.UUID
    price: Num
    currency: str
    terms: dict


class ContractOut(Out):
    id: uuid.UUID
    reference: str
    listing_id: uuid.UUID
    shipper: CompanyRef
    carrier: CompanyRef
    price: Num
    currency: str
    pricing_model: str
    payment_terms_days: int
    terms: dict
    basis: str
    carrier_authorised_at: dt.datetime
    shipper_authorised_at: dt.datetime
    created_at: dt.datetime
    order_reference: str | None = None
    shipment_reference: str | None = None
    shipment_id: uuid.UUID | None = None
