import datetime as dt
import uuid

from fastapi import APIRouter
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from backend.core.deps import Db, Me, Principal, audit, require
from backend.core.engines import fastest
from backend.core.errors import ApiError, not_found
from backend.core.models import (
    CargoListing,
    Carrier,
    FuelPrice,
    ListingStatus,
    Location,
    RateCard,
    VehicleAvailability,
    VehicleType,
)
from backend.core.money import Fx
from backend.core.schemas import Currency, In, Num, Out
from backend.finance.fees import commission_percent
from backend.pricing.model import Point, PriceInputs, PriceResult, price, simulate

router = APIRouter(prefix="/pricing", tags=["pricing"])


def fuel_price(db: Session, country: str = "PL") -> tuple[float, str]:
    row = db.scalar(select(FuelPrice).where(FuelPrice.country == country).order_by(FuelPrice.valid_on.desc()).limit(1))
    return (float(row.eur_per_litre), row.source) if row else (1.40, "default")


def demand_ratio(db: Session, country: str) -> float:
    """Open cargo per open vehicle leaving a country, with one of each added to steady small counts."""
    cargo = db.scalar(
        select(func.count())
        .select_from(CargoListing)
        .join(Location, CargoListing.origin_id == Location.id)
        .where(CargoListing.status == ListingStatus.open, Location.country == country)
    )
    start = func.coalesce(VehicleAvailability.next_location_id, VehicleAvailability.current_location_id)
    vehicles = db.scalar(
        select(func.count())
        .select_from(VehicleAvailability)
        .join(Location, Location.id == start)
        .where(VehicleAvailability.status == ListingStatus.open, Location.country == country)
    )
    return min(max((cargo + 1) / (vehicles + 1), 0.1), 10)


class QuoteIn(PriceInputs):
    """Give either a distance or two locations; explicit values always win over looked-up ones."""

    distance_km: float | None = Field(None, gt=0, le=10000)
    fuel_eur_l: float | None = Field(None, gt=0, le=10)
    demand_ratio: float | None = Field(None, ge=0.1, le=10)
    marketplace_fee_percent: float | None = Field(None, ge=0, le=50)
    origin_id: uuid.UUID | None = None
    destination_id: uuid.UUID | None = None
    currency: Currency = "EUR"


class QuoteOut(BaseModel):
    inputs: PriceInputs
    result: PriceResult
    currency: str
    suggested_price_in_currency: Num
    price_in_currency: Num
    sources: dict[str, str]


def complete(db: Session, me: Principal, body: QuoteIn) -> tuple[PriceInputs, dict[str, str]]:
    values = body.model_dump(exclude={"origin_id", "destination_id", "currency"}, exclude_none=True)
    sources: dict[str, str] = {}
    country = "PL"
    category = "domestic"
    if body.origin_id and body.destination_id:
        origin, destination = db.get(Location, body.origin_id), db.get(Location, body.destination_id)
        if origin is None or destination is None:
            raise not_found()
        country = origin.country
        category = "domestic" if origin.country == destination.country else "international"
        route = fastest(origin, destination, kind=body.vehicle_type)
        values.setdefault("distance_km", route["km"])
        if "toll_eur" not in body.model_fields_set:
            values["toll_eur"] = route["toll_eur"]
        if body.driving_minutes is None:
            values["driving_minutes"] = route["driving_minutes"]
        sources["route"] = "polski-freight planning network"
    if "distance_km" not in values:
        raise ApiError(422, "validation_error", "distance_km")
    if "fuel_eur_l" not in values:
        values["fuel_eur_l"], sources["fuel"] = fuel_price(db, country)
    if "demand_ratio" not in values:
        values["demand_ratio"] = demand_ratio(db, country)
        sources["demand"] = "open marketplace listings"
    if "marketplace_fee_percent" not in values:
        values["marketplace_fee_percent"] = float(commission_percent(db, me.company.account_type, category))
        sources["marketplace_fee"] = "platform fee rules"
    return PriceInputs(**values), sources


@router.post("/quote")
def quote(body: QuoteIn, db: Db, me: Principal = require("pricing:use")) -> QuoteOut:
    inputs, sources = complete(db, me, body)
    result, fx = price(inputs), Fx(db)
    return QuoteOut(
        inputs=inputs,
        result=result,
        currency=body.currency,
        sources=sources,
        suggested_price_in_currency=fx.convert(result.suggested_price, "EUR", body.currency),
        price_in_currency=fx.convert(result.price, "EUR", body.currency),
    )


@router.post("/simulate")
def simulation(body: QuoteIn, db: Db, me: Principal = require("pricing:use")) -> dict[str, list[Point]]:
    return simulate(complete(db, me, body)[0])


class FxOut(Out):
    base: str
    rates: dict[str, float]
    sources: list[str]


@router.get("/fx")
def fx_rates(db: Db, _: Me) -> FxOut:
    fx = Fx(db)
    return FxOut(base="PLN", rates={k: float(v) for k, v in fx.rates.items()}, sources=fx.sources)


class RateCardIn(In):
    carrier_id: uuid.UUID
    origin_country: str = Field(pattern=r"^[A-Z]{2}$")
    destination_country: str = Field(pattern=r"^[A-Z]{2}$")
    vehicle_type: VehicleType
    rate_per_km: float = Field(gt=0, le=100)
    minimum_charge: float = Field(ge=0)
    currency: Currency = "EUR"
    valid_from: dt.date
    valid_until: dt.date


class RateCardOut(Out):
    id: uuid.UUID
    shipper_id: uuid.UUID
    carrier_id: uuid.UUID
    origin_country: str
    destination_country: str
    vehicle_type: str
    rate_per_km: Num
    minimum_charge: Num
    currency: str
    valid_from: dt.date
    valid_until: dt.date


@router.get("/rate-cards")
def rate_cards(db: Db, me: Principal = require("market:read")) -> list[RateCardOut]:
    return db.scalars(
        select(RateCard)
        .where(or_(RateCard.shipper_id == me.company.id, RateCard.carrier_id == me.company.id))
        .order_by(RateCard.valid_until.desc())
    )


@router.post("/rate-cards", status_code=201)
def add_rate_card(body: RateCardIn, db: Db, me: Principal = require("offers:award", verified=True)) -> RateCardOut:
    if body.valid_until < body.valid_from or db.get(Carrier, body.carrier_id) is None:
        raise ApiError(422, "validation_error")
    card = RateCard(shipper_id=me.company.id, **body.model_dump())
    db.add(card)
    db.flush()
    audit(db, me, "rate_card.added", "rate_card", card.id, rate=body.rate_per_km, currency=body.currency)
    db.refresh(card)
    return card
