"""Warehouses: capacity, dock schedule, stock units, cross-docking and consolidation."""

import datetime as dt
import uuid
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Query
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.core.db import now
from backend.core.deps import Db, Me, Principal, audit, require
from backend.core.errors import ApiError, not_found
from backend.core.models import (
    BookingDirection,
    BookingStatus,
    Company,
    Shipment,
    StockStatus,
    StockUnit,
    Verification,
    Warehouse,
    WarehouseBooking,
)
from backend.core.schemas import Currency, In, LocationOut, Num, Out
from backend.core.security import reference
from backend.freight.router import visible_location

router = APIRouter(prefix="/warehouses", tags=["warehouses"])
OCCUPYING = (StockStatus.stored, StockStatus.cross_dock)


class WarehouseIn(In):
    location_id: uuid.UUID
    name: str = Field(min_length=2, max_length=160)
    pallet_capacity: int = Field(gt=0, le=1_000_000)
    docks: int = Field(gt=0, le=500)
    temperature_controlled: bool = False
    customs_warehouse: bool = False
    storage_rate_pallet_day: Decimal = Field(Decimal("1.20"), ge=0)
    currency: Currency = "PLN"


class WarehouseOut(Out):
    id: uuid.UUID
    company_id: uuid.UUID
    company_name: str = ""
    name: str
    location: LocationOut
    pallet_capacity: int
    pallets_stored: int = 0
    pallets_free: int = 0
    docks: int
    temperature_controlled: bool
    customs_warehouse: bool
    storage_rate_pallet_day: Num
    currency: str


def occupied(db: Session, ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    return dict(
        db.execute(
            select(StockUnit.warehouse_id, func.sum(StockUnit.pallets))
            .where(StockUnit.warehouse_id.in_(ids), StockUnit.status.in_(OCCUPYING))
            .group_by(StockUnit.warehouse_id)
        ).all()
    )


def _present(db: Session, rows: list[Warehouse]) -> list[WarehouseOut]:
    used = occupied(db, [w.id for w in rows])
    names = dict(
        db.execute(select(Company.id, Company.legal_name).where(Company.id.in_({w.company_id for w in rows}))).all()
    )
    out = []
    for w in rows:
        item = WarehouseOut.model_validate(w)
        item.company_name = names[w.company_id]
        item.pallets_stored = used.get(w.id, 0)
        item.pallets_free = w.pallet_capacity - item.pallets_stored
        out.append(item)
    return out


@router.get("")
def warehouses(db: Db, me: Me, mine: bool = False) -> list[WarehouseOut]:
    query = (
        select(Warehouse)
        .join(Company)
        .where(or_(Company.verification == Verification.verified, Company.id == me.company.id))
    )
    if mine:
        query = query.where(Warehouse.company_id == me.company.id)
    return _present(db, list(db.scalars(query.order_by(Warehouse.name))))


@router.post("", status_code=201)
def register(body: WarehouseIn, db: Db, me: Principal = require("warehouse:write")) -> WarehouseOut:
    visible_location(db, body.location_id, me)
    row = Warehouse(company_id=me.company.id, **body.model_dump())
    db.add(row)
    db.flush()
    db.refresh(row)
    audit(db, me, "warehouse.registered", "warehouse", row.id, capacity=body.pallet_capacity)
    return _present(db, [row])[0]


def own(db: Session, warehouse_id: uuid.UUID, me: Principal, *, lock: bool = False) -> Warehouse:
    query = select(Warehouse).where(Warehouse.id == warehouse_id, Warehouse.company_id == me.company.id)
    row = db.scalar(query.with_for_update(of=Warehouse) if lock else query)
    if row is None:
        raise not_found()
    return row


class BookingIn(In):
    direction: BookingDirection
    starts_at: AwareDatetime
    ends_at: AwareDatetime
    pallets: int = Field(gt=0, le=1000)
    # Omit to take any free dock.
    dock: int | None = Field(None, ge=1)
    shipment_reference: str | None = None
    notes: str | None = Field(None, max_length=500)


class BookingOut(Out):
    id: uuid.UUID
    warehouse_id: uuid.UUID
    company_id: uuid.UUID
    shipment_id: uuid.UUID | None
    shipment_reference: str | None = None
    direction: str
    dock: int
    starts_at: dt.datetime
    ends_at: dt.datetime
    pallets: int
    status: str
    notes: str | None


def _find_shipment(db: Session, ref: str | None, me: Principal, warehouse: Warehouse) -> Shipment | None:
    """The warehouse operator may name any shipment by its reference; others only their own."""
    if not ref:
        return None
    query = select(Shipment).where(Shipment.reference == ref.strip().upper())
    if warehouse.company_id != me.company.id:
        query = query.where(or_(Shipment.customer_id == me.company.id, Shipment.carrier_id == me.company.id))
    shipment = db.scalar(query)
    if shipment is None:
        raise ApiError(422, "validation_error", "shipment_reference")
    return shipment


@router.post("/{warehouse_id}/bookings", status_code=201)
def book(
    warehouse_id: uuid.UUID,
    body: BookingIn,
    db: Db,
    me: Principal = require("warehouse:write", "shipments:dispatch", "cargo:write", verified=True),
) -> BookingOut:
    warehouse = db.scalar(
        select(Warehouse)
        .join(Company)
        .where(
            Warehouse.id == warehouse_id,
            or_(Company.verification == Verification.verified, Warehouse.company_id == me.company.id),
        )
    )
    if warehouse is None:
        raise not_found()
    if not now() - dt.timedelta(
        hours=1
    ) < body.starts_at < body.ends_at or body.ends_at - body.starts_at > dt.timedelta(hours=12):
        raise ApiError(422, "validation_error", "starts_at")
    if body.dock and body.dock > warehouse.docks:
        raise ApiError(422, "validation_error", "dock")
    shipment = _find_shipment(db, body.shipment_reference, me, warehouse)
    for dock in [body.dock] if body.dock else range(1, warehouse.docks + 1):
        row = WarehouseBooking(
            warehouse_id=warehouse.id,
            company_id=me.company.id,
            shipment_id=shipment.id if shipment else None,
            dock=dock,
            **body.model_dump(exclude={"dock", "shipment_reference"}),
        )
        try:
            with db.begin_nested():
                db.add(row)
        except IntegrityError:
            continue  # the exclusion constraint found an overlapping booking
        audit(db, me, "warehouse.booked", "warehouse_booking", row.id, dock=dock, starts_at=body.starts_at)
        return row
    raise ApiError(409, "dock_unavailable")


@router.get("/{warehouse_id}/bookings")
def bookings(
    warehouse_id: uuid.UUID,
    db: Db,
    me: Principal = require("warehouse:read"),
    since: dt.datetime | None = None,
    days: Annotated[int, Query(ge=1, le=60)] = 14,
) -> list[BookingOut]:
    own(db, warehouse_id, me)
    start = since or now() - dt.timedelta(days=1)
    rows = db.execute(
        select(WarehouseBooking, Shipment.reference)
        .outerjoin(Shipment, Shipment.id == WarehouseBooking.shipment_id)
        .where(
            WarehouseBooking.warehouse_id == warehouse_id,
            WarehouseBooking.ends_at >= start,
            WarehouseBooking.starts_at <= start + dt.timedelta(days=days),
        )
        .order_by(WarehouseBooking.starts_at)
    ).all()
    out = []
    for row, ref in rows:
        item = BookingOut.model_validate(row)
        item.shipment_reference = ref
        out.append(item)
    return out


class BookingStatusIn(In):
    status: Literal["arrived", "completed", "cancelled"]


@router.post("/bookings/{booking_id}/status")
def booking_status(
    booking_id: uuid.UUID,
    body: BookingStatusIn,
    db: Db,
    me: Principal = require("warehouse:write", "shipments:dispatch", "cargo:write"),
) -> BookingOut:
    row = db.get(WarehouseBooking, booking_id)
    if row is None:
        raise not_found()
    operator = db.get(Warehouse, row.warehouse_id).company_id == me.company.id
    if not operator and not (row.company_id == me.company.id and body.status == "cancelled"):
        raise not_found()
    allowed = {"planned": {"arrived", "cancelled"}, "arrived": {"completed"}}.get(row.status, set())
    if body.status not in allowed:
        raise ApiError(409, "conflict", {"from": row.status, "allowed": sorted(allowed)})
    row.status = BookingStatus(body.status)
    audit(db, me, "warehouse.booking_status", "warehouse_booking", row.id, status=body.status)
    return row


class ReceiveIn(In):
    # Company that owns the goods; the operator itself when omitted.
    owner_id: uuid.UUID | None = None
    kind: Literal["pallet", "container"] = "pallet"
    description: str = Field(min_length=2, max_length=300)
    pallets: int = Field(gt=0, le=1000)
    weight_kg: int = Field(gt=0, le=1_000_000)
    inbound_shipment: str | None = None
    # Goods that go straight to an outbound dock without being put away.
    cross_dock: bool = False


class StockOut(Out):
    id: uuid.UUID
    code: str
    warehouse_id: uuid.UUID
    owner_id: uuid.UUID
    kind: str
    description: str
    pallets: int
    weight_kg: int
    status: str
    received_at: dt.datetime | None
    dispatched_at: dt.datetime | None
    consolidation_code: str | None


@router.post("/{warehouse_id}/stock", status_code=201)
def receive(warehouse_id: uuid.UUID, body: ReceiveIn, db: Db, me: Principal = require("warehouse:write")) -> StockOut:
    # The lock keeps parallel receipts from together exceeding the capacity.
    warehouse = own(db, warehouse_id, me, lock=True)
    if occupied(db, [warehouse.id]).get(warehouse.id, 0) + body.pallets > warehouse.pallet_capacity:
        raise ApiError(409, "warehouse_full")
    if body.owner_id and db.get(Company, body.owner_id) is None:
        raise ApiError(422, "validation_error", "owner_id")
    shipment = _find_shipment(db, body.inbound_shipment, me, warehouse)
    row = StockUnit(
        code=reference("H"),
        warehouse_id=warehouse.id,
        owner_id=body.owner_id or me.company.id,
        kind=body.kind,
        description=body.description,
        pallets=body.pallets,
        weight_kg=body.weight_kg,
        received_at=now(),
        status=StockStatus.cross_dock if body.cross_dock else StockStatus.stored,
        inbound_shipment_id=shipment.id if shipment else None,
    )
    db.add(row)
    db.flush()
    audit(db, me, "stock.received", "stock_unit", row.id, code=row.code, pallets=body.pallets)
    return row


@router.get("/{warehouse_id}/stock")
def stock(
    warehouse_id: uuid.UUID, db: Db, me: Principal = require("warehouse:read"), status: StockStatus | None = None
) -> list[StockOut]:
    own(db, warehouse_id, me)
    query = select(StockUnit).where(StockUnit.warehouse_id == warehouse_id)
    if status:
        query = query.where(StockUnit.status == status)
    return db.scalars(query.order_by(StockUnit.received_at.desc()).limit(500))


class UnitsIn(In):
    unit_ids: list[uuid.UUID] = Field(min_length=1, max_length=200)


class Consolidation(BaseModel):
    code: str
    units: int
    pallets: int
    weight_kg: int


def _units(db: Session, warehouse: Warehouse, ids: list[uuid.UUID]) -> list[StockUnit]:
    rows = list(
        db.scalars(
            select(StockUnit)
            .where(StockUnit.id.in_(ids), StockUnit.warehouse_id == warehouse.id, StockUnit.status.in_(OCCUPYING))
            .with_for_update()
        )
    )
    if len(rows) != len(set(ids)):
        raise ApiError(409, "conflict", "units_not_in_stock")
    return rows


@router.post("/{warehouse_id}/consolidate")
def consolidate(
    warehouse_id: uuid.UUID, body: UnitsIn, db: Db, me: Principal = require("warehouse:write")
) -> Consolidation:
    """Groups units travelling onward together, so part loads leave as one."""
    rows = _units(db, own(db, warehouse_id, me), body.unit_ids)
    code = reference("K")
    for row in rows:
        row.consolidation_code = code
    audit(db, me, "stock.consolidated", "warehouse", warehouse_id, code=code, units=len(rows))
    return Consolidation(
        code=code, units=len(rows), pallets=sum(r.pallets for r in rows), weight_kg=sum(r.weight_kg for r in rows)
    )


class DispatchIn(UnitsIn):
    outbound_shipment: str | None = None


@router.post("/{warehouse_id}/dispatch")
def dispatch(
    warehouse_id: uuid.UUID, body: DispatchIn, db: Db, me: Principal = require("warehouse:write")
) -> list[StockOut]:
    warehouse = own(db, warehouse_id, me)
    shipment = _find_shipment(db, body.outbound_shipment, me, warehouse)
    rows = _units(db, warehouse, body.unit_ids)
    for row in rows:
        row.status, row.dispatched_at = StockStatus.dispatched, now()
        row.outbound_shipment_id = shipment.id if shipment else None
    audit(db, me, "stock.dispatched", "warehouse", warehouse_id, units=len(rows), shipment=body.outbound_shipment)
    return rows
