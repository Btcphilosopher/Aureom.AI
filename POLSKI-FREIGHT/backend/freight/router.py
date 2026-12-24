"""Freight exchange: locations, available cargo, available vehicles, offers and contracts."""

import datetime as dt
import uuid
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import Field
from sqlalchemy import case, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased, selectinload

from backend.companies.performance import performance
from backend.core.db import now
from backend.core.deps import Db, Me, Principal, audit, notify, require
from backend.core.engines import fastest
from backend.core.errors import ApiError, not_found
from backend.core.events import publish
from backend.core.models import (
    CargoListing,
    Carrier,
    Company,
    FreightContract,
    FreightOffer,
    FreightOrder,
    ListingStatus,
    Location,
    LocationKind,
    OfferEvent,
    OfferStatus,
    Party,
    PricingModel,
    RateCard,
    RevenueStream,
    Shipment,
    ShipmentStatus,
    Vehicle,
    VehicleAvailability,
    VehicleStatus,
    VehicleType,
)
from backend.core.money import Fx
from backend.core.schemas import In, LocationOut, Page, wkt_point
from backend.core.security import reference
from backend.finance.fees import charge
from backend.freight.contracts import Authorisation, check_carrier, conclude, lock_open_listing, withdraw_listing
from backend.freight.schemas import (
    AvailabilityIn,
    AvailabilityOut,
    CargoIn,
    CargoOut,
    ContractOut,
    CounterIn,
    OfferEventOut,
    OfferIn,
    OfferOut,
)
from backend.pricing.model import total_price
from backend.shipments.lifecycle import record, transition

router = APIRouter(tags=["freight exchange"])
ACTIVE = (OfferStatus.submitted, OfferStatus.countered)
Pagination = Annotated[Page, Depends()]


# ---------------------------------------------------------------- locations


class LocationIn(In):
    name: str = Field(min_length=2, max_length=160)
    country: str = Field(pattern=r"^[A-Z]{2}$")
    region: str | None = Field(None, max_length=80)
    kind: Literal["site", "distribution_centre"] = "site"
    address: str | None = Field(None, max_length=300)
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)


def visible_location(db: Session, location_id: uuid.UUID, me: Principal) -> Location:
    row = db.get(Location, location_id)
    if row is None or row.company_id not in (None, me.company.id):
        raise not_found()
    return row


@router.get("/locations")
def locations(
    db: Db,
    me: Me,
    q: Annotated[str | None, Query(max_length=100)] = None,
    country: str | None = None,
    kind: LocationKind | None = None,
) -> list[LocationOut]:
    query = select(Location).where(or_(Location.company_id.is_(None), Location.company_id == me.company.id))
    if q:
        query = query.where(
            or_(Location.name_pl.icontains(q, autoescape=True), Location.name_en.icontains(q, autoescape=True))
        )
    if country:
        query = query.where(Location.country == country)
    if kind:
        query = query.where(Location.kind == kind)
    return db.scalars(query.order_by(Location.country != "PL", Location.name_pl).limit(500))


@router.post("/locations", status_code=201)
def add_location(body: LocationIn, db: Db, me: Principal = require("locations:write")) -> LocationOut:
    row = Location(
        name_pl=body.name,
        name_en=body.name,
        country=body.country,
        region=body.region,
        address=body.address,
        kind=LocationKind(body.kind),
        point=wkt_point(body.lat, body.lon),
        company_id=me.company.id,
    )
    db.add(row)
    db.flush()
    db.refresh(row)
    return row


# ---------------------------------------------------------------- available cargo


def _price_listing(db: Session, listing: CargoListing) -> None:
    listing.price = total_price(
        listing.pricing_model,
        listing.unit_rate,
        listing.price,
        distance_km=listing.distance_km,
        weight_kg=listing.weight_kg,
        pallets=listing.pallets,
        volume_m3=listing.volume_m3,
    )
    if listing.instant_booking and listing.price is None:
        raise ApiError(422, "validation_error", "price")


def _publish_listing(db: Session, listing: CargoListing, me: Principal) -> None:
    if listing.collect_at <= now():
        raise ApiError(422, "validation_error", "collect_at")
    listing.status = ListingStatus.open
    db.flush()
    shipment = Shipment(
        reference=reference("S"),
        listing_id=listing.id,
        customer_id=listing.company_id,
        scheduled_collection=listing.collect_at,
        scheduled_delivery=listing.deliver_by,
    )
    db.add(shipment)
    db.flush()
    record(db, shipment, "status", me, status=ShipmentStatus.new_order)
    transition(db, shipment, ShipmentStatus.awaiting_quotation, me)
    if listing.premium:
        charge(db, RevenueStream.premium_listing, me.company)
    audit(
        db,
        me,
        "cargo.published",
        "cargo_listing",
        listing.id,
        reference=listing.reference,
        price=listing.price,
        currency=listing.currency,
    )


@router.post("/cargo", status_code=201)
def create_cargo(body: CargoIn, db: Db, me: Principal = require("cargo:write")) -> CargoOut:
    if not body.draft and me.company.verification != "verified":
        raise ApiError(403, "company_not_verified")
    origin, destination = visible_location(db, body.origin_id, me), visible_location(db, body.destination_id, me)
    listing = CargoListing(
        **body.model_dump(exclude={"draft", "vehicle_types"}),
        vehicle_types=[t.value for t in body.vehicle_types],
        reference=reference("L"),
        company_id=me.company.id,
        created_by=me.user.id,
        status=ListingStatus.draft,
    )
    kind = body.vehicle_types[0] if body.vehicle_types else None
    listing.distance_km = Decimal(str(fastest(origin, destination, kind=kind)["km"]))
    _price_listing(db, listing)
    db.add(listing)
    if not body.draft:
        _publish_listing(db, listing, me)
    db.flush()
    db.refresh(listing)
    return listing


@router.post("/cargo/{listing_id}/publish")
def publish_cargo(listing_id: uuid.UUID, db: Db, me: Principal = require("cargo:write", verified=True)) -> CargoOut:
    listing = db.scalar(
        select(CargoListing)
        .where(CargoListing.id == listing_id, CargoListing.company_id == me.company.id)
        .with_for_update(of=CargoListing)
    )
    if listing is None:
        raise not_found()
    if listing.status != ListingStatus.draft:
        raise ApiError(409, "conflict")
    _publish_listing(db, listing, me)
    return listing


@router.put("/cargo/{listing_id}")
def edit_cargo(listing_id: uuid.UUID, body: CargoIn, db: Db, me: Principal = require("cargo:write")) -> CargoOut:
    """Allowed until the first offer, so no carrier's quotation refers to changed cargo."""
    listing = db.scalar(
        select(CargoListing)
        .where(CargoListing.id == listing_id, CargoListing.company_id == me.company.id)
        .with_for_update(of=CargoListing)
    )
    if listing is None:
        raise not_found()
    if listing.status not in (ListingStatus.draft, ListingStatus.open):
        raise ApiError(409, "listing_not_open")
    if db.scalar(select(FreightOffer.id).where(FreightOffer.listing_id == listing.id).limit(1)):
        raise ApiError(409, "listing_locked")
    origin, destination = visible_location(db, body.origin_id, me), visible_location(db, body.destination_id, me)
    for field, value in body.model_dump(exclude={"draft"}, mode="python").items():
        setattr(listing, field, [str(v) for v in value] if field == "vehicle_types" else value)
    listing.distance_km = Decimal(str(fastest(origin, destination)["km"]))
    _price_listing(db, listing)
    if shipment := db.scalar(select(Shipment).where(Shipment.listing_id == listing.id)):
        shipment.scheduled_collection, shipment.scheduled_delivery = body.collect_at, body.deliver_by
    audit(db, me, "cargo.updated", "cargo_listing", listing.id, price=listing.price)
    db.flush()
    db.refresh(listing)
    return listing


@router.post("/cargo/{listing_id}/withdraw", status_code=204)
def withdraw_cargo(listing_id: uuid.UUID, db: Db, me: Principal = require("cargo:write", "platform:admin")) -> None:
    listing = db.scalar(select(CargoListing).where(CargoListing.id == listing_id).with_for_update(of=CargoListing))
    if listing is None or (listing.company_id != me.company.id and not me.is_admin):
        raise not_found()
    if listing.status not in (ListingStatus.open, ListingStatus.draft):
        raise ApiError(409, "listing_not_open")
    withdraw_listing(db, listing, me, ListingStatus.withdrawn)
    audit(db, me, "cargo.withdrawn", "cargo_listing", listing.id)


CargoSort = Literal["newest", "collection", "price", "rate_per_km", "distance"]


@router.get("/cargo")
def search_cargo(
    db: Db,
    page: Pagination,
    me: Principal = require("market:read"),
    mine: bool = False,
    origin_country: str | None = None,
    destination_country: str | None = None,
    near_id: uuid.UUID | None = None,
    radius_km: Annotated[int, Query(ge=1, le=1500)] = 150,
    vehicle_type: VehicleType | None = None,
    max_weight_kg: int | None = None,
    collect_from: dt.datetime | None = None,
    collect_until: dt.datetime | None = None,
    min_price_eur: float | None = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
    status: ListingStatus | None = None,
    sort: CargoSort = "newest",
) -> list[CargoOut]:
    origin, destination = aliased(Location), aliased(Location)
    price_eur = CargoListing.price * case(Fx(db).table("EUR"), value=CargoListing.currency)
    query = (
        select(CargoListing)
        .join(origin, CargoListing.origin_id == origin.id)
        .join(destination, CargoListing.destination_id == destination.id)
        .options(selectinload(CargoListing.company))
    )
    if mine:
        query = query.where(CargoListing.company_id == me.company.id)
        if status:
            query = query.where(CargoListing.status == status)
    else:
        query = query.where(CargoListing.status == ListingStatus.open, CargoListing.collect_at > now())
    if origin_country:
        query = query.where(origin.country == origin_country)
    if destination_country:
        query = query.where(destination.country == destination_country)
    if near_id:
        near = visible_location(db, near_id, me)
        query = query.where(func.ST_DWithin(origin.point, near.point, radius_km * 1000))
    if vehicle_type:
        query = query.where(
            or_(CargoListing.vehicle_types == [], CargoListing.vehicle_types.contains([vehicle_type.value]))
        )
    if max_weight_kg:
        query = query.where(CargoListing.weight_kg <= max_weight_kg)
    if collect_from:
        query = query.where(CargoListing.collect_at >= collect_from)
    if collect_until:
        query = query.where(CargoListing.collect_at <= collect_until)
    if min_price_eur:
        query = query.where(price_eur >= min_price_eur)
    if q:
        query = query.where(
            or_(
                CargoListing.description.icontains(q, autoescape=True),
                CargoListing.reference.icontains(q, autoescape=True),
            )
        )
    order = {
        "newest": CargoListing.created_at.desc(),
        "collection": CargoListing.collect_at,
        "price": price_eur.desc().nulls_last(),
        "rate_per_km": (price_eur / func.nullif(CargoListing.distance_km, 0)).desc().nulls_last(),
        "distance": CargoListing.distance_km,
    }[sort]
    # Promotion counts on the exchange. In a company's own list, what still needs attention comes first.
    first = (CargoListing.status == ListingStatus.open) if mine else CargoListing.premium
    rows = db.scalars(query.order_by(first.desc(), order, CargoListing.id).limit(page.limit).offset(page.offset)).all()
    out = [CargoOut.model_validate(r) for r in rows]
    if mine and rows:
        counts = dict(
            db.execute(
                select(FreightOffer.listing_id, func.count())
                .where(FreightOffer.listing_id.in_([r.id for r in rows]), FreightOffer.status.in_(ACTIVE))
                .group_by(FreightOffer.listing_id)
            ).all()
        )
        for item in out:
            item.active_offers = counts.get(item.id, 0)
    return out


def readable_listing(db: Session, listing_id: uuid.UUID, me: Principal) -> CargoListing:
    listing = db.get(CargoListing, listing_id)
    if listing is None:
        raise not_found()
    if listing.status != ListingStatus.open and listing.company_id != me.company.id and not me.is_admin:
        involved = db.scalar(
            select(FreightOffer.id)
            .where(FreightOffer.listing_id == listing.id, FreightOffer.carrier_id == me.company.id)
            .limit(1)
        )
        contracted = db.scalar(
            select(FreightContract.id).where(
                FreightContract.listing_id == listing.id, FreightContract.carrier_id == me.company.id
            )
        )
        if not (involved or contracted):
            raise not_found()
    return listing


@router.get("/cargo/{listing_id}")
def get_cargo(listing_id: uuid.UUID, db: Db, me: Principal = require("market:read")) -> CargoOut:
    return readable_listing(db, listing_id, me)


# ---------------------------------------------------------------- available vehicles


@router.post("/capacity", status_code=201)
def advertise_vehicle(
    body: AvailabilityIn, db: Db, me: Principal = require("capacity:write", verified=True)
) -> AvailabilityOut:
    vehicle = db.get(Vehicle, body.vehicle_id)
    if vehicle is None or vehicle.company_id != me.company.id:
        raise not_found()
    if vehicle.status in (VehicleStatus.maintenance, VehicleStatus.inactive):
        raise ApiError(409, "vehicle_unsuitable", "status")
    if body.available_until <= max(body.available_from, now()):
        raise ApiError(422, "validation_error", "available_until")
    check_carrier(db, me.company, body.available_from.date())
    for location in (body.current_location_id, body.next_location_id, body.destination_id):
        if location:
            visible_location(db, location, me)
    if (body.available_weight_kg or 0) > vehicle.capacity_kg or (body.available_volume_m3 or 0) > vehicle.volume_m3:
        raise ApiError(422, "vehicle_unsuitable", "capacity")
    row = VehicleAvailability(
        **body.model_dump(exclude={"available_weight_kg", "available_volume_m3"}),
        available_weight_kg=body.available_weight_kg or vehicle.capacity_kg,
        available_volume_m3=body.available_volume_m3 or vehicle.volume_m3,
        reference=reference("V"),
        company_id=me.company.id,
    )
    db.add(row)
    db.flush()
    if body.premium:
        charge(db, RevenueStream.premium_listing, me.company)
    audit(db, me, "capacity.advertised", "vehicle_availability", row.id, vehicle=vehicle.registration)
    db.refresh(row)
    return row


@router.get("/capacity")
def search_capacity(
    db: Db,
    page: Pagination,
    me: Principal = require("market:read"),
    mine: bool = False,
    near_id: uuid.UUID | None = None,
    radius_km: Annotated[int, Query(ge=1, le=1500)] = 150,
    towards_country: str | None = None,
    vehicle_type: VehicleType | None = None,
    min_weight_kg: int | None = None,
    available_by: dt.datetime | None = None,
) -> list[AvailabilityOut]:
    start = aliased(Location)
    query = (
        select(VehicleAvailability)
        .options(selectinload(VehicleAvailability.company))
        .join(
            start,
            start.id == func.coalesce(VehicleAvailability.next_location_id, VehicleAvailability.current_location_id),
        )
        .where(VehicleAvailability.status == ListingStatus.open, VehicleAvailability.available_until > now())
    )
    if mine:
        query = query.where(VehicleAvailability.company_id == me.company.id)
    if near_id:
        query = query.where(func.ST_DWithin(start.point, visible_location(db, near_id, me).point, radius_km * 1000))
    if towards_country:
        goal = aliased(Location)
        query = query.outerjoin(goal, goal.id == VehicleAvailability.destination_id).where(
            or_(goal.country == towards_country, VehicleAvailability.preferred_countries.contains([towards_country]))
        )
    if vehicle_type:
        query = query.join(Vehicle, Vehicle.id == VehicleAvailability.vehicle_id).where(Vehicle.type == vehicle_type)
    if min_weight_kg:
        query = query.where(VehicleAvailability.available_weight_kg >= min_weight_kg)
    if available_by:
        query = query.where(VehicleAvailability.available_from <= available_by)
    return db.scalars(
        query.order_by(VehicleAvailability.premium.desc(), VehicleAvailability.available_from)
        .limit(page.limit)
        .offset(page.offset)
    )


@router.delete("/capacity/{availability_id}", status_code=204)
def withdraw_capacity(
    availability_id: uuid.UUID, db: Db, me: Principal = require("capacity:write", "platform:admin")
) -> None:
    row = db.get(VehicleAvailability, availability_id)
    if row is None or (row.company_id != me.company.id and not me.is_admin):
        raise not_found()
    row.status = ListingStatus.withdrawn
    audit(db, me, "capacity.withdrawn", "vehicle_availability", row.id)


# ---------------------------------------------------------------- offers and negotiation


def _history(db: Session, offer: FreightOffer, me: Principal, action: str) -> None:
    db.add(
        OfferEvent(
            offer_id=offer.id,
            actor_company_id=me.company.id,
            actor_user_id=me.user.id,
            action=action,
            price=offer.price,
            currency=offer.currency,
            terms={
                "collect_at": offer.collect_at.isoformat(),
                "deliver_at": offer.deliver_at.isoformat(),
                "conditions": offer.conditions,
                "pricing_model": offer.pricing_model,
            },
        )
    )
    audit(db, me, f"offer.{action}", "freight_offer", offer.id, price=offer.price, currency=offer.currency)
    publish(
        db,
        {offer.carrier_id, offer.listing.company_id},
        {"type": "offer", "action": action, "offer_id": offer.id, "listing_id": offer.listing_id},
    )


def _present(db: Session, offers: list[FreightOffer]) -> list[OfferOut]:
    fx, scores = Fx(db), performance(db, {o.carrier_id for o in offers})
    carriers = {c.company_id: c for c in db.scalars(select(Carrier).where(Carrier.company_id.in_(scores)))}
    out = []
    for o in offers:
        listing, carrier, score = o.listing, carriers[o.carrier_id], scores[o.carrier_id]
        eur = float(fx.convert(o.price, o.currency, "EUR"))
        fields = {f: getattr(o, f) for f in OfferOut.model_fields if hasattr(o, f)}
        out.append(
            OfferOut(
                **fields,
                listing_reference=listing.reference,
                lane=f"{listing.origin.name_pl} → {listing.destination.name_pl}",
                price_eur=eur,
                price_per_km_eur=round(eur / float(listing.distance_km), 3) if listing.distance_km else None,
                carrier_score=score.score,
                carrier_shipments=score.shipments,
                insurance_amount=carrier.insurance_amount,
                insurance_currency=carrier.insurance_currency,
                insurance_valid_until=carrier.insurance_valid_until,
                licence_valid_until=carrier.licence_valid_until,
            )
        )
    return out


@router.post("/cargo/{listing_id}/offers", status_code=201)
def submit_offer(
    listing_id: uuid.UUID, body: OfferIn, db: Db, me: Principal = require("offers:submit", verified=True)
) -> OfferOut:
    listing = lock_open_listing(db, listing_id)
    if listing.company_id == me.company.id:
        raise ApiError(403, "own_listing")
    at_listed_price = body.price is None and body.unit_rate is None
    if at_listed_price and listing.price is None:
        raise ApiError(422, "validation_error", "price")
    collect_at, deliver_at = body.collect_at or listing.collect_at, body.deliver_at or listing.deliver_by
    if not now() < collect_at < deliver_at:
        raise ApiError(422, "validation_error", "collect_at")
    check_carrier(db, me.company, deliver_at.date())
    if body.vehicle_id:
        vehicle = db.get(Vehicle, body.vehicle_id)
        if vehicle is None or vehicle.company_id != me.company.id:
            raise not_found()
    model = listing.pricing_model if at_listed_price else body.pricing_model or PricingModel.negotiated
    unit_rate = listing.unit_rate if at_listed_price else body.unit_rate
    minimum = Decimal(0)
    if model == PricingModel.contract and not at_listed_price:
        # The agreed rate card decides; a caller cannot put its own number in its place.
        card = db.scalar(
            select(RateCard)
            .where(
                RateCard.shipper_id == listing.company_id,
                RateCard.carrier_id == me.company.id,
                RateCard.origin_country == listing.origin.country,
                RateCard.destination_country == listing.destination.country,
                RateCard.valid_from <= collect_at.date(),
                RateCard.valid_until >= collect_at.date(),
            )
            .limit(1)
        )
        if card is None:
            raise ApiError(422, "validation_error", "rate_card")
        unit_rate, minimum = card.rate_per_km, card.minimum_charge
        body.currency = card.currency
    price = (
        listing.price
        if at_listed_price
        else total_price(
            model,
            unit_rate,
            body.price,
            distance_km=listing.distance_km,
            weight_kg=listing.weight_kg,
            pallets=listing.pallets,
            volume_m3=listing.volume_m3,
        )
    )
    if price is None:
        raise ApiError(422, "validation_error", "unit_rate")
    offer = FreightOffer(
        listing_id=listing.id,
        carrier_id=me.company.id,
        vehicle_id=body.vehicle_id,
        pricing_model=model,
        price=max(price, minimum),
        unit_rate=unit_rate,
        currency=listing.currency if at_listed_price else body.currency or listing.currency,
        collect_at=collect_at,
        deliver_at=deliver_at,
        conditions=body.conditions,
        carrier_user_id=me.user.id,
        valid_until=now() + dt.timedelta(hours=body.valid_hours),
    )
    try:
        with db.begin_nested():
            db.add(offer)
    except IntegrityError:
        raise ApiError(409, "offer_exists") from None
    db.refresh(offer)
    _history(db, offer, me, "accepted_listed_price" if at_listed_price else "submitted")
    # Instant booking is the shipper's advance consent to its own advertised terms, nothing else.
    as_listed = (collect_at, deliver_at) == (listing.collect_at, listing.deliver_by) and not body.conditions
    if at_listed_price and listing.instant_booking and as_listed:
        conclude(
            db,
            listing,
            me.company,
            price=offer.price,
            currency=offer.currency,
            pricing_model=model,
            collect_at=collect_at,
            deliver_at=deliver_at,
            conditions=None,
            basis="instant_booking",
            actor=me,
            offer=offer,
            shipper_auth=Authorisation(listing.created_by, listing.created_at),
            carrier_auth=Authorisation(me.user.id, now()),
        )
    else:
        shipment = db.scalar(select(Shipment).where(Shipment.listing_id == listing.id))
        if shipment.status == ShipmentStatus.awaiting_quotation:
            transition(db, shipment, ShipmentStatus.quotation_received, me)
        notify(
            db,
            listing.company_id,
            "offer_received",
            listing=listing.reference,
            price=offer.price,
            currency=offer.currency,
        )
    return _present(db, [offer])[0]


@router.get("/cargo/{listing_id}/offers")
def listing_offers(
    listing_id: uuid.UUID, db: Db, me: Principal = require("offers:award", "offers:submit", "platform:admin")
) -> list[OfferOut]:
    """The shipper compares every quotation; a carrier sees only its own."""
    listing = readable_listing(db, listing_id, me)
    query = select(FreightOffer).where(FreightOffer.listing_id == listing_id)
    if listing.company_id != me.company.id and not me.is_admin:
        query = query.where(FreightOffer.carrier_id == me.company.id)
    return _present(db, list(db.scalars(query.order_by(FreightOffer.created_at))))


@router.get("/offers")
def my_offers(
    db: Db,
    page: Pagination,
    me: Principal = require("offers:submit", "offers:award"),
    status: OfferStatus | None = None,
) -> list[OfferOut]:
    query = (
        select(FreightOffer)
        .join(CargoListing)
        .where(or_(FreightOffer.carrier_id == me.company.id, CargoListing.company_id == me.company.id))
    )
    if status:
        query = query.where(FreightOffer.status == status)
    return _present(
        db, list(db.scalars(query.order_by(FreightOffer.created_at.desc()).limit(page.limit).offset(page.offset)))
    )


def _negotiable(db: Session, offer_id: uuid.UUID, me: Principal) -> tuple[FreightOffer, Party]:
    """Locks listing then offer, in that order everywhere, and works out which side the caller is on."""
    listing_id = db.scalar(select(FreightOffer.listing_id).where(FreightOffer.id == offer_id))
    if listing_id is None:
        raise not_found()
    owner = db.scalar(select(CargoListing.company_id).where(CargoListing.id == listing_id).with_for_update())
    offer = db.scalar(select(FreightOffer).where(FreightOffer.id == offer_id).with_for_update(of=FreightOffer))
    if me.company.id == offer.carrier_id and me.can("offers:submit"):
        side = Party.carrier
    elif me.company.id == owner and me.can("offers:award"):
        side = Party.shipper
    else:
        raise not_found()
    if offer.status not in ACTIVE or offer.valid_until < now():
        raise ApiError(409, "offer_not_open")
    return offer, side


Negotiator = require("offers:submit", "offers:award", verified=True)


@router.post("/offers/{offer_id}/counter")
def counter_offer(offer_id: uuid.UUID, body: CounterIn, db: Db, me: Principal = Negotiator) -> OfferOut:
    offer, side = _negotiable(db, offer_id, me)
    if offer.listing.status != ListingStatus.open:
        raise ApiError(409, "listing_not_open")
    collect_at, deliver_at = body.collect_at or offer.collect_at, body.deliver_at or offer.deliver_at
    if collect_at >= deliver_at:
        raise ApiError(422, "validation_error", "collect_at")
    offer.price, offer.unit_rate, offer.pricing_model = body.price, None, PricingModel.negotiated
    offer.collect_at, offer.deliver_at = collect_at, deliver_at
    offer.conditions = body.conditions if body.conditions is not None else offer.conditions
    offer.status, offer.proposed_by = OfferStatus.countered, side
    offer.valid_until = max(offer.valid_until, now() + dt.timedelta(hours=24))
    if side == Party.carrier:
        offer.carrier_user_id = me.user.id
    else:
        offer.shipper_user_id = me.user.id
    _history(db, offer, me, "countered")
    notify(
        db,
        offer.listing.company_id if side == Party.carrier else offer.carrier_id,
        "offer_countered",
        listing=offer.listing.reference,
        price=offer.price,
        currency=offer.currency,
    )
    return _present(db, [offer])[0]


@router.post("/offers/{offer_id}/accept")
def accept_offer(offer_id: uuid.UUID, db: Db, me: Principal = Negotiator) -> ContractOut:
    """Whoever received the latest terms accepts them; that concludes the contract."""
    offer, side = _negotiable(db, offer_id, me)
    if side == offer.proposed_by:
        raise ApiError(409, "awaiting_other_party")
    listing = lock_open_listing(db, offer.listing_id)
    last = db.scalar(
        select(OfferEvent.created_at)
        .where(OfferEvent.offer_id == offer.id)
        .order_by(OfferEvent.created_at.desc())
        .limit(1)
    )
    mine, theirs = (
        Authorisation(me.user.id, now()),
        Authorisation(offer.carrier_user_id if offer.proposed_by == Party.carrier else offer.shipper_user_id, last),
    )
    _history(db, offer, me, "accepted")
    contract = conclude(
        db,
        listing,
        db.get(Company, offer.carrier_id),
        price=offer.price,
        currency=offer.currency,
        pricing_model=offer.pricing_model,
        collect_at=offer.collect_at,
        deliver_at=offer.deliver_at,
        conditions=offer.conditions,
        basis="award",
        actor=me,
        offer=offer,
        shipper_auth=mine if side == Party.shipper else theirs,
        carrier_auth=mine if side == Party.carrier else theirs,
    )
    return present_contracts(db, [contract])[0]


def _close(db: Session, offer: FreightOffer, me: Principal, status: OfferStatus) -> None:
    offer.status = status
    _history(db, offer, me, status.value)
    db.flush()
    remaining = db.scalar(
        select(func.count())
        .select_from(FreightOffer)
        .where(FreightOffer.listing_id == offer.listing_id, FreightOffer.status.in_(ACTIVE))
    )
    shipment = db.scalar(select(Shipment).where(Shipment.listing_id == offer.listing_id))
    if remaining == 0 and shipment.status == ShipmentStatus.quotation_received:
        transition(db, shipment, ShipmentStatus.awaiting_quotation, me)


@router.post("/offers/{offer_id}/withdraw", status_code=204)
def withdraw_offer(offer_id: uuid.UUID, db: Db, me: Principal = Negotiator) -> None:
    offer, side = _negotiable(db, offer_id, me)
    if side != Party.carrier:
        raise ApiError(403, "forbidden")
    _close(db, offer, me, OfferStatus.withdrawn)
    notify(db, offer.listing.company_id, "offer_withdrawn", listing=offer.listing.reference)


@router.post("/offers/{offer_id}/reject", status_code=204)
def reject_offer(offer_id: uuid.UUID, db: Db, me: Principal = Negotiator) -> None:
    offer, side = _negotiable(db, offer_id, me)
    if side != Party.shipper:
        raise ApiError(403, "forbidden")
    _close(db, offer, me, OfferStatus.rejected)
    notify(db, offer.carrier_id, "offer_rejected", listing=offer.listing.reference)


@router.get("/offers/{offer_id}/history")
def offer_history(offer_id: uuid.UUID, db: Db, me: Me) -> list[OfferEventOut]:
    offer = db.get(FreightOffer, offer_id)
    if offer is None or (me.company.id not in (offer.carrier_id, offer.listing.company_id) and not me.is_admin):
        raise not_found()
    return db.scalars(select(OfferEvent).where(OfferEvent.offer_id == offer_id).order_by(OfferEvent.created_at))


# ---------------------------------------------------------------- contracts


def present_contracts(db: Session, contracts: list[FreightContract]) -> list[ContractOut]:
    ids = [c.id for c in contracts]
    orders = dict(
        db.execute(
            select(FreightOrder.contract_id, FreightOrder.reference).where(FreightOrder.contract_id.in_(ids))
        ).all()
    )
    shipments = {
        r.contract_id: r
        for r in db.execute(
            select(Shipment.contract_id, Shipment.id, Shipment.reference).where(Shipment.contract_id.in_(ids))
        )
    }
    out = []
    for c in contracts:
        item = ContractOut.model_validate(c)
        item.order_reference = orders.get(c.id)
        if s := shipments.get(c.id):
            item.shipment_id, item.shipment_reference = s.id, s.reference
        out.append(item)
    return out


@router.get("/contracts")
def contracts(db: Db, page: Pagination, me: Principal = require("market:read", "finance:read")) -> list[ContractOut]:
    query = select(FreightContract).options(
        selectinload(FreightContract.shipper), selectinload(FreightContract.carrier)
    )
    if not me.is_admin:
        query = query.where(
            or_(FreightContract.shipper_id == me.company.id, FreightContract.carrier_id == me.company.id)
        )
    return present_contracts(
        db, list(db.scalars(query.order_by(FreightContract.created_at.desc()).limit(page.limit).offset(page.offset)))
    )
