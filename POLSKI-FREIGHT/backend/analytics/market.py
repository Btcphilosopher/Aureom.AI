"""Market aggregates shared by the analytics API and the assistant."""

import datetime as dt
import uuid

import pandas as pd
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.analytics.models import observations
from backend.companies.performance import performance
from backend.core.db import now
from backend.core.models import (
    CargoListing,
    Carrier,
    Company,
    ListingStatus,
    Location,
    VehicleAvailability,
    Verification,
)


class Lane(BaseModel):
    origin: str
    destination: str
    orders: int
    tonnes: float
    rate_eur_km: float


class Lanes(BaseModel):
    lanes: list[Lane]
    since: dt.date | None
    until: dt.date | None
    sources: list[str]


class Balance(BaseModel):
    place: str
    country: str
    inbound: int
    outbound: int


class Region(BaseModel):
    region: str
    country: str
    cargo: int
    vehicles: int
    ratio: float


class Ranked(BaseModel):
    company_id: uuid.UUID
    name: str
    score: float
    shipments: int
    on_time: float


def _recent(db: Session, days: int) -> pd.DataFrame:
    frame = observations(db)[1]
    return frame[frame["observed_on"] > frame["observed_on"].max() - pd.Timedelta(days=days)] if len(frame) else frame


def sources(db: Session) -> list[str]:
    return sorted(observations(db)[1]["source"].unique())


def lanes(db: Session, days: int) -> Lanes:
    recent = _recent(db, days)
    if recent.empty:
        return Lanes(lanes=[], since=None, until=None, sources=[])
    grouped = (
        recent.groupby(["origin_name", "destination_name"])
        .agg(
            orders=("price_eur", "size"), kg=("weight_kg", "sum"), price=("price_eur", "sum"), km=("distance_km", "sum")
        )
        .reset_index()
    )
    grouped = grouped.sort_values(["orders", "kg"], ascending=False).head(50)
    return Lanes(
        lanes=[
            Lane(
                origin=r.origin_name,
                destination=r.destination_name,
                orders=r.orders,
                tonnes=round(r.kg / 1000, 1),
                rate_eur_km=round(r.price / r.km, 3),
            )
            for r in grouped.itertuples()
        ],
        since=recent["observed_on"].min().date(),
        until=recent["observed_on"].max().date(),
        sources=sorted(recent["source"].unique()),
    )


def imbalance(db: Session, days: int) -> list[Balance]:
    recent = _recent(db, days)
    outbound = recent.groupby(["origin_name", "origin_country"]).size()
    inbound = recent.groupby(["destination_name", "destination_country"]).size()
    return [
        Balance(
            place=place,
            country=country,
            inbound=int(inbound.get((place, country), 0)),
            outbound=int(outbound.get((place, country), 0)),
        )
        for place, country in sorted(set(outbound.index) | set(inbound.index))
    ]


def regional_balance(db: Session) -> list[Region]:
    """Open loads and open vehicles per region right now, scarcest first."""
    cargo = db.execute(
        select(Location.region, Location.country, func.count())
        .join(CargoListing, CargoListing.origin_id == Location.id)
        .where(CargoListing.status == ListingStatus.open, CargoListing.collect_at > now())
        .group_by(Location.region, Location.country)
    ).all()
    start = func.coalesce(VehicleAvailability.next_location_id, VehicleAvailability.current_location_id)
    vehicles = db.execute(
        select(Location.region, Location.country, func.count())
        .join(VehicleAvailability, Location.id == start)
        .where(VehicleAvailability.status == ListingStatus.open, VehicleAvailability.available_until > now())
        .group_by(Location.region, Location.country)
    ).all()
    loads, trucks = {(r, c): n for r, c, n in cargo}, {(r, c): n for r, c, n in vehicles}
    rows = [
        Region(
            region=r or c,
            country=c,
            cargo=loads.get((r, c), 0),
            vehicles=trucks.get((r, c), 0),
            ratio=round((loads.get((r, c), 0) + 1) / (trucks.get((r, c), 0) + 1), 2),
        )
        for r, c in loads.keys() | trucks.keys()
    ]
    return sorted(rows, key=lambda x: (-x.ratio, -x.cargo, x.region))


def carrier_ranking(db: Session) -> list[Ranked]:
    names = dict(
        db.execute(
            select(Company.id, Company.legal_name).join(Carrier).where(Company.verification == Verification.verified)
        ).all()
    )
    ranked = [
        Ranked(
            company_id=c,
            name=names[c],
            score=p.score,
            shipments=p.shipments,
            on_time=p.components["delivery_punctuality"],
        )
        for c, p in performance(db, list(names)).items()
        if p.shipments
    ]
    return sorted(ranked, key=lambda r: -r.score)
