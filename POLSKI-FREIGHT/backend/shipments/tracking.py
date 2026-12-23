"""Vehicle positions: ingestion, progress along the planned route, and what may be shown to whom."""

import contextlib
import datetime as dt
from typing import Any, Literal

from geoalchemy2.shape import to_shape
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from backend.core.db import now
from backend.core.engines import plan_route, road_profile
from backend.core.errors import ApiError
from backend.core.events import publish
from backend.core.models import Company, GPSPosition, LocationSharing, Route, Shipment, ShipmentEvent, Vehicle
from backend.core.schemas import lonlat, wkt_point
from backend.shipments.lifecycle import UNDER_WAY

DEVIATION_KM = 40  # planned paths are straight between network nodes, so small offsets mean nothing
STOP_MINUTES = 60
ETA_REFRESH = dt.timedelta(minutes=5)


class PositionIn(BaseModel):
    device_ref: str = Field(max_length=64)
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    heading: int | None = Field(None, ge=0, le=360)
    speed_kmh: int | None = Field(None, ge=0, le=200)
    recorded_at: AwareDatetime


class Position(BaseModel):
    lat: float
    lon: float
    heading: int | None = None
    speed_kmh: int | None = None
    recorded_at: dt.datetime
    source: str
    precision: str = "exact"


class Tracking(BaseModel):
    position: Position | None
    planned_path: list[tuple[float, float]]
    actual_path: list[tuple[float, float]]
    distance_total_km: float | None
    distance_remaining_km: float | None
    progress: float | None
    eta: dt.datetime | None
    delay_minutes: int | None
    deviation_km: float | None
    off_route: bool
    unexpected_stops: list[dict[str, Any]]
    traffic_included: bool = False


def ingest(db: Session, positions: list[PositionIn], source: str) -> int:
    """Stores new positions; repeats and unknown devices are ignored, future timestamps are not trusted."""
    limit = now() + dt.timedelta(minutes=2)
    vehicles = {
        v.gps_device_ref: v
        for v in db.scalars(select(Vehicle).where(Vehicle.gps_device_ref.in_({p.device_ref for p in positions})))
    }
    stored = 0
    for p in sorted(positions, key=lambda p: p.recorded_at):
        vehicle = vehicles.get(p.device_ref)
        if vehicle is None or p.recorded_at > limit:
            continue
        shipment = db.scalar(
            select(Shipment).where(Shipment.vehicle_id == vehicle.id, Shipment.status.in_(UNDER_WAY)).limit(1)
        )
        point = wkt_point(p.lat, p.lon)
        inserted = db.scalar(
            insert(GPSPosition)
            .values(
                vehicle_id=vehicle.id,
                shipment_id=shipment.id if shipment else None,
                point=point,
                heading=p.heading,
                speed_kmh=p.speed_kmh,
                recorded_at=p.recorded_at,
                source=source,
            )
            .on_conflict_do_nothing()
            .returning(GPSPosition.id)
        )
        if not inserted:
            continue
        stored += 1
        if vehicle.last_seen_at is None or p.recorded_at > vehicle.last_seen_at:
            stale = vehicle.last_seen_at is None or p.recorded_at - vehicle.last_seen_at >= ETA_REFRESH
            vehicle.last_point, vehicle.last_seen_at = point, p.recorded_at
            if shipment and stale:
                _refresh_eta(shipment, p)
            message = {
                "type": "position",
                "vehicle_id": vehicle.id,
                "registration": vehicle.registration,
                "lat": p.lat,
                "lon": p.lon,
                "heading": p.heading,
                "speed_kmh": p.speed_kmh,
                "recorded_at": p.recorded_at,
                "source": source,
                "shipment_id": shipment.id if shipment else None,
            }
            # Customers read positions through the API, where the carrier's sharing setting applies.
            publish(db, {vehicle.company_id}, message)
    return stored


def remaining(shipment: Shipment, lat: float, lon: float) -> dict[str, float]:
    goal_lon, goal_lat = lonlat(shipment.listing.destination.point)
    return plan_route([(lat, lon), (goal_lat, goal_lon)], road_profile(shipment.vehicle))["fastest"]


def _refresh_eta(shipment: Shipment, p: PositionIn) -> None:
    # The previous estimate stands while the route engine is unavailable.
    with contextlib.suppress(ApiError):
        shipment.eta = p.recorded_at + dt.timedelta(minutes=remaining(shipment, p.lat, p.lon)["total_minutes"])


def track(db: Session, shipment: Shipment, viewer: Literal["carrier", "customer", "public"]) -> Tracking:
    """The carrier sees everything, the customer what the carrier's sharing setting allows.

    A public link can be forwarded to anyone, so it never shows more than an approximate position.
    """
    full = viewer == "carrier"
    route = db.scalar(select(Route).where(Route.shipment_id == shipment.id))
    planned = []
    if route:
        planned = [(lat, lon) for lon, lat in to_shape(route.path).coords]
    sharing = (
        LocationSharing.exact
        if full
        else shipment.carrier.location_sharing
        if shipment.carrier
        else LocationSharing.none
    )
    result = Tracking(
        position=None,
        planned_path=planned,
        actual_path=[],
        progress=None,
        deviation_km=None,
        off_route=False,
        distance_total_km=float(route.distance_km) if route else None,
        distance_remaining_km=None,
        eta=shipment.eta,
        delay_minutes=None,
        unexpected_stops=[],
    )
    if shipment.eta:
        result.delay_minutes = max(round((shipment.eta - shipment.scheduled_delivery).total_seconds() / 60), 0)
    if shipment.delivered_at:
        result.progress, result.distance_remaining_km = 1.0, 0.0
    if sharing == LocationSharing.none:
        return result
    rows = db.scalars(
        select(GPSPosition).where(GPSPosition.shipment_id == shipment.id).order_by(GPSPosition.recorded_at)
    ).all()
    if not rows:
        return result
    last = rows[-1]
    lon, lat = lonlat(last.point)
    if shipment.status in UNDER_WAY:
        left = remaining(shipment, lat, lon)["km"]
        result.distance_remaining_km = round(left, 0)
        if route:
            result.progress = round(min(max(1 - left / max(float(route.distance_km), 1), 0), 1), 3)
    if full:
        result.position = Position(
            lat=lat,
            lon=lon,
            heading=last.heading,
            speed_kmh=last.speed_kmh,
            recorded_at=last.recorded_at,
            source=last.source,
        )
        result.actual_path = [(la, lo) for lo, la in (lonlat(r.point) for r in rows)]
        if route and shipment.status in UNDER_WAY:
            metres = db.scalar(select(func.ST_Distance(Route.path, last.point)).where(Route.id == route.id))
            result.deviation_km = round(metres / 1000, 1)
            result.off_route = result.deviation_km > DEVIATION_KM
        result.unexpected_stops = _stops(rows, shipment)
    elif shipment.status in UNDER_WAY:
        # After delivery the customer has no further need for the vehicle's whereabouts.
        exact = sharing == LocationSharing.exact and viewer == "customer"
        digits = 5 if exact else 1  # one decimal is roughly ten kilometres
        result.position = Position(
            lat=round(lat, digits),
            lon=round(lon, digits),
            recorded_at=last.recorded_at,
            source=last.source,
            precision="exact" if exact else "approximate",
        )
    return result


def _stops(rows: list[GPSPosition], shipment: Shipment) -> list[dict[str, Any]]:
    """Standstills longer than a statutory break, away from the loading and unloading places."""
    ends = [lonlat(shipment.listing.origin.point), lonlat(shipment.listing.destination.point)]
    found, start = [], None
    for row in rows:
        lon, lat = lonlat(row.point)
        near_end = any(abs(lon - x) < 0.1 and abs(lat - y) < 0.07 for x, y in ends)
        still = (row.speed_kmh or 0) < 3 and row.speed_kmh is not None and not near_end
        if still and start is None:
            start = row
        elif not still and start is not None:
            minutes = (row.recorded_at - start.recorded_at).total_seconds() / 60
            if minutes >= STOP_MINUTES:
                x, y = lonlat(start.point)
                found.append({"lat": y, "lon": x, "from": start.recorded_at, "minutes": round(minutes)})
            start = None
    return found


def purge_expired(db: Session) -> int:
    """Background job: deletes positions older than each company's retention period."""
    cutoff = func.now() - func.make_interval(0, 0, 0, Company.gps_retention_days)
    return db.execute(
        delete(GPSPosition)
        .where(GPSPosition.vehicle_id == Vehicle.id, Vehicle.company_id == Company.id, GPSPosition.recorded_at < cutoff)
        .execution_options(synchronize_session=False)
    ).rowcount


class PublicTracking(BaseModel):
    reference: str
    status: str
    origin: str
    destination: str
    origin_country: str
    destination_country: str
    scheduled_delivery: dt.datetime
    eta: dt.datetime | None
    delivered_at: dt.datetime | None
    progress: float | None
    position: Position | None
    origin_point: tuple[float, float]
    destination_point: tuple[float, float]
    milestones: list[dict[str, Any]]
    contains_simulated_data: bool


def public_view(db: Session, reference: str, lang: str) -> PublicTracking | None:
    """No company names, prices, cargo, registration or driver: only what a consignee needs."""
    shipment = db.scalar(
        select(Shipment).where(Shipment.reference == reference.strip().upper(), Shipment.contract_id.is_not(None))
    )
    if shipment is None:
        return None
    t = track(db, shipment, "public")
    listing = shipment.listing
    events = db.execute(
        select(ShipmentEvent.status, ShipmentEvent.created_at)
        .where(
            ShipmentEvent.shipment_id == shipment.id,
            ShipmentEvent.kind == "status",
            ShipmentEvent.status.not_in(["new_order", "awaiting_quotation", "quotation_received", "disputed"]),
        )
        .order_by(ShipmentEvent.created_at)
    )
    name = (lambda x: x.name_en) if lang == "en" else (lambda x: x.name_pl)
    ends = [lonlat(listing.origin.point), lonlat(listing.destination.point)]
    status = shipment.status if shipment.status != "disputed" else shipment.status_before_dispute
    return PublicTracking(
        reference=shipment.reference,
        status=status,
        origin=name(listing.origin),
        destination=name(listing.destination),
        origin_country=listing.origin.country,
        destination_country=listing.destination.country,
        scheduled_delivery=shipment.scheduled_delivery,
        eta=t.eta,
        delivered_at=shipment.delivered_at,
        progress=t.progress,
        position=t.position,
        origin_point=ends[0][::-1],
        destination_point=ends[1][::-1],
        milestones=[{"status": s, "at": at} for s, at in events],
        contains_simulated_data=shipment.customer.is_synthetic,
    )
