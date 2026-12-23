"""Shared response shapes."""

import uuid
from decimal import Decimal
from typing import Annotated, Literal

from geoalchemy2 import WKBElement
from geoalchemy2.shape import to_shape
from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, model_validator

Currency = Literal["PLN", "EUR", "GBP", "USD", "CZK", "SEK"]
# Amounts are Decimal internally and JSON numbers on the wire.
Num = Annotated[Decimal, PlainSerializer(float, return_type=float, when_used="json")]


class Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class In(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


def lonlat(point: WKBElement | None) -> tuple[float, float] | None:
    if point is None:
        return None
    shape = to_shape(point)
    return shape.x, shape.y


def wkt_point(lat: float, lon: float) -> str:
    return f"SRID=4326;POINT({lon} {lat})"


class LocationOut(Out):
    id: uuid.UUID
    name_pl: str
    name_en: str
    country: str
    region: str | None
    kind: str
    address: str | None
    lat: float
    lon: float

    @model_validator(mode="before")
    @classmethod
    def unpack_point(cls, value):
        if isinstance(value, dict) or value is None:
            return value
        lon, lat = lonlat(value.point)
        return {f: getattr(value, f) for f in ("id", "name_pl", "name_en", "country", "region", "kind", "address")} | {
            "lat": lat,
            "lon": lon,
        }


class CompanyRef(Out):
    id: uuid.UUID
    legal_name: str
    country: str
    city: str
    verification: str
    is_synthetic: bool


class Page(BaseModel):
    limit: int = Field(50, ge=1, le=200)
    offset: int = Field(0, ge=0)
