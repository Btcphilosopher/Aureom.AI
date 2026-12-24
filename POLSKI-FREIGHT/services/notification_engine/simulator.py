"""Moves demo vehicles along their planned routes.

Only vehicles whose device reference starts with "SIM-" move, and every position is
stored with the source "simulated". It never touches a vehicle with a real device.
"""

import datetime as dt
import math

from geoalchemy2.shape import to_shape
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.core.db import now
from backend.core.models import Route, Shipment, ShipmentStatus, Vehicle
from backend.shipments.tracking import PositionIn, ingest

SPEED_KMH = 74
MAX_GAP = dt.timedelta(minutes=30)


def advance_vehicles(db: Session) -> int:
    rows = db.execute(
        select(Shipment, Route)
        .join(Route, Route.shipment_id == Shipment.id)
        .join(Vehicle, Vehicle.id == Shipment.vehicle_id)
        .where(
            Shipment.status.in_([ShipmentStatus.collected, ShipmentStatus.in_transit]),
            Vehicle.gps_device_ref.startswith("SIM-"),
        )
    ).all()
    positions = []
    for shipment, route in rows:
        line, vehicle = to_shape(route.path), shipment.vehicle
        last = to_shape(vehicle.last_point) if vehicle.last_point is not None else None
        done = line.project(last, normalized=True) if last else 0.0
        elapsed = min(now() - vehicle.last_seen_at, MAX_GAP) if vehicle.last_seen_at else dt.timedelta(0)
        step = SPEED_KMH * elapsed.total_seconds() / 3600 / max(float(route.distance_km), 1)
        # Stops short of the destination: arrival is reported by a person, not by the simulation.
        share = min(done + step, 0.985)
        here, ahead = line.interpolate(share, normalized=True), line.interpolate(min(share + 0.01, 1), normalized=True)
        heading = math.degrees(math.atan2((ahead.x - here.x) * math.cos(math.radians(here.y)), ahead.y - here.y)) % 360
        positions.append(
            PositionIn(
                device_ref=vehicle.gps_device_ref,
                lat=here.y,
                lon=here.x,
                heading=round(heading),
                speed_kmh=SPEED_KMH if share < 0.985 else 0,
                recorded_at=now(),
            )
        )
    return ingest(db, positions, "simulated") if positions else 0
