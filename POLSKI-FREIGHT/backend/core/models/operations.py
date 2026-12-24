import datetime as dt
import enum
import uuid
from decimal import Decimal
from typing import Any

from geoalchemy2 import Geography, WKBElement
from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Index, Numeric, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import ExcludeConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.core.models.base import Base, Entity, choice
from backend.core.models.identity import Company
from backend.core.models.marketplace import CargoListing, FreightContract, Location, VehicleType


class FuelType(enum.StrEnum):
    diesel = "diesel"
    lng = "lng"
    cng = "cng"
    electric = "electric"
    hvo = "hvo"


class VehicleStatus(enum.StrEnum):
    available = "available"
    in_transit = "in_transit"
    maintenance = "maintenance"
    inactive = "inactive"


class ShipmentStatus(enum.StrEnum):
    new_order = "new_order"
    awaiting_quotation = "awaiting_quotation"
    quotation_received = "quotation_received"
    contract_accepted = "contract_accepted"
    awaiting_collection = "awaiting_collection"
    collected = "collected"
    in_transit = "in_transit"
    at_border = "at_border"
    at_destination = "at_destination"
    delivered = "delivered"
    awaiting_documentation = "awaiting_documentation"
    completed = "completed"
    disputed = "disputed"
    cancelled = "cancelled"


class DocumentKind(enum.StrEnum):
    cmr = "cmr"
    ecmr = "ecmr"
    pod = "pod"
    commercial_invoice = "commercial_invoice"
    packing_list = "packing_list"
    certificate_of_origin = "certificate_of_origin"
    export_declaration = "export_declaration"
    import_declaration = "import_declaration"
    transit_declaration = "transit_declaration"
    adr_document = "adr_document"
    insurance = "insurance"
    carrier_invoice = "carrier_invoice"
    evidence = "evidence"
    other = "other"


class DutyKind(enum.StrEnum):
    driving = "driving"
    other_work = "other_work"
    availability = "availability"
    rest = "rest"


class BookingDirection(enum.StrEnum):
    inbound = "inbound"
    outbound = "outbound"


class BookingStatus(enum.StrEnum):
    planned = "planned"
    arrived = "arrived"
    completed = "completed"
    cancelled = "cancelled"


class StockStatus(enum.StrEnum):
    expected = "expected"
    stored = "stored"
    cross_dock = "cross_dock"
    dispatched = "dispatched"


class DisputeStatus(enum.StrEnum):
    open = "open"
    under_review = "under_review"
    resolved = "resolved"


class CustomsStatus(enum.StrEnum):
    draft = "draft"
    ready = "ready"
    submitted_simulated = "submitted_simulated"
    submitted = "submitted"
    released = "released"


class Vehicle(Entity):
    __tablename__ = "vehicles"
    __table_args__ = (UniqueConstraint("country", "registration"),)
    company_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("companies.id"), index=True)
    registration: Mapped[str] = mapped_column(String(20))
    country: Mapped[str] = mapped_column(String(2), default="PL")
    vin: Mapped[str] = mapped_column(String(17), unique=True)
    type: Mapped[VehicleType] = mapped_column(choice(VehicleType), index=True)
    manufacturer: Mapped[str] = mapped_column(String(60))
    model: Mapped[str] = mapped_column(String(60))
    year: Mapped[int]
    capacity_kg: Mapped[int]
    volume_m3: Mapped[Decimal] = mapped_column(Numeric(8, 2))
    pallet_places: Mapped[int]
    gross_weight_t: Mapped[Decimal] = mapped_column(Numeric(5, 1), default=Decimal("40"))
    height_m: Mapped[Decimal] = mapped_column(Numeric(4, 2), default=Decimal("4.00"))
    euro_class: Mapped[int] = mapped_column(default=6)
    fuel: Mapped[FuelType] = mapped_column(choice(FuelType), default=FuelType.diesel)
    consumption_l_100km: Mapped[Decimal] = mapped_column(Numeric(5, 1))
    mileage_km: Mapped[int] = mapped_column(default=0)
    # Tyres, maintenance, leasing and insurance spread over distance.
    running_cost_eur_km: Mapped[Decimal] = mapped_column(Numeric(6, 3), default=Decimal("0.280"))
    equipment: Mapped[list[str]] = mapped_column(default=list)
    temp_min_c: Mapped[Decimal | None] = mapped_column(Numeric(4, 1))
    temp_max_c: Mapped[Decimal | None] = mapped_column(Numeric(4, 1))
    insurance_policy: Mapped[str] = mapped_column(String(64))
    insurance_valid_until: Mapped[dt.date]
    inspection_valid_until: Mapped[dt.date]
    gps_device_ref: Mapped[str | None] = mapped_column(String(64), unique=True)
    driver_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("drivers.id", use_alter=True))
    status: Mapped[VehicleStatus] = mapped_column(choice(VehicleStatus), default=VehicleStatus.available, index=True)
    last_point: Mapped[WKBElement | None] = mapped_column(Geography("POINT", 4326))
    last_seen_at: Mapped[dt.datetime | None]


class MaintenanceRecord(Entity):
    __tablename__ = "maintenance_records"
    vehicle_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("vehicles.id"), index=True)
    kind: Mapped[str] = mapped_column(String(80))
    scheduled_on: Mapped[dt.date]
    completed_on: Mapped[dt.date | None]
    mileage_km: Mapped[int | None]
    cost: Mapped[Decimal | None]
    currency: Mapped[str] = mapped_column(String(3), default="PLN")
    notes: Mapped[str | None] = mapped_column(Text)


class Driver(Entity):
    __tablename__ = "drivers"
    company_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("companies.id"), index=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"), unique=True)
    full_name: Mapped[str] = mapped_column(String(160))
    phone: Mapped[str | None] = mapped_column(String(32))
    employment: Mapped[str] = mapped_column(String(32), default="employee")
    employed_since: Mapped[dt.date | None]
    licence_no: Mapped[str] = mapped_column(String(40))
    licence_categories: Mapped[list[str]] = mapped_column(default=list)
    licence_valid_until: Mapped[dt.date]
    languages: Mapped[list[str]] = mapped_column(default=list)
    hourly_cost_eur: Mapped[Decimal] = mapped_column(Numeric(6, 2), default=Decimal("15.00"))
    is_active: Mapped[bool] = mapped_column(default=True)


class DriverDocument(Entity):
    """Training and compliance records: tachograph card, CPC (code 95), ADR, medical."""

    __tablename__ = "driver_documents"
    driver_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("drivers.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(40))
    number: Mapped[str | None] = mapped_column(String(64))
    issued_on: Mapped[dt.date | None]
    valid_until: Mapped[dt.date | None]


class DutyRecord(Entity):
    """Driver activity for planning and monitoring. Append-only: corrections supersede, never overwrite."""

    __tablename__ = "duty_records"
    __table_args__ = (CheckConstraint("ends_at > starts_at", name="period"),)
    driver_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("drivers.id"), index=True)
    kind: Mapped[DutyKind] = mapped_column(choice(DutyKind))
    starts_at: Mapped[dt.datetime]
    ends_at: Mapped[dt.datetime]
    # "manual", "tachograph" (authorised import) or "simulated".
    source: Mapped[str] = mapped_column(String(24))
    recorded_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    supersedes_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("duty_records.id"), unique=True)
    reason: Mapped[str | None] = mapped_column(String(300))


class Shipment(Entity):
    __tablename__ = "shipments"
    __table_args__ = (
        CheckConstraint(
            "status IN ('new_order','awaiting_quotation','quotation_received','cancelled') OR contract_id IS NOT NULL",
            name="contract_before_transport",
        ),
        CheckConstraint("vehicle_id IS NULL OR contract_id IS NOT NULL", name="contract_before_vehicle"),
    )
    reference: Mapped[str] = mapped_column(String(24), unique=True)
    listing_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cargo_listings.id"), unique=True)
    contract_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("freight_contracts.id"), unique=True)
    customer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("companies.id"), index=True)
    carrier_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("companies.id"), index=True)
    vehicle_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("vehicles.id"), index=True)
    driver_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("drivers.id"), index=True)
    scheduled_collection: Mapped[dt.datetime]
    scheduled_delivery: Mapped[dt.datetime]
    collected_at: Mapped[dt.datetime | None]
    delivered_at: Mapped[dt.datetime | None]
    eta: Mapped[dt.datetime | None]
    status: Mapped[ShipmentStatus] = mapped_column(choice(ShipmentStatus), default=ShipmentStatus.new_order, index=True)
    # Status to return to when a dispute is resolved in favour of continuing.
    status_before_dispute: Mapped[str | None] = mapped_column(String(32))
    listing: Mapped[CargoListing] = relationship(lazy="joined")
    contract: Mapped[FreightContract | None] = relationship(lazy="joined")
    customer: Mapped[Company] = relationship(foreign_keys=[customer_id], lazy="joined")
    carrier: Mapped[Company | None] = relationship(foreign_keys=[carrier_id], lazy="joined")
    vehicle: Mapped[Vehicle | None] = relationship(lazy="joined")
    driver: Mapped[Driver | None] = relationship(lazy="joined")


class ShipmentEvent(Entity):
    """Append-only shipment timeline."""

    __tablename__ = "shipment_events"
    shipment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("shipments.id"), index=True)
    kind: Mapped[str] = mapped_column(String(32))
    status: Mapped[str | None] = mapped_column(String(32))
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    actor_company_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("companies.id"))
    note: Mapped[str | None] = mapped_column(String(500))
    data: Mapped[dict[str, Any]] = mapped_column(default=dict)


class Route(Entity):
    __tablename__ = "routes"
    shipment_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("shipments.id"), unique=True)
    company_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("companies.id"), index=True)
    objective: Mapped[str] = mapped_column(String(16))
    provider: Mapped[str] = mapped_column(String(40))
    distance_km: Mapped[Decimal] = mapped_column(Numeric(8, 1))
    driving_minutes: Mapped[int]
    total_minutes: Mapped[int]
    toll_eur: Mapped[Decimal]
    path: Mapped[WKBElement] = mapped_column(Geography("LINESTRING", 4326))
    details: Mapped[dict[str, Any]] = mapped_column(default=dict)
    stops: Mapped[list["RouteStop"]] = relationship(order_by="RouteStop.position", cascade="all, delete-orphan")


class RouteStop(Entity):
    __tablename__ = "route_stops"
    __table_args__ = (UniqueConstraint("route_id", "position"),)
    route_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("routes.id", ondelete="CASCADE"))
    position: Mapped[int]
    kind: Mapped[str] = mapped_column(String(16))
    name: Mapped[str] = mapped_column(String(160))
    point: Mapped[WKBElement] = mapped_column(Geography("POINT", 4326))
    arrive_at: Mapped[dt.datetime | None]


class GPSPosition(Base):
    __tablename__ = "gps_positions"
    __table_args__ = (
        Index("ix_gps_vehicle_time", "vehicle_id", "recorded_at"),
        Index("ix_gps_shipment_time", "shipment_id", "recorded_at"),
        UniqueConstraint("vehicle_id", "recorded_at"),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    vehicle_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("vehicles.id"))
    shipment_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("shipments.id"))
    point: Mapped[WKBElement] = mapped_column(Geography("POINT", 4326))
    heading: Mapped[int | None]
    speed_kmh: Mapped[int | None]
    recorded_at: Mapped[dt.datetime]
    # "telematics" for signed gateway data, "simulated" for demo movement.
    source: Mapped[str] = mapped_column(String(24))


class Warehouse(Entity):
    __tablename__ = "warehouses"
    company_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("companies.id"), index=True)
    location_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("locations.id"))
    name: Mapped[str] = mapped_column(String(160))
    pallet_capacity: Mapped[int]
    docks: Mapped[int]
    temperature_controlled: Mapped[bool] = mapped_column(default=False)
    customs_warehouse: Mapped[bool] = mapped_column(default=False)
    storage_rate_pallet_day: Mapped[Decimal] = mapped_column(default=Decimal("1.20"))
    currency: Mapped[str] = mapped_column(String(3), default="PLN")
    location: Mapped[Location] = relationship(lazy="joined")


class WarehouseBooking(Entity):
    __tablename__ = "warehouse_bookings"
    __table_args__ = (
        CheckConstraint("ends_at > starts_at", name="period"),
        # The database itself refuses two bookings on one dock at the same time.
        ExcludeConstraint(
            ("warehouse_id", "="),
            ("dock", "="),
            (text("tstzrange(starts_at, ends_at)"), "&&"),
            where=text("status <> 'cancelled'"),
            using="gist",
            name="ex_dock_overlap",
        ),
    )
    warehouse_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("warehouses.id"), index=True)
    company_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("companies.id"), index=True)
    shipment_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("shipments.id"))
    direction: Mapped[BookingDirection] = mapped_column(choice(BookingDirection))
    dock: Mapped[int]
    starts_at: Mapped[dt.datetime]
    ends_at: Mapped[dt.datetime]
    pallets: Mapped[int]
    status: Mapped[BookingStatus] = mapped_column(choice(BookingStatus), default=BookingStatus.planned)
    notes: Mapped[str | None] = mapped_column(String(500))


class StockUnit(Entity):
    """A handling unit: a tracked group of pallets, or a container."""

    __tablename__ = "stock_units"
    code: Mapped[str] = mapped_column(String(32), unique=True)
    warehouse_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("warehouses.id"), index=True)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("companies.id"), index=True)
    kind: Mapped[str] = mapped_column(String(16), default="pallet")
    description: Mapped[str] = mapped_column(String(300))
    pallets: Mapped[int]
    weight_kg: Mapped[int]
    status: Mapped[StockStatus] = mapped_column(choice(StockStatus), default=StockStatus.stored)
    received_at: Mapped[dt.datetime | None]
    dispatched_at: Mapped[dt.datetime | None]
    inbound_shipment_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("shipments.id"))
    outbound_shipment_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("shipments.id"))
    # Units consolidated for one onward destination share a code.
    consolidation_code: Mapped[str | None] = mapped_column(String(32), index=True)


class TransportDocument(Entity):
    __tablename__ = "transport_documents"
    shipment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("shipments.id"), index=True)
    company_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("companies.id"))
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    kind: Mapped[DocumentKind] = mapped_column(choice(DocumentKind))
    filename: Mapped[str] = mapped_column(String(200))
    media_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int]
    sha256: Mapped[str] = mapped_column(String(64))
    storage_key: Mapped[str] = mapped_column(String(80), unique=True)
    # Drafts generated by this software carry no legal standing.
    generated_draft: Mapped[bool] = mapped_column(default=False)
    retain_until: Mapped[dt.date]


class CustomsRecord(Entity):
    __tablename__ = "customs_records"
    shipment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("shipments.id"), index=True)
    procedure: Mapped[str] = mapped_column(String(16))
    broker_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("companies.id"))
    broker_name: Mapped[str | None] = mapped_column(String(160))
    hs_code: Mapped[str | None] = mapped_column(String(12))
    goods_value: Mapped[Decimal | None]
    currency: Mapped[str] = mapped_column(String(3), default="EUR")
    office_of_departure: Mapped[str | None] = mapped_column(String(16))
    office_of_destination: Mapped[str | None] = mapped_column(String(16))
    # Entered by the broker after acceptance by customs; the simulator never fills it in.
    mrn: Mapped[str | None] = mapped_column(String(18))
    simulated_ref: Mapped[str | None] = mapped_column(String(40))
    status: Mapped[CustomsStatus] = mapped_column(choice(CustomsStatus), default=CustomsStatus.draft)


class CarrierRating(Entity):
    __tablename__ = "carrier_ratings"
    __table_args__ = (UniqueConstraint("shipment_id", "reviewer_id"),)
    shipment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("shipments.id"))
    reviewer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("companies.id"))
    subject_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("companies.id"), index=True)
    reliability: Mapped[int]
    punctuality: Mapped[int]
    communication: Mapped[int]
    documentation: Mapped[int]
    # Payment behaviour, when a carrier reviews its customer.
    payment: Mapped[int | None]
    damage_reported: Mapped[bool] = mapped_column(default=False)
    comment: Mapped[str | None] = mapped_column(String(1000))


class Dispute(Entity):
    __tablename__ = "disputes"
    shipment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("shipments.id"), index=True)
    opened_by_company: Mapped[uuid.UUID] = mapped_column(ForeignKey("companies.id"))
    opened_by_user: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    category: Mapped[str] = mapped_column(String(32))
    description: Mapped[str] = mapped_column(Text)
    claimed_amount: Mapped[Decimal | None]
    currency: Mapped[str] = mapped_column(String(3), default="EUR")
    status: Mapped[DisputeStatus] = mapped_column(choice(DisputeStatus), default=DisputeStatus.open, index=True)
    resolution: Mapped[str | None] = mapped_column(Text)
    resolved_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    resolved_at: Mapped[dt.datetime | None]


class DisputeEvidence(Entity):
    __tablename__ = "dispute_evidence"
    dispute_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("disputes.id"), index=True)
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("transport_documents.id"))
    company_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("companies.id"))
    note: Mapped[str | None] = mapped_column(String(500))
