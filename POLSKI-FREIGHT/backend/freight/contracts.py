"""Concluding a freight contract: the one place where cargo gets committed to a carrier."""

import dataclasses
import datetime as dt
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from backend.core.db import now
from backend.core.deps import Principal, audit, notify
from backend.core.errors import ApiError, not_found
from backend.core.models import (
    CargoListing,
    Carrier,
    Company,
    FreightContract,
    FreightOffer,
    FreightOrder,
    Invoice,
    InvoiceStatus,
    ListingStatus,
    OfferEvent,
    OfferStatus,
    PricingModel,
    Shipment,
    ShipmentStatus,
    Shipper,
    Verification,
)
from backend.core.money import Fx
from backend.core.security import reference
from backend.finance.fees import accrue_commission
from backend.shipments.lifecycle import transition


@dataclasses.dataclass
class Authorisation:
    """Who committed a company, and when."""

    user_id: uuid.UUID
    at: dt.datetime


def lock_open_listing(db: Session, listing_id: uuid.UUID) -> CargoListing:
    """Row lock held to the end of the transaction, so two awards cannot both see it open."""
    listing = db.scalar(
        select(CargoListing)
        .where(CargoListing.id == listing_id)
        .with_for_update(of=CargoListing)
        .execution_options(populate_existing=True)
    )
    if listing is None:
        raise not_found()
    if listing.status != ListingStatus.open:
        raise ApiError(409, "listing_not_open")
    return listing


def check_carrier(db: Session, company: Company, until: dt.date) -> None:
    """A carrier must be verified, licensed and insured through to the delivery date."""
    if company.verification != Verification.verified:
        raise ApiError(403, "company_not_verified")
    carrier = db.get(Carrier, company.id)
    if carrier is None or min(carrier.licence_valid_until, carrier.insurance_valid_until) < until:
        raise ApiError(403, "carrier_not_eligible")


def credit_exposure(db: Session, shipper: Shipper) -> Decimal:
    """Unpaid invoices plus contracted freight not yet invoiced, in the credit currency."""
    fx = Fx(db)
    unpaid = db.execute(
        select(Invoice.currency, func.sum(Invoice.gross - Invoice.paid))
        .where(Invoice.recipient_id == shipper.company_id, Invoice.status != InvoiceStatus.cancelled)
        .group_by(Invoice.currency)
    )
    invoiced = select(Invoice.shipment_id).where(
        Invoice.recipient_id == shipper.company_id,
        Invoice.shipment_id.is_not(None),
        Invoice.status != InvoiceStatus.cancelled,
    )
    pending = db.execute(
        select(FreightContract.currency, func.sum(FreightContract.price))
        .join(Shipment, Shipment.contract_id == FreightContract.id)
        .where(
            FreightContract.shipper_id == shipper.company_id,
            Shipment.status != ShipmentStatus.cancelled,
            Shipment.id.not_in(invoiced),
        )
        .group_by(FreightContract.currency)
    )
    return sum(
        (fx.convert(total, currency, shipper.credit_currency) for currency, total in [*unpaid, *pending]), Decimal(0)
    )


def check_credit(db: Session, shipper_id: uuid.UUID, price: Decimal, currency: str) -> None:
    # Locked so that parallel awards by one shipper cannot each fit under the same limit.
    shipper = db.scalar(select(Shipper).where(Shipper.company_id == shipper_id).with_for_update(of=Shipper))
    if shipper is None:
        raise ApiError(403, "forbidden")
    exposure = credit_exposure(db, shipper) + Fx(db).convert(price, currency, shipper.credit_currency)
    if exposure > shipper.credit_limit:
        raise ApiError(
            409,
            "credit_limit_exceeded",
            {"limit": float(shipper.credit_limit), "exposure": float(exposure), "currency": shipper.credit_currency},
        )


def conclude(
    db: Session,
    listing: CargoListing,
    carrier: Company,
    *,
    price: Decimal,
    currency: str,
    pricing_model: PricingModel,
    collect_at: dt.datetime,
    deliver_at: dt.datetime,
    conditions: str | None,
    shipper_auth: Authorisation,
    carrier_auth: Authorisation,
    basis: str,
    actor: Principal | None,
    offer: FreightOffer | None = None,
) -> FreightContract:
    """Creates contract, freight order and commission, and closes the listing.

    `listing` must come from `lock_open_listing`.
    """
    if carrier.id == listing.company_id:
        raise ApiError(403, "own_listing")
    check_carrier(db, carrier, deliver_at.date())
    check_credit(db, listing.company_id, price, currency)
    terms: dict[str, Any] = {
        "collection": {
            "location": listing.origin.name_pl,
            "country": listing.origin.country,
            "at": collect_at.isoformat(),
        },
        "delivery": {
            "location": listing.destination.name_pl,
            "country": listing.destination.country,
            "at": deliver_at.isoformat(),
        },
        "cargo": {
            "description": listing.description,
            "weight_kg": listing.weight_kg,
            "volume_m3": float(listing.volume_m3),
            "pallets": listing.pallets,
            "adr_class": listing.adr_class,
            "temp_min_c": listing.temp_min_c and float(listing.temp_min_c),
            "temp_max_c": listing.temp_max_c and float(listing.temp_max_c),
            "loading_requirements": listing.loading_requirements,
            "unloading_requirements": listing.unloading_requirements,
        },
        "price": {"amount": str(price), "currency": currency, "model": pricing_model.value},
        "payment_terms_days": listing.payment_terms_days,
        "conditions": conditions,
        "instructions": listing.instructions,
    }
    contract = FreightContract(
        reference=reference("C"),
        listing_id=listing.id,
        offer_id=offer.id if offer else None,
        shipper_id=listing.company_id,
        carrier_id=carrier.id,
        price=price,
        currency=currency,
        pricing_model=pricing_model,
        payment_terms_days=listing.payment_terms_days,
        terms=terms,
        basis=basis,
        carrier_authorised_by=carrier_auth.user_id,
        carrier_authorised_at=carrier_auth.at,
        shipper_authorised_by=shipper_auth.user_id,
        shipper_authorised_at=shipper_auth.at,
    )
    db.add(contract)
    listing.status = ListingStatus.awarded
    db.flush()
    db.add(
        FreightOrder(
            reference=reference("Z"),
            contract_id=contract.id,
            shipper_id=listing.company_id,
            carrier_id=carrier.id,
            agreed_terms=terms,
        )
    )

    if offer:
        offer.status = OfferStatus.accepted
    losing = db.scalars(
        select(FreightOffer).where(
            FreightOffer.listing_id == listing.id,
            FreightOffer.id.is_distinct_from(offer.id if offer else None),
            FreightOffer.status.in_([OfferStatus.submitted, OfferStatus.countered]),
        )
    ).all()
    for other in losing:
        other.status = OfferStatus.rejected
        db.add(
            OfferEvent(
                offer_id=other.id,
                actor_company_id=listing.company_id,
                actor_user_id=actor.user.id if actor else None,
                action="rejected",
                price=other.price,
                currency=other.currency,
                terms={"reason": "awarded_to_other"},
            )
        )
        notify(db, other.carrier_id, "offer_rejected", listing=listing.reference)

    shipment = db.scalar(select(Shipment).where(Shipment.listing_id == listing.id).with_for_update(of=Shipment))
    shipment.contract_id, shipment.carrier_id = contract.id, carrier.id
    shipment.scheduled_collection, shipment.scheduled_delivery = collect_at, deliver_at
    db.flush()
    db.refresh(shipment)
    transition(
        db, shipment, ShipmentStatus.contract_accepted, actor, data={"contract": contract.reference, "basis": basis}
    )
    category = "domestic" if listing.origin.country == listing.destination.country else "international"
    fee = accrue_commission(db, contract, carrier, category)
    audit(
        db,
        actor,
        "contract.concluded",
        "contract",
        contract.id,
        reference=contract.reference,
        price=price,
        currency=currency,
        basis=basis,
        shipper=listing.company_id,
        carrier=carrier.id,
        commission=fee.amount,
    )
    for company_id in (listing.company_id, carrier.id):
        notify(db, company_id, "contract_concluded", contract=contract.reference, shipment=shipment.reference)
    return contract


def withdraw_listing(db: Session, listing: CargoListing, me: Principal | None, status: ListingStatus) -> None:
    listing.status = status
    db.execute(
        update(FreightOffer)
        .where(
            FreightOffer.listing_id == listing.id,
            FreightOffer.status.in_([OfferStatus.submitted, OfferStatus.countered]),
        )
        .values(status=OfferStatus.expired)
    )
    shipment = db.scalar(select(Shipment).where(Shipment.listing_id == listing.id))
    if shipment:
        transition(db, shipment, ShipmentStatus.cancelled, me, note=status.value)


def expire_due(db: Session) -> int:
    """Background job: closes listings and offers whose time has passed."""
    listings = db.scalars(
        select(CargoListing)
        .where(CargoListing.status == ListingStatus.open, CargoListing.collect_at < now())
        .with_for_update(skip_locked=True, of=CargoListing)
    ).all()
    for listing in listings:
        withdraw_listing(db, listing, None, ListingStatus.expired)
    db.execute(
        update(FreightOffer)
        .where(
            FreightOffer.valid_until < now(), FreightOffer.status.in_([OfferStatus.submitted, OfferStatus.countered])
        )
        .values(status=OfferStatus.expired)
    )
    return len(listings)
