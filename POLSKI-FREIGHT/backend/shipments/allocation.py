"""Assigning a vehicle and driver to a contracted shipment, with every eligibility check."""

import datetime as dt
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from backend.core.db import now
from backend.core.engines import plan_route, road_profile
from backend.core.errors import ApiError
from backend.core.models import (
    CargoListing,
    Company,
    Driver,
    DriverDocument,
    Route,
    RouteStop,
    Shipment,
    Vehicle,
    VehicleStatus,
)
from backend.core.schemas import lonlat, wkt_point
from backend.drivers.compliance import assess
from backend.drivers.router import current_records
from backend.pricing.router import fuel_price
from backend.shipments.lifecycle import ALLOCATED


def vehicle_problems(listing: CargoListing, v: Vehicle, until: dt.date) -> list[str]:
    problems = []
    if v.status in (VehicleStatus.maintenance, VehicleStatus.inactive):
        problems.append("status")
    if listing.vehicle_types and v.type not in listing.vehicle_types:
        problems.append("vehicle_type")
    if listing.weight_kg > v.capacity_kg or listing.volume_m3 > v.volume_m3 or listing.pallets > v.pallet_places:
        problems.append("capacity")
    if set(listing.equipment) - set(v.equipment):
        problems.append("equipment")
    if listing.adr_class and "adr" not in v.equipment:
        problems.append("adr")
    if listing.temp_min_c is not None or listing.temp_max_c is not None:
        low, high = (
            listing.temp_min_c if listing.temp_min_c is not None else -60,
            listing.temp_max_c if listing.temp_max_c is not None else 60,
        )
        if v.temp_min_c is None or v.temp_max_c is None or v.temp_min_c > high or v.temp_max_c < low:
            problems.append("temperature")
    if v.insurance_valid_until < until:
        problems.append("insurance_expired")
    if v.inspection_valid_until < until:
        problems.append("inspection_expired")
    return problems


def required_category(v: Vehicle) -> set[str]:
    if v.gross_weight_t <= Decimal("3.5"):
        return {"B", "BE", "C1", "C1E", "C", "CE"}
    if v.gross_weight_t <= 19:
        return {"C", "CE"}
    return {"CE"}


def driver_problems(
    db: Session, listing: CargoListing, driver: Driver, v: Vehicle, until: dt.date, driving_hours: float, zone: str
) -> list[str]:
    problems = []
    if not driver.is_active:
        problems.append("inactive")
    if not required_category(v) & set(driver.licence_categories):
        problems.append("licence_category")
    if driver.licence_valid_until < until:
        problems.append("licence_expired")
    held = {
        d.kind
        for d in db.scalars(select(DriverDocument).where(DriverDocument.driver_id == driver.id))
        if d.valid_until is None or d.valid_until >= until
    }
    needed = {"tachograph_card", "code_95"} if v.gross_weight_t > Decimal("3.5") else set()
    if listing.adr_class:
        needed.add("adr")
    problems += sorted(needed - held)
    # Vehicles above 3.5 t fall under the driving-time rules.
    if v.gross_weight_t > Decimal("3.5"):
        state = assess(current_records(db, [driver.id])[driver.id], now(), zone)
        if driving_hours > state.remaining_week_h and _same_week(listing.collect_at, zone):
            problems.append("weekly_driving_limit")
    return problems


def _same_week(when: dt.datetime, zone: str) -> bool:
    z = ZoneInfo(zone)
    return when.astimezone(z).isocalendar()[:2] == now().astimezone(z).isocalendar()[:2]


def assign(db: Session, shipment: Shipment, vehicle: Vehicle, driver: Driver, company: Company) -> Route:
    """Raises unless the pair can legally and physically do the job. Returns the planned route."""
    # Locks keep two dispatchers from booking the same vehicle or driver at once.
    db.scalars(select(Vehicle).where(Vehicle.id == vehicle.id).with_for_update()).one()
    db.scalars(select(Driver).where(Driver.id == driver.id).with_for_update()).one()
    listing, until = shipment.listing, shipment.scheduled_delivery.date()
    if problems := vehicle_problems(listing, vehicle, until):
        raise ApiError(409, "vehicle_unsuitable", problems)
    fuel, _ = fuel_price(db)
    points = [(lat, lon) for lon, lat in (lonlat(listing.origin.point), lonlat(listing.destination.point))]
    plan = plan_route(
        points,
        road_profile(vehicle),
        {
            "eur_per_km": float(vehicle.consumption_l_100km) / 100 * fuel + float(vehicle.running_cost_eur_km),
            "driver_eur_per_hour": float(driver.hourly_cost_eur),
        },
    )["fastest"]
    if problems := driver_problems(
        db, listing, driver, vehicle, until, plan["driving_minutes"] / 60, company.time_zone
    ):
        raise ApiError(409, "driver_unsuitable", problems)
    clash = db.scalar(
        select(Shipment.reference)
        .where(
            Shipment.id != shipment.id,
            Shipment.status.in_(ALLOCATED),
            or_(Shipment.vehicle_id == vehicle.id, Shipment.driver_id == driver.id),
            Shipment.scheduled_collection < shipment.scheduled_delivery,
            Shipment.scheduled_delivery > shipment.scheduled_collection,
        )
        .limit(1)
    )
    if clash:
        raise ApiError(409, "schedule_conflict", clash)
    shipment.vehicle_id, shipment.driver_id = vehicle.id, driver.id
    shipment.eta = shipment.scheduled_collection + dt.timedelta(minutes=60 + plan["total_minutes"])
    return save_route(db, shipment, company, plan)


def save_route(db: Session, shipment: Shipment, company: Company, plan: dict) -> Route:
    if old := db.scalar(select(Route).where(Route.shipment_id == shipment.id)):
        db.delete(old)
        db.flush()
    listing = shipment.listing
    line = ",".join(f"{p['lon']} {p['lat']}" for p in plan["path"])
    route = Route(
        shipment_id=shipment.id,
        company_id=company.id,
        objective=plan["objective"],
        provider="polski-freight planning network",
        distance_km=Decimal(str(plan["km"])),
        driving_minutes=round(plan["driving_minutes"]),
        total_minutes=round(plan["total_minutes"]),
        toll_eur=Decimal(str(plan["toll_eur"])),
        path=f"SRID=4326;LINESTRING({line})",
        details={
            k: plan[k]
            for k in ("roads", "km_by_country", "borders", "rest", "low_emission_zones", "operating_cost_eur")
        },
    )
    stops = [("collection", listing.origin.name_pl, listing.origin.point, shipment.scheduled_collection)]
    stops += [("border", b["name_pl"], wkt_point(b["at"]["lat"], b["at"]["lon"]), None) for b in plan["borders"]]
    stops.append(("delivery", listing.destination.name_pl, listing.destination.point, shipment.eta))
    route.stops = [
        RouteStop(position=i, kind=kind, name=name, point=point, arrive_at=at)
        for i, (kind, name, point, at) in enumerate(stops)
    ]
    db.add(route)
    db.flush()
    return route
