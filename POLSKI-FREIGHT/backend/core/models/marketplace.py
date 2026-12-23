import datetime as dt
import enum
import uuid
from decimal import Decimal
from typing import Any

from geoalchemy2 import Geography, WKBElement
from sqlalchemy import CheckConstraint, Date, ForeignKey, Index, Numeric, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.core.models.base import Entity, choice
from backend.core.models.identity import Company


class VehicleType(enum.StrEnum):
    curtainsider = "curtainsider"
    refrigerated = "refrigerated"
    flatbed = "flatbed"
    tanker = "tanker"
    box_truck = "box_truck"
    van = "van"
    container = "container"
    specialised = "specialised"


class LocationKind(enum.StrEnum):
    city = "city"
    site = "site"
    port = "port"
    rail_terminal = "rail_terminal"
    distribution_centre = "distribution_centre"
    border_crossing = "border_crossing"


class ListingStatus(enum.StrEnum):
    draft = "draft"
    open = "open"
    awarded = "awarded"
    withdrawn = "withdrawn"
    expired = "expired"


class PricingModel(enum.StrEnum):
    fixed = "fixed"
    per_km = "per_km"
    per_tonne = "per_tonne"
    per_pallet = "per_pallet"
    per_cbm = "per_cbm"
    contract = "contract"
    spot = "spot"
    negotiated = "negotiated"


class OfferStatus(enum.StrEnum):
    submitted = "submitted"
    countered = "countered"
    accepted = "accepted"
    rejected = "rejected"
    withdrawn = "withdrawn"
    expired = "expired"


class Party(enum.StrEnum):
    shipper = "shipper"
    carrier = "carrier"


class MatchMode(enum.StrEnum):
    manual = "manual"
    auto_propose = "auto_propose"
    auto_contract = "auto_contract"


class ProposalStatus(enum.StrEnum):
    pending = "pending"
    contracted = "contracted"
    declined = "declined"
    expired = "expired"


class Location(Entity):
    __tablename__ = "locations"
    name_pl: Mapped[str] = mapped_column(String(160), index=True)
    name_en: Mapped[str] = mapped_column(String(160), index=True)
    country: Mapped[str] = mapped_column(String(2), index=True)
    region: Mapped[str | None] = mapped_column(String(80))
    kind: Mapped[LocationKind] = mapped_column(choice(LocationKind))
    address: Mapped[str | None] = mapped_column(String(300))
    point: Mapped[WKBElement] = mapped_column(Geography("POINT", 4326))
    time_zone: Mapped[str] = mapped_column(String(64), default="Europe/Warsaw")
    # Null: shared gazetteer entry. Set: a private site of one company.
    company_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("companies.id"), index=True)


class CargoListing(Entity):
    __tablename__ = "cargo_listings"
    __table_args__ = (
        CheckConstraint("weight_kg > 0", name="weight_positive"),
        CheckConstraint("deliver_by > collect_at", name="deadline_after_collection"),
        Index("ix_cargo_open_collect", "collect_at", postgresql_where=text("status = 'open'")),
    )
    reference: Mapped[str] = mapped_column(String(24), unique=True)
    company_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("companies.id"), index=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    origin_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("locations.id"), index=True)
    destination_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("locations.id"), index=True)
    collect_at: Mapped[dt.datetime]
    deliver_by: Mapped[dt.datetime]
    description: Mapped[str] = mapped_column(String(500))
    weight_kg: Mapped[int]
    volume_m3: Mapped[Decimal] = mapped_column(Numeric(8, 2))
    pallets: Mapped[int] = mapped_column(default=0)
    loading_requirements: Mapped[list[str]] = mapped_column(default=list)
    unloading_requirements: Mapped[list[str]] = mapped_column(default=list)
    vehicle_types: Mapped[list[str]] = mapped_column(default=list)
    equipment: Mapped[list[str]] = mapped_column(default=list)
    temp_min_c: Mapped[Decimal | None] = mapped_column(Numeric(4, 1))
    temp_max_c: Mapped[Decimal | None] = mapped_column(Numeric(4, 1))
    adr_class: Mapped[str | None] = mapped_column(String(8))
    pricing_model: Mapped[PricingModel] = mapped_column(choice(PricingModel), default=PricingModel.fixed)
    # Total for the job, derived from the unit rate where the model has one.
    price: Mapped[Decimal | None]
    unit_rate: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    currency: Mapped[str] = mapped_column(String(3), default="EUR")
    distance_km: Mapped[Decimal | None] = mapped_column(Numeric(8, 1))
    payment_terms_days: Mapped[int] = mapped_column(default=30)
    instructions: Mapped[str | None] = mapped_column(Text)
    # A carrier taking the listed price concludes the contract without a separate award.
    instant_booking: Mapped[bool] = mapped_column(default=False)
    premium: Mapped[bool] = mapped_column(default=False)
    status: Mapped[ListingStatus] = mapped_column(choice(ListingStatus), default=ListingStatus.open, index=True)
    company: Mapped[Company] = relationship()
    origin: Mapped[Location] = relationship(foreign_keys=[origin_id], lazy="joined")
    destination: Mapped[Location] = relationship(foreign_keys=[destination_id], lazy="joined")


class VehicleAvailability(Entity):
    __tablename__ = "vehicle_availability"
    __table_args__ = (
        CheckConstraint("available_weight_kg > 0", name="weight_positive"),
        Index("ix_availability_open_from", "available_from", postgresql_where=text("status = 'open'")),
    )
    reference: Mapped[str] = mapped_column(String(24), unique=True)
    company_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("companies.id"), index=True)
    vehicle_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("vehicles.id"), index=True)
    current_location_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("locations.id"))
    next_location_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("locations.id"))
    destination_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("locations.id"))
    available_from: Mapped[dt.datetime]
    available_until: Mapped[dt.datetime]
    available_weight_kg: Mapped[int]
    available_volume_m3: Mapped[Decimal] = mapped_column(Numeric(8, 2))
    preferred_countries: Mapped[list[str]] = mapped_column(default=list)
    rate_per_km: Mapped[Decimal] = mapped_column(Numeric(8, 4))
    minimum_charge: Mapped[Decimal]
    currency: Mapped[str] = mapped_column(String(3), default="EUR")
    premium: Mapped[bool] = mapped_column(default=False)
    status: Mapped[ListingStatus] = mapped_column(choice(ListingStatus), default=ListingStatus.open, index=True)
    company: Mapped[Company] = relationship()
    vehicle: Mapped["Vehicle"] = relationship(lazy="joined")  # noqa: F821
    current_location: Mapped[Location] = relationship(foreign_keys=[current_location_id], lazy="joined")
    next_location: Mapped[Location | None] = relationship(foreign_keys=[next_location_id], lazy="joined")
    destination: Mapped[Location | None] = relationship(foreign_keys=[destination_id], lazy="joined")

    @property
    def start(self) -> Location:
        """Where the vehicle will be when it becomes available."""
        return self.next_location or self.current_location


class FreightOffer(Entity):
    __tablename__ = "freight_offers"
    __table_args__ = (
        Index(
            "uq_one_active_offer",
            "listing_id",
            "carrier_id",
            unique=True,
            postgresql_where=text("status IN ('submitted','countered')"),
        ),
        CheckConstraint("price > 0", name="price_positive"),
    )
    listing_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cargo_listings.id"), index=True)
    carrier_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("companies.id"), index=True)
    vehicle_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("vehicles.id"))
    pricing_model: Mapped[PricingModel] = mapped_column(choice(PricingModel), default=PricingModel.fixed)
    price: Mapped[Decimal]
    unit_rate: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    currency: Mapped[str] = mapped_column(String(3))
    collect_at: Mapped[dt.datetime]
    deliver_at: Mapped[dt.datetime]
    conditions: Mapped[str | None] = mapped_column(Text)
    status: Mapped[OfferStatus] = mapped_column(choice(OfferStatus), default=OfferStatus.submitted, index=True)
    # Whoever proposed the current terms; only the other side can accept them.
    proposed_by: Mapped[Party] = mapped_column(choice(Party), default=Party.carrier)
    # The user on each side who last stood behind terms; copied into the contract.
    carrier_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    shipper_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    valid_until: Mapped[dt.datetime]
    listing: Mapped[CargoListing] = relationship()
    carrier: Mapped[Company] = relationship()


class OfferEvent(Entity):
    """Append-only quotation history (enforced by a database trigger)."""

    __tablename__ = "offer_events"
    offer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("freight_offers.id"), index=True)
    actor_company_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("companies.id"))
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    action: Mapped[str] = mapped_column(String(32))
    price: Mapped[Decimal]
    currency: Mapped[str] = mapped_column(String(3))
    terms: Mapped[dict[str, Any]] = mapped_column(default=dict)


class FreightContract(Entity):
    __tablename__ = "freight_contracts"
    reference: Mapped[str] = mapped_column(String(24), unique=True)
    # Unique: one cargo listing can be awarded once, whatever races occur.
    listing_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cargo_listings.id"), unique=True)
    offer_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("freight_offers.id"))
    shipper_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("companies.id"), index=True)
    carrier_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("companies.id"), index=True)
    price: Mapped[Decimal]
    currency: Mapped[str] = mapped_column(String(3))
    pricing_model: Mapped[PricingModel] = mapped_column(choice(PricingModel))
    payment_terms_days: Mapped[int]
    terms: Mapped[dict[str, Any]] = mapped_column(default=dict)
    # Both sides are mandatory: no contract, and so no assignment, without authorisation.
    carrier_authorised_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    carrier_authorised_at: Mapped[dt.datetime]
    shipper_authorised_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    shipper_authorised_at: Mapped[dt.datetime]
    # "award", "instant_booking", "match_approval" or "standing_rule".
    basis: Mapped[str] = mapped_column(String(32))
    listing: Mapped[CargoListing] = relationship()
    shipper: Mapped[Company] = relationship(foreign_keys=[shipper_id])
    carrier: Mapped[Company] = relationship(foreign_keys=[carrier_id])


class FreightOrder(Entity):
    __tablename__ = "freight_orders"
    reference: Mapped[str] = mapped_column(String(24), unique=True)
    contract_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("freight_contracts.id"), unique=True)
    shipper_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("companies.id"), index=True)
    carrier_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("companies.id"), index=True)
    # Terms frozen at acceptance; later edits to a listing or location cannot alter them.
    agreed_terms: Mapped[dict[str, Any]]


class MatchProposal(Entity):
    __tablename__ = "match_proposals"
    __table_args__ = (UniqueConstraint("listing_id", "availability_id"),)
    listing_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cargo_listings.id"))
    availability_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("vehicle_availability.id"))
    score: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    price: Mapped[Decimal]
    currency: Mapped[str] = mapped_column(String(3))
    explanation: Mapped[dict[str, Any]]
    status: Mapped[ProposalStatus] = mapped_column(choice(ProposalStatus), default=ProposalStatus.pending)
    shipper_approved_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    shipper_approved_at: Mapped[dt.datetime | None]
    carrier_approved_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    carrier_approved_at: Mapped[dt.datetime | None]
    by_standing_rule: Mapped[bool] = mapped_column(default=False)
    listing: Mapped[CargoListing] = relationship()
    availability: Mapped[VehicleAvailability] = relationship()


class MatchingRule(Entity):
    """A company's standing authorisation for automatic matching, granted by a named user."""

    __tablename__ = "matching_rules"
    __table_args__ = (UniqueConstraint("company_id", "side"),)
    company_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("companies.id"))
    side: Mapped[Party] = mapped_column(choice(Party))
    mode: Mapped[MatchMode] = mapped_column(choice(MatchMode), default=MatchMode.manual)
    min_score: Mapped[int] = mapped_column(default=80)
    max_empty_km: Mapped[int] = mapped_column(default=200)
    # Carrier side: least acceptable rate. Shipper side: most it will pay. EUR per loaded km.
    rate_limit_eur_km: Mapped[Decimal | None] = mapped_column(Numeric(8, 4))
    granted_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))


class RateCard(Entity):
    """Contract freight rates agreed between two companies for a lane."""

    __tablename__ = "rate_cards"
    shipper_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("companies.id"), index=True)
    carrier_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("companies.id"), index=True)
    origin_country: Mapped[str] = mapped_column(String(2))
    destination_country: Mapped[str] = mapped_column(String(2))
    vehicle_type: Mapped[VehicleType] = mapped_column(choice(VehicleType))
    rate_per_km: Mapped[Decimal] = mapped_column(Numeric(8, 4))
    minimum_charge: Mapped[Decimal]
    currency: Mapped[str] = mapped_column(String(3), default="EUR")
    valid_from: Mapped[dt.date]
    valid_until: Mapped[dt.date]


class MarketObservation(Entity):
    """One observed freight job; the training data for pricing and demand analytics."""

    __tablename__ = "market_observations"
    __table_args__ = (Index("ix_market_lane_date", "origin_country", "destination_country", "observed_on"),)
    observed_on: Mapped[dt.date] = mapped_column(Date, index=True)
    origin_name: Mapped[str] = mapped_column(String(160))
    origin_country: Mapped[str] = mapped_column(String(2))
    origin_region: Mapped[str | None] = mapped_column(String(80))
    destination_name: Mapped[str] = mapped_column(String(160))
    destination_country: Mapped[str] = mapped_column(String(2))
    vehicle_type: Mapped[VehicleType] = mapped_column(choice(VehicleType))
    distance_km: Mapped[Decimal] = mapped_column(Numeric(8, 1))
    weight_kg: Mapped[int]
    price_eur: Mapped[Decimal]
    empty_km: Mapped[Decimal] = mapped_column(Numeric(8, 1))
    fuel_eur_l: Mapped[Decimal] = mapped_column(Numeric(6, 3))
    source: Mapped[str] = mapped_column(String(32), default="platform")


class FxRate(Entity):
    __tablename__ = "fx_rates"
    __table_args__ = (UniqueConstraint("currency", "valid_on"),)
    currency: Mapped[str] = mapped_column(String(3))
    pln_per_unit: Mapped[Decimal] = mapped_column(Numeric(12, 6))
    valid_on: Mapped[dt.date]
    source: Mapped[str] = mapped_column(String(64))


class FuelPrice(Entity):
    __tablename__ = "fuel_prices"
    __table_args__ = (UniqueConstraint("country", "valid_on"),)
    country: Mapped[str] = mapped_column(String(2))
    eur_per_litre: Mapped[Decimal] = mapped_column(Numeric(6, 3))
    valid_on: Mapped[dt.date]
    source: Mapped[str] = mapped_column(String(64))
