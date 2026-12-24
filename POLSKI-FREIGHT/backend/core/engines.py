"""Client for the Rust matching and route engines.

The engines are the single source of distances and scores. When one is down the API
says so (503) instead of substituting a different calculation.
"""

import functools
from typing import Any

import httpx

from backend.core.config import settings
from backend.core.errors import ApiError
from backend.core.models import Vehicle, VehicleType
from backend.core.schemas import lonlat

_client = httpx.Client(timeout=20)

# Planning defaults per vehicle type:
# consumption l/100 km, running cost EUR/km, payload kg, volume m3, pallet places, gross t
DEFAULTS = {
    VehicleType.curtainsider: (28.0, 0.28, 24000, 92, 33, 40.0),
    VehicleType.refrigerated: (31.0, 0.36, 22000, 86, 33, 40.0),
    VehicleType.flatbed: (30.0, 0.30, 24500, 80, 0, 40.0),
    VehicleType.tanker: (31.0, 0.40, 25000, 32, 0, 40.0),
    VehicleType.box_truck: (20.0, 0.22, 6000, 42, 18, 12.0),
    VehicleType.van: (11.0, 0.14, 1200, 14, 5, 3.5),
    VehicleType.container: (29.0, 0.29, 26000, 67, 25, 40.0),
    VehicleType.specialised: (38.0, 0.55, 30000, 90, 0, 44.0),
}


def _post(base: str, path: str, payload: dict[str, Any]) -> dict[str, Any]:
    try:
        response = _client.post(base + path, json=payload)
    except httpx.HTTPError:
        raise ApiError(503, "engine_unavailable") from None
    if response.status_code == 422:
        error = (
            response.json().get("error")
            if response.headers.get("content-type", "").startswith("application/json")
            else None
        )
        raise ApiError(422, "no_route", error)
    if response.status_code != 200:
        raise ApiError(503, "engine_unavailable")
    return response.json()


def road_profile(vehicle: Vehicle | None = None, kind: VehicleType | None = None) -> dict[str, float]:
    if vehicle is not None:
        return {
            "gross_weight_t": float(vehicle.gross_weight_t),
            "height_m": float(vehicle.height_m),
            "euro_class": vehicle.euro_class,
        }
    gross = DEFAULTS[kind or VehicleType.curtainsider][5]
    return {"gross_weight_t": gross, "height_m": 2.7 if gross <= 3.5 else 4.0, "euro_class": 6}


def plan_route(
    points: list[tuple[float, float]], road: dict | None = None, costs: dict | None = None
) -> dict[str, dict]:
    """Fastest, shortest and cheapest options. Points are (lat, lon)."""
    payload: dict[str, Any] = {"points": [{"lat": lat, "lon": lon} for lat, lon in points]}
    if road:
        payload["vehicle"] = road
    if costs:
        payload["costs"] = costs
    options = _post(settings().route_engine_url, "/plan", payload)["options"]
    return {o["objective"]: o for o in options}


@functools.lru_cache(maxsize=4096)
def _cached(points: tuple[tuple[float, float], ...], road: tuple[tuple[str, float], ...]) -> dict[str, dict]:
    return plan_route(list(points), dict(road))


def fastest(origin, destination, vehicle: Vehicle | None = None, kind: VehicleType | None = None) -> dict:
    """Fastest route between two Location rows. The network is static, so results are cached."""
    points = tuple((round(lat, 5), round(lon, 5)) for lon, lat in (lonlat(origin.point), lonlat(destination.point)))
    return _cached(points, tuple(sorted(road_profile(vehicle, kind).items())))["fastest"]


def optimise_stops(payload: dict[str, Any]) -> dict[str, Any]:
    return _post(settings().route_engine_url, "/optimise", payload)


def match(payload: dict[str, Any]) -> list[dict[str, Any]]:
    return _post(settings().matching_engine_url, "/match", payload)["results"]
