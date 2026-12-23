"""Fleet management: vehicles, maintenance, utilisation and profitability; route planning."""

import datetime as dt
import uuid
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.core.db import now
from backend.core.deps import Db, Principal, audit, require
from backend.core.engines import optimise_stops, plan_route
from backend.core.errors import ApiError, not_found
from backend.core.models import (
    Driver,
    Expense,
    ExpenseCategory,
    FreightContract,
    FuelType,
    MaintenanceRecord,
    Route,
    Shipment,
    Vehicle,
    VehicleStatus,
    VehicleType,
)
from backend.core.money import Fx
from backend.core.schemas import Currency, In, Num, Out, lonlat
from backend.freight.router import visible_location
from backend.freight.schemas import Equipment
from backend.pricing.router import fuel_price
from backend.shipments.lifecycle import ALLOCATED

router = APIRouter(tags=["fleet"])


class VehicleIn(In):
    registration: str = Field(min_length=3, max_length=20)
    country: str = Field("PL", pattern=r"^[A-Z]{2}$")
    vin: str = Field(pattern=r"^[A-HJ-NPR-Z0-9]{17}$")
    type: VehicleType
    manufacturer: str = Field(min_length=1, max_length=60)
    model: str = Field(min_length=1, max_length=60)
    year: int = Field(ge=1980, le=2100)
    capacity_kg: int = Field(gt=0, le=100000)
    volume_m3: Decimal = Field(gt=0, le=300)
    pallet_places: int = Field(0, ge=0, le=66)
    gross_weight_t: Decimal = Field(Decimal(40), gt=0, le=200)
    height_m: Decimal = Field(Decimal(4), gt=0, le=6)
    euro_class: int = Field(6, ge=0, le=7)
    fuel: FuelType = FuelType.diesel
    consumption_l_100km: Decimal = Field(gt=0, le=100)
    mileage_km: int = Field(0, ge=0)
    running_cost_eur_km: Decimal = Field(Decimal("0.28"), ge=0, le=10)
    equipment: list[Equipment] = []
    temp_min_c: Decimal | None = Field(None, ge=-40, le=40)
    temp_max_c: Decimal | None = Field(None, ge=-40, le=40)
    insurance_policy: str = Field(min_length=3, max_length=64)
    insurance_valid_until: dt.date
    inspection_valid_until: dt.date
    gps_device_ref: str | None = Field(None, max_length=64)
    driver_id: uuid.UUID | None = None
    status: Literal["available", "maintenance", "inactive"] = "available"


class VehicleOut(Out):
    id: uuid.UUID
    registration: str
    country: str
    vin: str
    type: str
    manufacturer: str
    model: str
    year: int
    capacity_kg: int
    volume_m3: Num
    pallet_places: int
    gross_weight_t: Num
    height_m: Num
    euro_class: int
    fuel: str
    consumption_l_100km: Num
    mileage_km: int
    running_cost_eur_km: Num
    equipment: list[str]
    temp_min_c: Num | None
    temp_max_c: Num | None
    insurance_policy: str
    insurance_valid_until: dt.date
    inspection_valid_until: dt.date
    gps_device_ref: str | None
    driver_id: uuid.UUID | None
    status: str
    last_seen_at: dt.datetime | None
    driver_name: str | None = None
    current_shipment: str | None = None
    lat: float | None = None
    lon: float | None = None
    alerts: list[str] = []


def _present(db: Session, vehicles: list[Vehicle]) -> list[VehicleOut]:
    ids = [v.id for v in vehicles]
    names = dict(
        db.execute(select(Driver.id, Driver.full_name).where(Driver.id.in_({v.driver_id for v in vehicles}))).all()
    )
    busy = dict(
        db.execute(
            select(Shipment.vehicle_id, Shipment.reference)
            .where(Shipment.vehicle_id.in_(ids), Shipment.status.in_(ALLOCATED))
            .order_by(Shipment.scheduled_collection.desc())
        ).all()
    )
    due = set(
        db.scalars(
            select(MaintenanceRecord.vehicle_id).where(
                MaintenanceRecord.vehicle_id.in_(ids),
                MaintenanceRecord.completed_on.is_(None),
                MaintenanceRecord.scheduled_on <= dt.date.today() + dt.timedelta(days=14),
            )
        )
    )
    soon = dt.date.today() + dt.timedelta(days=30)
    out = []
    for v in vehicles:
        item = VehicleOut.model_validate({f: getattr(v, f) for f in VehicleOut.model_fields if hasattr(v, f)})
        item.driver_name, item.current_shipment = names.get(v.driver_id), busy.get(v.id)
        if v.last_point is not None:
            item.lon, item.lat = lonlat(v.last_point)
        item.alerts = [
            code
            for code, on in (
                ("insurance_expiring", v.insurance_valid_until <= soon),
                ("inspection_expiring", v.inspection_valid_until <= soon),
                ("maintenance_due", v.id in due),
            )
            if on
        ]
        out.append(item)
    return out


def own_vehicle(db: Session, vehicle_id: uuid.UUID, me: Principal) -> Vehicle:
    vehicle = db.get(Vehicle, vehicle_id)
    if vehicle is None or vehicle.company_id != me.company.id:
        raise not_found()
    return vehicle


@router.get("/fleet/vehicles")
def vehicles(
    db: Db, me: Principal = require("fleet:read"), status: VehicleStatus | None = None, type: VehicleType | None = None
) -> list[VehicleOut]:
    query = select(Vehicle).where(Vehicle.company_id == me.company.id)
    if status:
        query = query.where(Vehicle.status == status)
    if type:
        query = query.where(Vehicle.type == type)
    return _present(db, list(db.scalars(query.order_by(Vehicle.registration))))


def _save(db: Session, vehicle: Vehicle, body: VehicleIn, me: Principal, action: str) -> VehicleOut:
    if body.driver_id:
        driver = db.get(Driver, body.driver_id)
        if driver is None or driver.company_id != me.company.id:
            raise ApiError(422, "validation_error", "driver_id")
    # An edit changes the fields it names; a new vehicle takes the defaults for the rest.
    for field, value in body.model_dump(exclude_unset=vehicle in db).items():
        # A vehicle on the road is released by its shipment, not by editing its profile.
        if field == "status" and vehicle.status == VehicleStatus.in_transit:
            continue
        setattr(vehicle, field, value)
    try:
        with db.begin_nested():
            db.add(vehicle)
    except IntegrityError:
        raise ApiError(409, "conflict", "registration_or_vin") from None
    audit(db, me, action, "vehicle", vehicle.id, registration=body.registration)
    db.refresh(vehicle)
    return _present(db, [vehicle])[0]


@router.post("/fleet/vehicles", status_code=201)
def add_vehicle(body: VehicleIn, db: Db, me: Principal = require("fleet:write")) -> VehicleOut:
    return _save(db, Vehicle(company_id=me.company.id), body, me, "vehicle.added")


@router.put("/fleet/vehicles/{vehicle_id}")
def update_vehicle(
    vehicle_id: uuid.UUID, body: VehicleIn, db: Db, me: Principal = require("fleet:write")
) -> VehicleOut:
    return _save(db, own_vehicle(db, vehicle_id, me), body, me, "vehicle.updated")


class MaintenanceIn(In):
    kind: str = Field(min_length=2, max_length=80)
    scheduled_on: dt.date
    completed_on: dt.date | None = None
    mileage_km: int | None = Field(None, ge=0)
    cost: Decimal | None = Field(None, ge=0)
    currency: Currency = "PLN"
    notes: str | None = Field(None, max_length=2000)


class MaintenanceOut(Out):
    id: uuid.UUID
    vehicle_id: uuid.UUID
    kind: str
    scheduled_on: dt.date
    completed_on: dt.date | None
    mileage_km: int | None
    cost: Num | None
    currency: str
    notes: str | None


@router.get("/fleet/vehicles/{vehicle_id}/maintenance")
def maintenance(vehicle_id: uuid.UUID, db: Db, me: Principal = require("fleet:read")) -> list[MaintenanceOut]:
    own_vehicle(db, vehicle_id, me)
    return db.scalars(
        select(MaintenanceRecord)
        .where(MaintenanceRecord.vehicle_id == vehicle_id)
        .order_by(MaintenanceRecord.scheduled_on.desc())
    )


def _book_cost(db: Session, record: MaintenanceRecord, me: Principal) -> None:
    if record.completed_on and record.cost:
        db.add(
            Expense(
                company_id=me.company.id,
                vehicle_id=record.vehicle_id,
                category=ExpenseCategory.vehicle,
                amount=record.cost,
                currency=record.currency,
                incurred_on=record.completed_on,
                description=record.kind,
            )
        )


@router.post("/fleet/vehicles/{vehicle_id}/maintenance", status_code=201)
def plan_maintenance(
    vehicle_id: uuid.UUID, body: MaintenanceIn, db: Db, me: Principal = require("fleet:write")
) -> MaintenanceOut:
    own_vehicle(db, vehicle_id, me)
    row = MaintenanceRecord(vehicle_id=vehicle_id, **body.model_dump())
    db.add(row)
    db.flush()
    _book_cost(db, row, me)
    audit(db, me, "maintenance.recorded", "vehicle", vehicle_id, kind=body.kind, cost=body.cost)
    return row


class MaintenanceDone(In):
    completed_on: dt.date
    cost: Decimal | None = Field(None, ge=0)
    mileage_km: int | None = Field(None, ge=0)


@router.post("/fleet/maintenance/{record_id}/complete")
def complete_maintenance(
    record_id: uuid.UUID, body: MaintenanceDone, db: Db, me: Principal = require("fleet:write")
) -> MaintenanceOut:
    row = db.get(MaintenanceRecord, record_id)
    if row is None:
        raise not_found()
    vehicle = own_vehicle(db, row.vehicle_id, me)
    if row.completed_on:
        raise ApiError(409, "conflict")
    for field, value in body.model_dump(exclude_none=True).items():
        setattr(row, field, value)
    if body.mileage_km:
        vehicle.mileage_km = max(vehicle.mileage_km, body.mileage_km)
    _book_cost(db, row, me)
    audit(db, me, "maintenance.completed", "vehicle", vehicle.id, cost=body.cost)
    return row


class Utilisation(BaseModel):
    vehicle_id: uuid.UUID
    registration: str
    type: str
    trips: int
    loaded_km: float
    days_in_use: int
    utilisation: float
    weight_utilisation: float | None
    revenue: float
    direct_costs: float
    estimated_running_costs: float
    gross_contribution: float
    litres: float
    litres_per_100km: float | None


class UtilisationReport(BaseModel):
    days: int
    currency: str
    vehicles: list[Utilisation]
    fleet_utilisation: float
    cost_note: str = (
        "Recorded expenses where present; otherwise fuel, toll and running cost estimated from route distance."
    )


@router.get("/fleet/utilisation")
def utilisation(
    db: Db, me: Principal = require("fleet:read"), days: Annotated[int, Query(ge=7, le=366)] = 30
) -> UtilisationReport:
    since = now() - dt.timedelta(days=days)
    currency = me.company.currency
    fx = Fx(db)
    fuel_eur, _ = fuel_price(db)
    rows = db.execute(
        select(Shipment, Route.distance_km, Route.toll_eur)
        .outerjoin(Route, Route.shipment_id == Shipment.id)
        .join(FreightContract, FreightContract.id == Shipment.contract_id)
        .where(Shipment.carrier_id == me.company.id, Shipment.vehicle_id.is_not(None), Shipment.collected_at >= since)
    ).all()
    spent = db.execute(
        select(
            Expense.vehicle_id,
            Expense.shipment_id,
            Expense.currency,
            func.sum(Expense.amount),
            func.sum(Expense.litres),
        )
        .where(Expense.company_id == me.company.id, Expense.incurred_on >= since.date())
        .group_by(Expense.vehicle_id, Expense.shipment_id, Expense.currency)
    ).all()
    shipment_vehicle = {s.id: s.vehicle_id for s, *_ in rows}
    costed = {e.shipment_id for e in spent if e.shipment_id}
    result = []
    for v in db.scalars(select(Vehicle).where(Vehicle.company_id == me.company.id).order_by(Vehicle.registration)):
        trips = [(s, float(km or 0), float(toll or 0)) for s, km, toll in rows if s.vehicle_id == v.id]
        used: set[dt.date] = set()
        for s, *_ in trips:
            day, last = s.collected_at.date(), (s.delivered_at or now()).date()
            while day <= last:
                used.add(day)
                day += dt.timedelta(days=1)
        km = sum(t[1] for t in trips)
        revenue = sum(float(fx.convert(s.contract.price, s.contract.currency, currency)) for s, *_ in trips)
        own = [e for e in spent if (e.vehicle_id or shipment_vehicle.get(e.shipment_id)) == v.id]
        direct = sum(float(fx.convert(e[3], e.currency, currency)) for e in own)
        per_km = float(v.consumption_l_100km) / 100 * fuel_eur + float(v.running_cost_eur_km)
        estimate_eur = sum(d * per_km + toll for s, d, toll in trips if s.id not in costed)
        estimate = float(fx.convert(estimate_eur, "EUR", currency))
        litres = sum(float(e[4] or 0) for e in own)
        result.append(
            Utilisation(
                vehicle_id=v.id,
                registration=v.registration,
                type=v.type,
                trips=len(trips),
                loaded_km=round(km, 1),
                days_in_use=len(used),
                utilisation=round(min(len(used) / days, 1), 3),
                weight_utilisation=round(sum(s.listing.weight_kg for s, *_ in trips) / len(trips) / v.capacity_kg, 3)
                if trips
                else None,
                revenue=round(revenue, 2),
                direct_costs=round(direct, 2),
                estimated_running_costs=round(estimate, 2),
                gross_contribution=round(revenue - direct - estimate, 2),
                litres=round(litres, 1),
                litres_per_100km=round(litres / km * 100, 1) if km and litres else None,
            )
        )
    average = sum(r.utilisation for r in result) / len(result) if result else 0
    return UtilisationReport(days=days, currency=currency, vehicles=result, fleet_utilisation=round(average, 3))


# ---------------------------------------------------------------- route planning


class PlanIn(In):
    location_ids: list[uuid.UUID] = Field(min_length=2, max_length=20)
    round_trip: bool = False
    vehicle_id: uuid.UUID | None = None
    gross_weight_t: float = Field(40, gt=0, le=200)
    height_m: float = Field(4.0, gt=0, le=6)
    euro_class: int = Field(6, ge=0, le=7)
    consumption_l_100km: float = Field(28, gt=0, le=100)
    running_eur_km: float = Field(0.28, ge=0, le=10)
    driver_eur_h: float = Field(15, ge=0, le=200)


def _vehicle_inputs(db: Session, body: Any, me: Principal) -> tuple[dict, dict]:
    if body.vehicle_id:
        v = own_vehicle(db, body.vehicle_id, me)
        body.gross_weight_t, body.height_m, body.euro_class = float(v.gross_weight_t), float(v.height_m), v.euro_class
        body.consumption_l_100km, body.running_eur_km = float(v.consumption_l_100km), float(v.running_cost_eur_km)
    fuel, _ = fuel_price(db)
    return (
        {"gross_weight_t": body.gross_weight_t, "height_m": body.height_m, "euro_class": body.euro_class},
        {
            "eur_per_km": body.consumption_l_100km / 100 * fuel + body.running_eur_km,
            "driver_eur_per_hour": body.driver_eur_h,
        },
    )


ROUTE_NOTES = {
    "network": "strategic planning network; not navigation data",
    "live_traffic": False,
    "fuel_stations": False,
    "rest_rules": "45 min after 4.5 h and 11 h after 9 h of driving, single driver",
}


@router.post("/routes/plan", tags=["routes"])
def compare_routes(body: PlanIn, db: Db, me: Principal = require("routes:plan")) -> dict[str, Any]:
    """Fastest, shortest and lowest-cost routes through the given places, in order."""
    ids = [*body.location_ids, body.location_ids[0]] if body.round_trip else body.location_ids
    points = [lonlat(visible_location(db, i, me).point) for i in ids]
    road, costs = _vehicle_inputs(db, body, me)
    options = plan_route([(lat, lon) for lon, lat in points], road, costs)
    return {"options": list(options.values()), "notes": ROUTE_NOTES}


class StopIn(In):
    location_id: uuid.UUID
    action: Literal["collect", "deliver"]
    weight_kg: float = Field(ge=0, le=100000)
    # A delivery of goods collected on this same tour names that collection by its list position.
    collected_at_stop: int | None = Field(None, ge=0)
    service_minutes: float = Field(30, ge=0, le=1440)
    open_minute: float | None = Field(None, ge=0)
    close_minute: float | None = Field(None, ge=0)


class OptimiseIn(In):
    start_id: uuid.UUID
    end_id: uuid.UUID | None = None
    round_trip: bool = False
    stops: list[StopIn] = Field(min_length=1, max_length=30)
    capacity_kg: float = Field(24000, gt=0, le=100000)
    objective: Literal["fastest", "shortest", "cheapest"] = "cheapest"
    vehicle_id: uuid.UUID | None = None
    gross_weight_t: float = Field(40, gt=0, le=200)
    height_m: float = Field(4.0, gt=0, le=6)
    euro_class: int = Field(6, ge=0, le=7)
    consumption_l_100km: float = Field(28, gt=0, le=100)
    running_eur_km: float = Field(0.28, ge=0, le=10)
    driver_eur_h: float = Field(15, ge=0, le=200)


@router.post("/routes/optimise", tags=["routes"])
def optimise(body: OptimiseIn, db: Db, me: Principal = require("routes:plan")) -> dict[str, Any]:
    """Best order for a multi-drop tour with collections, deliveries, capacity and time windows."""

    def at(location_id: uuid.UUID) -> dict[str, float]:
        lon, lat = lonlat(visible_location(db, location_id, me).point)
        return {"lat": lat, "lon": lon}

    road, costs = _vehicle_inputs(db, body, me)
    stops = []
    for i, s in enumerate(body.stops):
        if s.collected_at_stop is not None and (
            s.collected_at_stop >= len(body.stops)
            or s.collected_at_stop == i
            or s.action != "deliver"
            or body.stops[s.collected_at_stop].action != "collect"
        ):
            raise ApiError(422, "validation_error", "collected_at_stop")
        stops.append(
            {
                "id": str(i),
                **at(s.location_id),
                "load_kg": s.weight_kg if s.action == "collect" else -s.weight_kg,
                "after": str(s.collected_at_stop) if s.collected_at_stop is not None else None,
                "service_minutes": s.service_minutes,
                "open_minute": s.open_minute,
                "close_minute": s.close_minute,
            }
        )
    start = at(body.start_id)
    end = start if body.round_trip else at(body.end_id) if body.end_id else None
    result = optimise_stops(
        {
            "start": start,
            "end": end,
            "stops": stops,
            "capacity_kg": body.capacity_kg,
            "vehicle": road,
            "costs": costs,
            "objective": body.objective,
        }
    )
    for visit in result["visits"]:
        visit["stop"] = int(visit.pop("id"))
        visit["location_id"] = body.stops[visit["stop"]].location_id
    return result | {"notes": ROUTE_NOTES}
