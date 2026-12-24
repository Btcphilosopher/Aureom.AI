"""Operational dashboard figures and the live map."""

import datetime as dt
import json
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, aliased

from backend.core.config import ROOT
from backend.core.db import now
from backend.core.deps import Db, Me, Principal, require
from backend.core.models import (
    CargoListing,
    Company,
    CompanyKind,
    Expense,
    FreightContract,
    Invoice,
    InvoiceStatus,
    ListingStatus,
    Location,
    LocationKind,
    LocationSharing,
    Shipment,
    ShipmentStatus,
    Vehicle,
    VehicleAvailability,
    VehicleStatus,
    VehicleType,
    Verification,
    Warehouse,
)
from backend.core.money import Fx
from backend.core.schemas import Currency, Num, lonlat
from backend.shipments.lifecycle import ALLOCATED, UNDER_WAY
from backend.shipments.router import visible
from backend.warehouses.router import occupied

router = APIRouter(tags=["dashboard"])


class Dashboard(BaseModel):
    """`scope` is "platform" for administrators and "company" otherwise. Market figures cover the whole exchange."""

    scope: str
    period_days: int
    currency: str
    freight_orders: int
    active_shipments: int
    trucks_available: int
    trucks_in_transit: int
    market_capacity_kg: int
    market_capacity_m3: float
    unallocated_cargo: int
    average_price_per_km: float | None
    freight_revenue: Num
    transport_expenditure: Num
    gross_margin: Num
    delayed_shipments: int
    deliveries_completed: int
    outstanding_invoices: int
    outstanding_amount: Num
    active_carriers: int
    warehouse_pallets_free: int
    warehouse_pallets_total: int
    status_counts: dict[str, int]
    contains_synthetic_data: bool


def summary(db: Session, me: Principal, days: int, currency: str) -> Dashboard:
    fx, since, mine = Fx(db), now() - dt.timedelta(days=days), visible(me)

    def count(*conditions) -> int:
        return db.scalar(select(func.count()).select_from(Shipment).where(mine, *conditions))

    def money(query) -> Any:
        return sum((fx.convert(total or 0, cur, currency) for cur, total in db.execute(query)), 0)

    contract = (
        select(FreightContract.currency, func.sum(FreightContract.price))
        .join(Shipment, Shipment.contract_id == FreightContract.id)
        .where(FreightContract.created_at >= since, Shipment.status != ShipmentStatus.cancelled)
        .group_by(FreightContract.currency)
    )
    spent = (
        select(Expense.currency, func.sum(Expense.amount))
        .where(Expense.incurred_on >= since.date())
        .group_by(Expense.currency)
    )
    if me.is_admin:
        # Across the platform, what shippers pay is what carriers earn; costs are the carriers' recorded expenses.
        revenue, expenditure = money(contract), money(spent)
        fleet = Vehicle.id.is_not(None)
        invoice_scope = Invoice.id.is_not(None)
    else:
        revenue = money(contract.where(FreightContract.carrier_id == me.company.id))
        expenditure = money(contract.where(FreightContract.shipper_id == me.company.id)) + money(
            spent.where(Expense.company_id == me.company.id)
        )
        fleet = Vehicle.company_id == me.company.id
        invoice_scope = or_(Invoice.issuer_id == me.company.id, Invoice.recipient_id == me.company.id)
    fleet_counts = dict(db.execute(select(Vehicle.status, func.count()).where(fleet).group_by(Vehicle.status)).all())
    open_capacity = [VehicleAvailability.status == ListingStatus.open, VehicleAvailability.available_until > now()]
    trucks, kilograms, cubic = db.execute(
        select(
            func.count(),
            func.coalesce(func.sum(VehicleAvailability.available_weight_kg), 0),
            func.coalesce(func.sum(VehicleAvailability.available_volume_m3), 0),
        ).where(*open_capacity)
    ).one()
    eur = fx.table("EUR")
    lanes = db.execute(
        select(FreightContract.price, FreightContract.currency, CargoListing.distance_km)
        .join(CargoListing)
        .where(FreightContract.created_at >= since, CargoListing.distance_km > 0)
    ).all()
    kilometres = sum(float(x.distance_km) for x in lanes)
    rate = sum(float(x.price) * eur[x.currency] for x in lanes) / kilometres if kilometres else None
    owing = [Invoice.status.in_([InvoiceStatus.issued, InvoiceStatus.partially_paid]), invoice_scope]
    warehouses = db.scalars(
        select(Warehouse)
        if me.is_admin or me.company.kind != CompanyKind.warehouse
        else select(Warehouse).where(Warehouse.company_id == me.company.id)
    ).all()
    total = sum(w.pallet_capacity for w in warehouses)
    synthetic = db.scalar(select(Company.is_synthetic).where(Company.is_synthetic).limit(1))
    return Dashboard(
        scope="platform" if me.is_admin else "company",
        period_days=days,
        currency=currency,
        freight_orders=count(Shipment.contract_id.is_not(None), Shipment.created_at >= since),
        active_shipments=count(Shipment.status.in_(ALLOCATED)),
        trucks_available=fleet_counts.get(VehicleStatus.available, 0) if fleet_counts else trucks,
        trucks_in_transit=fleet_counts.get(VehicleStatus.in_transit, 0)
        if fleet_counts
        else count(Shipment.status.in_(UNDER_WAY)),
        market_capacity_kg=kilograms,
        market_capacity_m3=float(cubic),
        unallocated_cargo=db.scalar(
            select(func.count())
            .select_from(CargoListing)
            .where(CargoListing.status == ListingStatus.open, CargoListing.collect_at > now())
        ),
        average_price_per_km=round(float(fx.convert(rate * 1000, "EUR", currency)) / 1000, 3) if rate else None,
        freight_revenue=revenue,
        transport_expenditure=expenditure,
        gross_margin=revenue - expenditure,
        delayed_shipments=count(
            Shipment.contract_id.is_not(None),
            Shipment.status.not_in([ShipmentStatus.cancelled, ShipmentStatus.completed]),
            or_(
                Shipment.delivered_at > Shipment.scheduled_delivery,
                Shipment.delivered_at.is_(None)
                & or_(Shipment.eta > Shipment.scheduled_delivery, Shipment.scheduled_delivery < now()),
            ),
        ),
        deliveries_completed=count(Shipment.delivered_at >= since),
        outstanding_invoices=db.scalar(select(func.count()).select_from(Invoice).where(*owing)),
        outstanding_amount=money(
            select(Invoice.currency, func.sum(Invoice.gross - Invoice.paid)).where(*owing).group_by(Invoice.currency)
        ),
        active_carriers=db.scalar(
            select(func.count())
            .select_from(Company)
            .where(
                Company.kind.in_([CompanyKind.carrier, CompanyKind.forwarder, CompanyKind.rail_operator]),
                Company.verification == Verification.verified,
            )
        ),
        warehouse_pallets_free=total - sum(occupied(db, [w.id for w in warehouses]).values()),
        warehouse_pallets_total=total,
        status_counts=dict(
            db.execute(select(Shipment.status, func.count()).where(mine).group_by(Shipment.status)).all()
        ),
        contains_synthetic_data=bool(synthetic),
    )


@router.get("/dashboard")
def dashboard(
    db: Db, me: Me, days: Annotated[int, Query(ge=1, le=366)] = 30, currency: Currency | None = None
) -> Dashboard:
    return summary(db, me, days, currency or me.company.currency)


class Marker(BaseModel):
    kind: str
    lat: float
    lon: float
    label: str
    label_en: str
    detail: str | None = None
    country: str | None = None
    ref_id: uuid.UUID | None = None
    status: str | None = None
    vehicle_type: str | None = None
    heading: int | None = None
    simulated: bool = False
    approximate: bool = False


class Line(BaseModel):
    kind: str
    label: str
    points: list[tuple[float, float]]


class MapData(BaseModel):
    markers: list[Marker]
    lines: list[Line]


def _corridors() -> list[Line]:
    network = json.loads((ROOT / "database/reference/road_network.json").read_text())
    at = {n["code"]: (n["lat"], n["lon"]) for n in network["nodes"]}
    return [
        Line(kind="corridor", label=e["road"], points=[at[e["from"]], at[e["to"]]])
        for e in network["edges"]
        if e["kind"] in "mf"
    ]


CORRIDORS = _corridors()


@router.get("/map")
def live_map(
    db: Db,
    me: Principal = require("shipments:read"),
    country: str | None = None,
    vehicle_type: VehicleType | None = None,
    status: ShipmentStatus | None = None,
    company_id: uuid.UUID | None = None,
) -> MapData:
    markers: list[Marker] = []

    def add(kind: str, place: Location, **extra: Any) -> None:
        if country and place.country != country:
            return
        lon, lat = lonlat(place.point)
        markers.append(
            Marker(
                kind=kind,
                lat=lat,
                lon=lon,
                country=place.country,
                **({"label": place.name_pl, "label_en": place.name_en} | extra),
            )
        )

    if vehicle_type is None and status is None and company_id is None:
        fixed = {
            LocationKind.port: "port",
            LocationKind.rail_terminal: "rail_terminal",
            LocationKind.distribution_centre: "distribution_centre",
        }
        for place in db.scalars(
            select(Location).where(
                Location.kind.in_(fixed), or_(Location.company_id.is_(None), Location.company_id == me.company.id)
            )
        ):
            add(fixed[place.kind], place)
        for w in db.scalars(select(Warehouse)):
            add("warehouse", w.location, label=w.name, label_en=w.name, ref_id=w.id)
    if me.can("market:read") and status is None:
        start = aliased(Location)
        query = (
            select(VehicleAvailability)
            .join(
                start,
                start.id
                == func.coalesce(VehicleAvailability.next_location_id, VehicleAvailability.current_location_id),
            )
            .join(Vehicle, Vehicle.id == VehicleAvailability.vehicle_id)
            .where(VehicleAvailability.status == ListingStatus.open, VehicleAvailability.available_until > now())
        )
        if vehicle_type:
            query = query.where(Vehicle.type == vehicle_type)
        if company_id:
            query = query.where(VehicleAvailability.company_id == company_id)
        for a in db.scalars(query.limit(500)):
            add(
                "vehicle_available",
                a.start,
                label=a.reference,
                label_en=a.reference,
                detail=a.vehicle.type,
                ref_id=a.id,
                vehicle_type=a.vehicle.type,
            )
        listings = select(CargoListing).where(
            CargoListing.status == ListingStatus.open, CargoListing.collect_at > now()
        )
        if vehicle_type:
            listings = listings.where(
                or_(CargoListing.vehicle_types == [], CargoListing.vehicle_types.contains([vehicle_type.value]))
            )
        if company_id:
            listings = listings.where(CargoListing.company_id == company_id)
        for c in db.scalars(listings.limit(500)):
            add("collection", c.origin, label=c.reference, label_en=c.reference, detail=c.description, ref_id=c.id)
    query = select(Shipment).where(visible(me), Shipment.status == status if status else Shipment.status.in_(ALLOCATED))
    if company_id:
        query = query.where(or_(Shipment.carrier_id == company_id, Shipment.customer_id == company_id))
    lines = []
    for s in db.scalars(query.limit(500)):
        if vehicle_type and (s.vehicle is None or s.vehicle.type != vehicle_type):
            continue
        add("delivery", s.listing.destination, label=s.reference, label_en=s.reference, ref_id=s.id, status=s.status)
        ends = [lonlat(s.listing.origin.point)[::-1], lonlat(s.listing.destination.point)[::-1]]
        lines.append(Line(kind="shipment", label=s.reference, points=ends))
        if s.vehicle is None or s.vehicle.last_point is None or s.status not in UNDER_WAY:
            continue
        # The carrier and platform see the position; the customer sees what the carrier shares.
        exact = me.is_admin or s.carrier_id == me.company.id or s.carrier.location_sharing == LocationSharing.exact
        if not exact and s.carrier.location_sharing == LocationSharing.none:
            continue
        lon, lat = lonlat(s.vehicle.last_point)
        digits = 5 if exact else 1
        label = s.vehicle.registration if exact else s.reference
        markers.append(
            Marker(
                kind="vehicle_in_transit",
                lat=round(lat, digits),
                lon=round(lon, digits),
                label=label,
                label_en=label,
                detail=s.reference,
                ref_id=s.id,
                status=s.status,
                vehicle_type=s.vehicle.type,
                approximate=not exact,
                simulated=(s.vehicle.gps_device_ref or "").startswith("SIM-"),
            )
        )
    return MapData(markers=markers, lines=[*CORRIDORS, *lines])
