"""Shipment state machine. Every status change goes through `transition`."""

from typing import Any

from sqlalchemy.orm import Session

from backend.core.db import now
from backend.core.deps import Principal, audit, notify
from backend.core.errors import ApiError
from backend.core.events import publish
from backend.core.models import Shipment, ShipmentEvent, ShipmentStatus, VehicleStatus
from backend.finance.fees import settle_commission

S = ShipmentStatus
TRANSITIONS: dict[S, set[S]] = {
    S.new_order: {S.awaiting_quotation, S.cancelled},
    S.awaiting_quotation: {S.quotation_received, S.contract_accepted, S.cancelled},
    S.quotation_received: {S.awaiting_quotation, S.contract_accepted, S.cancelled},
    S.contract_accepted: {S.awaiting_collection, S.cancelled, S.disputed},
    S.awaiting_collection: {S.collected, S.contract_accepted, S.cancelled, S.disputed},
    S.collected: {S.in_transit, S.disputed},
    S.in_transit: {S.at_border, S.at_destination, S.disputed},
    S.at_border: {S.in_transit, S.disputed},
    S.at_destination: {S.delivered, S.disputed},
    S.delivered: {S.awaiting_documentation, S.completed, S.disputed},
    S.awaiting_documentation: {S.completed, S.disputed},
    S.disputed: set(),  # left only by resolving the dispute
    S.completed: {S.disputed},
    S.cancelled: set(),
}
# Statuses a carrier or its driver reports by hand. The rest follow from other actions.
REPORTABLE = {S.collected, S.in_transit, S.at_border, S.at_destination, S.delivered}
UNDER_WAY = {S.collected, S.in_transit, S.at_border, S.at_destination}
ALLOCATED = UNDER_WAY | {S.awaiting_collection}


def record(
    db: Session,
    shipment: Shipment,
    kind: str,
    me: Principal | None,
    *,
    status: S | None = None,
    note: str | None = None,
    data: dict[str, Any] | None = None,
) -> None:
    db.add(
        ShipmentEvent(
            shipment_id=shipment.id,
            kind=kind,
            status=status,
            note=note,
            data=data or {},
            actor_user_id=me.user.id if me else None,
            actor_company_id=me.company.id if me else None,
        )
    )


def transition(
    db: Session,
    shipment: Shipment,
    to: S,
    me: Principal | None,
    *,
    note: str | None = None,
    data: dict[str, Any] | None = None,
    force: bool = False,
) -> None:
    """`force` is reserved for resolving a dispute."""
    before = shipment.status
    if to not in TRANSITIONS[before] and not force:
        raise ApiError(409, "invalid_transition", {"from": before, "to": to, "allowed": sorted(TRANSITIONS[before])})
    if to == S.disputed:
        shipment.status_before_dispute = before
    shipment.status = to
    if to == S.collected:
        shipment.collected_at = now()
    elif to == S.delivered:
        shipment.delivered_at = shipment.eta = now()
    if shipment.vehicle:
        if to in UNDER_WAY:
            shipment.vehicle.status = VehicleStatus.in_transit
        elif to in (S.delivered, S.cancelled) and shipment.vehicle.status == VehicleStatus.in_transit:
            shipment.vehicle.status = VehicleStatus.available
    if shipment.contract_id and to in (S.completed, S.cancelled):
        settle_commission(db, shipment.contract_id, completed=to == S.completed)
    record(db, shipment, "status", me, status=to, note=note, data=data)
    audit(db, me, "shipment.status", "shipment", shipment.id, before=before, after=to)
    parties = {shipment.customer_id, shipment.carrier_id}
    publish(
        db,
        parties,
        {"type": "shipment_status", "shipment_id": shipment.id, "reference": shipment.reference, "status": to},
    )
    for company_id in parties - {None, me.company.id if me else None}:
        notify(db, company_id, "shipment_status", shipment=shipment.reference, status=to)
