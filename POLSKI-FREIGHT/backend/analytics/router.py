import datetime as dt
import uuid
from typing import Annotated, Any

import pandas as pd
from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from backend.analytics import assistant, market
from backend.analytics.models import Forecast, Quality, forecast, observations, price_model
from backend.core.deps import Db, Lang, Principal, require
from backend.core.engines import fastest
from backend.core.errors import not_found
from backend.core.models import Location, VehicleType
from backend.core.schemas import In
from backend.pricing.router import fuel_price

router = APIRouter(prefix="/analytics", tags=["analytics"])
Days = Annotated[int, Query(ge=1, le=730)]


@router.get("/lanes")
def lanes(db: Db, _: Principal = require("analytics:read"), days: Days = 30) -> market.Lanes:
    return market.lanes(db, days)


@router.get("/regions")
def regions(db: Db, _: Principal = require("analytics:read")) -> list[market.Region]:
    return market.regional_balance(db)


@router.get("/imbalance")
def imbalance(db: Db, _: Principal = require("analytics:read"), days: Days = 90) -> list[market.Balance]:
    return sorted(market.imbalance(db, days), key=lambda r: r.outbound - r.inbound)


@router.get("/carriers")
def carriers(db: Db, _: Principal = require("analytics:read")) -> list[market.Ranked]:
    return market.carrier_ranking(db)


class PriceEstimate(BaseModel):
    distance_km: float
    rate_eur_km: float
    price_eur: float
    low_eur: float
    high_eur: float
    drivers: dict[str, float]
    quality: Quality
    assumptions: list[str]


@router.get("/price")
def price(
    origin_id: uuid.UUID,
    destination_id: uuid.UUID,
    db: Db,
    _: Principal = require("analytics:read"),
    vehicle_type: VehicleType = VehicleType.curtainsider,
    weight_kg: Annotated[int, Query(gt=0, le=60000)] = 20000,
) -> PriceEstimate:
    origin, destination = db.get(Location, origin_id), db.get(Location, destination_id)
    if origin is None or destination is None:
        raise not_found()
    km, (fuel, source) = fastest(origin, destination, kind=vehicle_type)["km"], fuel_price(db, origin.country)
    model = price_model(db)
    estimate = model.predict(
        distance_km=km,
        weight_kg=weight_kg,
        fuel_eur_l=fuel,
        origin=origin.country,
        destination=destination.country,
        vehicle_type=vehicle_type,
        on=dt.date.today(),
    )
    return PriceEstimate(
        distance_km=km,
        drivers=model.drivers,
        quality=model.quality,
        **estimate,
        assumptions=[
            f"Diesel at EUR {fuel:.3f}/l ({source}).",
            "The range covers the middle 80 % of errors on held-out data.",
            "A statistical estimate of the market rate, not an offer.",
        ],
    )


class Movements(BaseModel):
    months: list[dict[str, Any]]
    empty_share: float
    sources: list[str]


@router.get("/movements")
def movements(db: Db, _: Principal = require("analytics:read")) -> Movements:
    """Monthly price, fuel, demand and empty running."""
    frame = observations(db)[1]
    if frame.empty:
        return Movements(months=[], empty_share=0, sources=[])
    grouped = frame.groupby(frame["observed_on"].dt.to_period("M")).agg(
        orders=("price_eur", "size"),
        price=("price_eur", "sum"),
        km=("distance_km", "sum"),
        empty=("empty_km", "sum"),
        fuel=("fuel_eur_l", "mean"),
    )
    months = [
        {
            "month": str(p),
            "orders": int(r.orders),
            "rate_eur_km": round(r.price / r.km, 3),
            "fuel_eur_l": round(r.fuel, 3),
            "empty_share": round(r.empty / (r.empty + r.km), 3),
        }
        for p, r in zip(grouped.index, grouped.itertuples(), strict=True)
    ]
    recent = frame[frame["observed_on"] > frame["observed_on"].max() - pd.Timedelta(days=90)]
    return Movements(
        months=months,
        sources=sorted(frame["source"].unique()),
        empty_share=round(
            float(recent["empty_km"].sum() / (recent["empty_km"].sum() + recent["distance_km"].sum())), 3
        ),
    )


@router.get("/forecast")
def demand_forecast(
    db: Db,
    _: Principal = require("analytics:read"),
    weeks: Annotated[int, Query(ge=1, le=26)] = 8,
    origin_country: str | None = None,
    destination_country: str | None = None,
) -> Forecast:
    frame = observations(db)[1]
    if origin_country:
        frame = frame[frame["origin_country"] == origin_country]
    if destination_country:
        frame = frame[frame["destination_country"] == destination_country]
    return forecast(frame, weeks)


class Question(In):
    question: str = Field(min_length=3, max_length=500)


@router.post("/assistant")
def ask(body: Question, db: Db, lang: Lang, me: Principal = require("analytics:read")) -> assistant.Answer:
    return assistant.answer(db, body.question, me, lang)
