"""Freight matching: scoring comes from the Rust engine, decisions from people or their standing rules."""

import uuid
from decimal import Decimal
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased, selectinload

from backend.companies.performance import performance
from backend.core.db import now
from backend.core.deps import Db, Principal, audit, notify, require
from backend.core.engines import match, road_profile
from backend.core.errors import ApiError, not_found
from backend.core.models import (
    CargoListing,
    Carrier,
    Company,
    ListingStatus,
    Location,
    MatchingRule,
    MatchMode,
    MatchProposal,
    Party,
    PricingModel,
    ProposalStatus,
    VehicleAvailability,
    Verification,
)
from backend.core.money import Fx, cents
from backend.core.schemas import In, Num, Out, lonlat
from backend.freight.contracts import Authorisation, conclude, lock_open_listing
from backend.freight.router import readable_listing
from backend.freight.schemas import AvailabilityOut, CargoOut
from backend.pricing.router import fuel_price

router = APIRouter(prefix="/matching", tags=["matching"])
SEARCH_KM = 400


def _at(location: Location) -> dict[str, float]:
    lon, lat = lonlat(location.point)
    return {"lat": lat, "lon": lon}


def cargo_payload(listing: CargoListing, fx: Fx) -> dict[str, Any]:
    return {
        "id": str(listing.id),
        "origin": _at(listing.origin),
        "destination": _at(listing.destination),
        "destination_country": listing.destination.country,
        "collect_at": listing.collect_at.timestamp() / 60,
        "deliver_by": listing.deliver_by.timestamp() / 60,
        "weight_kg": listing.weight_kg,
        "volume_m3": float(listing.volume_m3),
        "pallets": listing.pallets,
        "vehicle_types": listing.vehicle_types,
        "equipment": listing.equipment,
        "temp_min_c": listing.temp_min_c and float(listing.temp_min_c),
        "temp_max_c": listing.temp_max_c and float(listing.temp_max_c),
        "adr": listing.adr_class is not None,
        "price_eur": float(fx.convert(listing.price, listing.currency, "EUR")) if listing.price else None,
    }


def vehicle_payload(a: VehicleAvailability, fx: Fx, score: float | None) -> dict[str, Any]:
    v = a.vehicle
    return {
        "id": str(a.id),
        "vehicle_type": v.type,
        "at": _at(a.start),
        "heading_for": _at(a.destination) if a.destination else None,
        "preferred_countries": a.preferred_countries,
        "available_from": a.available_from.timestamp() / 60,
        "available_until": a.available_until.timestamp() / 60,
        "weight_kg": a.available_weight_kg,
        "volume_m3": float(a.available_volume_m3),
        "pallet_places": v.pallet_places or 0,
        "equipment": v.equipment,
        "temp_min_c": float(v.temp_min_c) if v.temp_min_c is not None else None,
        "temp_max_c": float(v.temp_max_c) if v.temp_max_c is not None else None,
        "consumption_l_100km": float(v.consumption_l_100km),
        "running_cost_eur_km": float(v.running_cost_eur_km),
        "rate_eur_km": float(fx.convert(a.rate_per_km * 100, a.currency, "EUR")) / 100,
        "minimum_charge_eur": float(fx.convert(a.minimum_charge, a.currency, "EUR")),
        "reliability": score,
        "road": road_profile(v),
    }


def _eligible():
    """Open capacity of verified carriers whose licence and insurance are current."""
    return (
        select(VehicleAvailability)
        .options(selectinload(VehicleAvailability.company))
        .join(Company, Company.id == VehicleAvailability.company_id)
        .join(Carrier, Carrier.company_id == Company.id)
        .where(
            VehicleAvailability.status == ListingStatus.open,
            VehicleAvailability.available_until > now(),
            Company.verification == Verification.verified,
            Carrier.licence_valid_until >= func.current_date(),
            Carrier.insurance_valid_until >= func.current_date(),
        )
    )


def score(
    db: Session, listings: list[CargoListing], vehicles: list[VehicleAvailability], limit: int
) -> list[dict[str, Any]]:
    fx, carriers = Fx(db), performance(db, {v.company_id for v in vehicles})
    fuel, _ = fuel_price(db)
    # Without completed work there is nothing to judge, so the engine applies its neutral midpoint.
    known = {c: p.score if p.shipments else None for c, p in carriers.items()}
    return match(
        {
            "cargo": [cargo_payload(x, fx) for x in listings],
            "limit": limit,
            "vehicles": [vehicle_payload(v, fx, known[v.company_id]) for v in vehicles],
            "settings": {"fuel_eur_l": fuel, "max_empty_km": SEARCH_KM},
        }
    )


def candidates_for(db: Session, listing: CargoListing) -> list[VehicleAvailability]:
    start = aliased(Location)
    query = (
        _eligible()
        .join(
            start,
            start.id == func.coalesce(VehicleAvailability.next_location_id, VehicleAvailability.current_location_id),
        )
        .where(
            VehicleAvailability.company_id != listing.company_id,
            VehicleAvailability.available_weight_kg >= listing.weight_kg,
            func.ST_DWithin(start.point, listing.origin.point, SEARCH_KM * 1000),
        )
    )
    return list(db.scalars(query.limit(5000)))


class MatchOut(BaseModel):
    cargo: CargoOut
    vehicle: AvailabilityOut
    score: float
    components: list[dict[str, Any]]
    empty_km: float
    loaded_km: float
    driving_minutes: float
    transit_minutes: float
    slack_minutes: float
    fuel_cost_eur: float
    toll_cost_eur: float
    driver_cost_eur: float
    vehicle_cost_eur: float
    operating_cost_eur: float
    suggested_price_eur: float
    price_basis_eur: float
    estimated_margin_eur: float
    weight_utilisation: float
    volume_utilisation: float


class Matches(BaseModel):
    matches: list[MatchOut]
    considered: int
    excluded: dict[str, int]
    assumptions: dict[str, Any]


def _assumptions(db: Session) -> dict[str, Any]:
    fuel, source = fuel_price(db)
    return {
        "fuel_eur_l": fuel,
        "fuel_source": source,
        "driver_eur_h": 15.0,
        "target_margin": 0.15,
        "max_empty_km": SEARCH_KM,
        "distances": "polski-freight planning network",
        "live_traffic": False,
    }


@router.get("/cargo/{listing_id}")
def vehicles_for_cargo(
    listing_id: uuid.UUID, db: Db, limit: int = 10, me: Principal = require("offers:award", "platform:admin")
) -> Matches:
    listing = readable_listing(db, listing_id, me)
    if listing.company_id != me.company.id and not me.is_admin:
        raise not_found()
    vehicles = candidates_for(db, listing)
    result = score(db, [listing], vehicles, min(max(limit, 1), 50))[0]
    by_id = {str(v.id): v for v in vehicles}
    return Matches(
        matches=[
            MatchOut(
                cargo=CargoOut.model_validate(listing),
                vehicle=AvailabilityOut.model_validate(by_id[m["vehicle_id"]]),
                **m,
            )
            for m in result["matches"]
        ],
        considered=result["considered"],
        excluded=result["excluded"],
        assumptions=_assumptions(db),
    )


@router.get("/capacity/{availability_id}")
def cargo_for_vehicle(
    availability_id: uuid.UUID, db: Db, limit: int = 10, me: Principal = require("offers:submit")
) -> Matches:
    """Work for one vehicle; used after a delivery, this is the search for a return load."""
    vehicle = db.get(VehicleAvailability, availability_id)
    if vehicle is None or vehicle.company_id != me.company.id:
        raise not_found()
    origin = aliased(Location)
    listings = list(
        db.scalars(
            select(CargoListing)
            .options(selectinload(CargoListing.company))
            .join(origin, origin.id == CargoListing.origin_id)
            .where(
                CargoListing.status == ListingStatus.open,
                CargoListing.collect_at > now(),
                CargoListing.company_id != me.company.id,
                CargoListing.weight_kg <= vehicle.available_weight_kg,
                func.ST_DWithin(origin.point, vehicle.start.point, SEARCH_KM * 1000),
            )
            .limit(2000)
        )
    )
    results = score(db, listings, [vehicle], 1) if listings else []
    by_id = {str(x.id): x for x in listings}
    out = AvailabilityOut.model_validate(vehicle)
    found = [
        MatchOut(cargo=CargoOut.model_validate(by_id[m["cargo_id"]]), vehicle=out, **m)
        for r in results
        for m in r["matches"]
    ]
    excluded: dict[str, int] = {}
    for r in results:
        for reason, count in r["excluded"].items():
            excluded[reason] = excluded.get(reason, 0) + count
    return Matches(
        matches=sorted(found, key=lambda m: -m.score)[: min(max(limit, 1), 50)],
        considered=len(listings),
        excluded=excluded,
        assumptions=_assumptions(db),
    )


# ---------------------------------------------------------------- proposals


class ProposalIn(In):
    listing_id: uuid.UUID
    availability_id: uuid.UUID


class ProposalOut(Out):
    id: uuid.UUID
    listing: CargoOut
    availability: AvailabilityOut
    score: Num
    price: Num
    currency: str
    explanation: dict[str, Any]
    status: str
    shipper_approved: bool = False
    carrier_approved: bool = False
    by_standing_rule: bool


def _present(p: MatchProposal) -> ProposalOut:
    out = ProposalOut.model_validate(p)
    out.shipper_approved, out.carrier_approved = p.shipper_approved_by is not None, p.carrier_approved_by is not None
    return out


def _conclude_if_agreed(db: Session, p: MatchProposal, me: Principal | None, basis: str) -> None:
    """No contract until both the shipper's and the carrier's authorisation are on record."""
    if not (p.shipper_approved_by and p.carrier_approved_by):
        return
    listing = lock_open_listing(db, p.listing_id)
    availability = db.scalar(
        select(VehicleAvailability)
        .where(VehicleAvailability.id == p.availability_id)
        .with_for_update(of=VehicleAvailability)
    )
    if availability.status != ListingStatus.open:
        raise ApiError(409, "conflict", "vehicle_no_longer_available")
    conclude(
        db,
        listing,
        availability.company,
        price=p.price,
        currency=p.currency,
        pricing_model=PricingModel.spot,
        collect_at=listing.collect_at,
        deliver_at=listing.deliver_by,
        conditions=None,
        basis=basis,
        actor=me,
        shipper_auth=Authorisation(p.shipper_approved_by, p.shipper_approved_at),
        carrier_auth=Authorisation(p.carrier_approved_by, p.carrier_approved_at),
    )
    availability.status = ListingStatus.awarded
    p.status = ProposalStatus.contracted


@router.post("/proposals", status_code=201)
def propose(
    body: ProposalIn, db: Db, me: Principal = require("offers:award", "offers:submit", verified=True)
) -> ProposalOut:
    """Turns a match into a proposal, approved by the side that makes it."""
    listing, availability = db.get(CargoListing, body.listing_id), db.get(VehicleAvailability, body.availability_id)
    if (
        listing is None
        or availability is None
        or listing.status != ListingStatus.open
        or availability.status != ListingStatus.open
    ):
        raise not_found()
    if me.company.id == listing.company_id and me.can("offers:award"):
        side = Party.shipper
    elif me.company.id == availability.company_id and me.can("offers:submit"):
        side = Party.carrier
    else:
        raise not_found()
    if listing.company_id == availability.company_id:
        raise ApiError(403, "own_listing")
    found = score(db, [listing], [availability], 1)[0]
    if not found["matches"]:
        raise ApiError(409, "vehicle_unsuitable", found["excluded"])
    proposal = make_proposal(db, listing, availability, found["matches"][0])
    if proposal is None:
        raise ApiError(409, "conflict")
    _approve(proposal, side, me.user.id)
    audit(db, me, "match.proposed", "match_proposal", proposal.id, score=proposal.score, price=proposal.price)
    other = availability.company_id if side == Party.shipper else listing.company_id
    notify(db, other, "match_proposed", listing=listing.reference, price=proposal.price, currency=proposal.currency)
    return _present(proposal)


def make_proposal(
    db: Session, listing: CargoListing, availability: VehicleAvailability, m: dict[str, Any]
) -> MatchProposal | None:
    """None when this pair has been proposed before."""
    price = listing.price or cents(Fx(db).convert(m["suggested_price_eur"], "EUR", listing.currency))
    proposal = MatchProposal(
        listing_id=listing.id,
        availability_id=availability.id,
        score=Decimal(str(m["score"])),
        price=price,
        currency=listing.currency,
        explanation=m,
    )
    try:
        with db.begin_nested():
            db.add(proposal)
    except IntegrityError:
        return None
    db.refresh(proposal)
    return proposal


def _approve(p: MatchProposal, side: Party, user_id: uuid.UUID) -> None:
    if side == Party.shipper:
        p.shipper_approved_by, p.shipper_approved_at = user_id, now()
    else:
        p.carrier_approved_by, p.carrier_approved_at = user_id, now()


@router.get("/proposals")
def proposals(
    db: Db, me: Principal = require("offers:award", "offers:submit"), status: ProposalStatus | None = None
) -> list[ProposalOut]:
    query = (
        select(MatchProposal)
        .join(CargoListing)
        .join(VehicleAvailability)
        .where(or_(CargoListing.company_id == me.company.id, VehicleAvailability.company_id == me.company.id))
    )
    if status:
        query = query.where(MatchProposal.status == status)
    return [_present(p) for p in db.scalars(query.order_by(MatchProposal.created_at.desc()).limit(100))]


def _pending(db: Session, proposal_id: uuid.UUID, me: Principal) -> tuple[MatchProposal, Party]:
    p = db.scalar(select(MatchProposal).where(MatchProposal.id == proposal_id).with_for_update(of=MatchProposal))
    if p is None:
        raise not_found()
    if p.listing.company_id == me.company.id and me.can("offers:award"):
        side = Party.shipper
    elif p.availability.company_id == me.company.id and me.can("offers:submit"):
        side = Party.carrier
    else:
        raise not_found()
    if p.status != ProposalStatus.pending:
        raise ApiError(409, "conflict")
    return p, side


@router.post("/proposals/{proposal_id}/approve")
def approve(
    proposal_id: uuid.UUID, db: Db, me: Principal = require("offers:award", "offers:submit", verified=True)
) -> ProposalOut:
    p, side = _pending(db, proposal_id, me)
    _approve(p, side, me.user.id)
    audit(db, me, "match.approved", "match_proposal", p.id, side=side)
    _conclude_if_agreed(db, p, me, "match_approval")
    db.flush()
    return _present(p)


@router.post("/proposals/{proposal_id}/decline", status_code=204)
def decline(proposal_id: uuid.UUID, db: Db, me: Principal = require("offers:award", "offers:submit")) -> None:
    p, side = _pending(db, proposal_id, me)
    p.status = ProposalStatus.declined
    audit(db, me, "match.declined", "match_proposal", p.id, side=side)


# ---------------------------------------------------------------- standing rules


class RuleIn(In):
    mode: MatchMode
    min_score: int = Field(80, ge=50, le=100)
    max_empty_km: int = Field(200, ge=0, le=SEARCH_KM)
    rate_limit_eur_km: Decimal | None = Field(None, gt=0, le=100)


class RuleOut(Out):
    side: str
    mode: str
    min_score: int
    max_empty_km: int
    rate_limit_eur_km: Num | None


@router.get("/rules")
def rules(db: Db, me: Principal = require("matching:rules")) -> list[RuleOut]:
    return db.scalars(select(MatchingRule).where(MatchingRule.company_id == me.company.id))


@router.put("/rules/{side}")
def set_rule(side: Party, body: RuleIn, db: Db, me: Principal = require("matching:rules", verified=True)) -> RuleOut:
    if not me.can("offers:award" if side == Party.shipper else "offers:submit"):
        raise ApiError(403, "forbidden")
    # Automatic contracts need a price boundary, otherwise the authorisation would be open-ended.
    if body.mode == MatchMode.auto_contract and body.rate_limit_eur_km is None:
        raise ApiError(422, "validation_error", "rate_limit_eur_km")
    rule = db.scalar(select(MatchingRule).where(MatchingRule.company_id == me.company.id, MatchingRule.side == side))
    if rule is None:
        rule = MatchingRule(company_id=me.company.id, side=side)
        db.add(rule)
    for field, value in body.model_dump().items():
        setattr(rule, field, value)
    rule.granted_by = me.user.id
    db.flush()
    audit(db, me, "matching_rule.set", "matching_rule", rule.id, **body.model_dump(mode="json"))
    return rule


def _within(rule: MatchingRule | None, side: Party, m: dict[str, Any]) -> bool:
    if (
        rule is None
        or rule.mode == MatchMode.manual
        or m["score"] < rule.min_score
        or m["empty_km"] > rule.max_empty_km
    ):
        return False
    if rule.rate_limit_eur_km is None:
        return True
    rate = m["price_basis_eur"] / max(m["loaded_km"], 1)
    limit = float(rule.rate_limit_eur_km)
    return rate <= limit if side == Party.shipper else rate >= limit


def run_automatic(db: Session) -> dict[str, int]:
    """Background job. Proposes matches for shippers who asked for it, and concludes a contract
    only where both companies have a standing authorisation that covers this match."""
    rules_by = {
        (r.company_id, r.side): r for r in db.scalars(select(MatchingRule).where(MatchingRule.mode != MatchMode.manual))
    }
    shippers = [company for company, side in rules_by if side == Party.shipper]
    proposed = contracted = 0
    listings = db.scalars(
        select(CargoListing).where(
            CargoListing.status == ListingStatus.open,
            CargoListing.collect_at > now(),
            CargoListing.company_id.in_(shippers),
        )
    ).all()
    for listing in listings:
        vehicles = candidates_for(db, listing)
        if not vehicles:
            continue
        by_id = {str(v.id): v for v in vehicles}
        shipper_rule = rules_by[listing.company_id, Party.shipper]
        for m in score(db, [listing], vehicles, 5)[0]["matches"]:
            if not _within(shipper_rule, Party.shipper, m):
                continue
            vehicle = by_id[m["vehicle_id"]]
            proposal = make_proposal(db, listing, vehicle, m)
            if proposal is None:
                continue
            proposed += 1
            proposal.by_standing_rule = True
            notify(
                db,
                vehicle.company_id,
                "match_proposed",
                listing=listing.reference,
                price=proposal.price,
                currency=proposal.currency,
            )
            carrier_rule = rules_by.get((vehicle.company_id, Party.carrier))
            if shipper_rule.mode == MatchMode.auto_contract:
                _approve(proposal, Party.shipper, shipper_rule.granted_by)
            if (
                carrier_rule
                and carrier_rule.mode == MatchMode.auto_contract
                and _within(carrier_rule, Party.carrier, m)
            ):
                _approve(proposal, Party.carrier, carrier_rule.granted_by)
            try:
                with db.begin_nested():
                    _conclude_if_agreed(db, proposal, None, "standing_rule")
            except ApiError:
                continue  # credit limit, expired insurance or a taken vehicle: it stays a proposal
            if proposal.status == ProposalStatus.contracted:
                contracted += 1
                break
    return {"proposed": proposed, "contracted": contracted}
