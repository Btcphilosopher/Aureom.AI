"""Transport management: shipments, allocation, tracking, documents, customs, reviews and disputes."""

import datetime as dt
import json
import uuid
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, Header, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response
from pydantic import Field, TypeAdapter, ValidationError
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.core.config import settings
from backend.core.db import now
from backend.core.deps import Db, Lang, Principal, audit, notify, require
from backend.core.errors import ApiError, not_found
from backend.core.events import rate_limit
from backend.core.models import (
    CarrierRating,
    Company,
    CompanyKind,
    CustomsRecord,
    CustomsStatus,
    Dispute,
    DisputeEvidence,
    DisputeStatus,
    DocumentKind,
    Driver,
    Shipment,
    ShipmentEvent,
    ShipmentStatus,
    TransportDocument,
    Vehicle,
    Verification,
)
from backend.core.schemas import CompanyRef, Currency, In, LocationOut, Num, Out, Page
from backend.core.security import valid_signature
from backend.integrations import registry
from backend.shipments import documents as files
from backend.shipments.allocation import assign
from backend.shipments.lifecycle import REPORTABLE, TRANSITIONS, record, transition
from backend.shipments.tracking import PositionIn, PublicTracking, Tracking, ingest, public_view, track

router = APIRouter(tags=["shipments"])
EU = {
    "AT",
    "BE",
    "BG",
    "HR",
    "CY",
    "CZ",
    "DE",
    "DK",
    "EE",
    "ES",
    "FI",
    "FR",
    "GR",
    "HU",
    "IE",
    "IT",
    "LT",
    "LU",
    "LV",
    "MT",
    "NL",
    "PL",
    "PT",
    "RO",
    "SE",
    "SI",
    "SK",
}


class EventOut(Out):
    created_at: dt.datetime
    kind: str
    status: str | None
    note: str | None
    data: dict


class DocumentOut(Out):
    id: uuid.UUID
    kind: str
    filename: str
    media_type: str
    size_bytes: int
    sha256: str
    generated_draft: bool
    created_at: dt.datetime
    retain_until: dt.date


class CustomsOut(Out):
    id: uuid.UUID
    procedure: str
    broker_name: str | None
    hs_code: str | None
    goods_value: Num | None
    currency: str
    office_of_departure: str | None
    office_of_destination: str | None
    mrn: str | None
    simulated_ref: str | None
    status: str


class DisputeOut(Out):
    id: uuid.UUID
    shipment_id: uuid.UUID
    opened_by_company: uuid.UUID
    category: str
    description: str
    claimed_amount: Num | None
    currency: str
    status: str
    resolution: str | None
    resolved_at: dt.datetime | None
    created_at: dt.datetime


class ShipmentOut(Out):
    id: uuid.UUID
    reference: str
    status: str
    customer: CompanyRef
    carrier: CompanyRef | None
    vehicle_id: uuid.UUID | None
    vehicle_registration: str | None = None
    driver_id: uuid.UUID | None
    driver_name: str | None = None
    listing_id: uuid.UUID
    origin: LocationOut
    destination: LocationOut
    cargo: str
    weight_kg: int
    volume_m3: Num
    pallets: int
    price: Num | None = None
    currency: str | None = None
    scheduled_collection: dt.datetime
    scheduled_delivery: dt.datetime
    collected_at: dt.datetime | None
    delivered_at: dt.datetime | None
    eta: dt.datetime | None
    delayed: bool
    created_at: dt.datetime


class ShipmentDetail(ShipmentOut):
    events: list[EventOut]
    documents: list[DocumentOut]
    customs: list[CustomsOut]
    disputes: list[DisputeOut]
    # Statuses the caller may report next.
    next_statuses: list[str]
    documents_required: list[str]
    customs_required: bool
    reviewed: bool


def is_delayed(s: Shipment) -> bool:
    if s.status in (ShipmentStatus.cancelled, ShipmentStatus.completed):
        return False
    return (
        s.delivered_at or max(s.eta or now(), now() if s.contract_id else s.scheduled_collection)
    ) > s.scheduled_delivery


def _values(s: Shipment, me: Principal) -> dict:
    listing, driver_only = s.listing, me.role == "driver"
    return {
        "id": s.id,
        "reference": s.reference,
        "status": s.status,
        "customer": s.customer,
        "carrier": s.carrier,
        "vehicle_id": s.vehicle_id,
        "vehicle_registration": s.vehicle and s.vehicle.registration,
        "driver_id": s.driver_id,
        # Driver identity is personal data: the carrier's own staff only.
        "driver_name": s.driver.full_name if s.driver and me.company.id == s.carrier_id else None,
        "listing_id": s.listing_id,
        "origin": listing.origin,
        "destination": listing.destination,
        "cargo": listing.description,
        "weight_kg": listing.weight_kg,
        "volume_m3": listing.volume_m3,
        "pallets": listing.pallets,
        "price": s.contract.price if s.contract and not driver_only else None,
        "currency": s.contract.currency if s.contract and not driver_only else None,
        "scheduled_collection": s.scheduled_collection,
        "scheduled_delivery": s.scheduled_delivery,
        "collected_at": s.collected_at,
        "delivered_at": s.delivered_at,
        "eta": s.eta,
        "delayed": is_delayed(s),
        "created_at": s.created_at,
    }


def visible(me: Principal):
    """SQL condition for the shipments a principal may see."""
    if me.is_admin:
        return Shipment.id.is_not(None)
    if me.role == "driver":
        return Shipment.driver_id.in_(select(Driver.id).where(Driver.user_id == me.user.id))
    return or_(Shipment.customer_id == me.company.id, Shipment.carrier_id == me.company.id)


def get_visible(db: Session, shipment_id: uuid.UUID, me: Principal, *, lock: bool = False) -> Shipment:
    query = select(Shipment).where(Shipment.id == shipment_id, visible(me))
    if lock:
        query = query.with_for_update(of=Shipment).execution_options(populate_existing=True)
    shipment = db.scalar(query)
    if shipment is None:
        raise not_found()
    return shipment


@router.get("/shipments")
def shipments(
    db: Db,
    page: Annotated[Page, Depends()],
    me: Principal = require("shipments:read"),
    status: Annotated[list[ShipmentStatus] | None, Query()] = None,
    q: str | None = None,
    delayed: bool = False,
) -> list[ShipmentOut]:
    query = select(Shipment).where(visible(me))
    if status:
        query = query.where(Shipment.status.in_(status))
    if q:
        query = query.where(Shipment.reference.icontains(q, autoescape=True))
    if delayed:
        finished = Shipment.status.in_([ShipmentStatus.cancelled, ShipmentStatus.completed])
        query = query.where(
            ~finished,
            Shipment.contract_id.is_not(None),
            or_(
                Shipment.delivered_at > Shipment.scheduled_delivery,
                Shipment.delivered_at.is_(None)
                & or_(Shipment.eta > Shipment.scheduled_delivery, Shipment.scheduled_delivery < now()),
            ),
        )
    rows = db.scalars(query.order_by(Shipment.created_at.desc(), Shipment.id).limit(page.limit).offset(page.offset))
    return [ShipmentOut.model_validate(_values(s, me)) for s in rows]


def customs_required(s: Shipment) -> bool:
    return bool({s.listing.origin.country, s.listing.destination.country} - EU)


def documents_required(s: Shipment) -> list[str]:
    needed = []
    if s.listing.origin.country != s.listing.destination.country:
        needed.append("cmr")
    if customs_required(s):
        needed += ["commercial_invoice", "packing_list", "export_declaration", "import_declaration"]
    if s.listing.adr_class:
        needed.append("adr_document")
    return [*needed, "pod"]


def _detail(db: Session, s: Shipment, me: Principal) -> ShipmentDetail:
    def rows(model):
        return db.scalars(select(model).where(model.shipment_id == s.id).order_by(model.created_at)).all()

    events = rows(ShipmentEvent)
    stored = (
        rows(TransportDocument)
        if me.role != "driver"
        else [d for d in rows(TransportDocument) if d.company_id == me.company.id]
    )
    is_carrier = me.company.id == s.carrier_id and me.can("shipments:status")
    reviewed = db.scalar(
        select(CarrierRating.id).where(CarrierRating.shipment_id == s.id, CarrierRating.reviewer_id == me.company.id)
    )
    return ShipmentDetail.model_validate(
        _values(s, me)
        | {
            "events": events,
            "documents": stored,
            "customs": rows(CustomsRecord) if me.role != "driver" else [],
            "disputes": rows(Dispute) if me.role != "driver" else [],
            "documents_required": documents_required(s),
            "next_statuses": sorted(TRANSITIONS[s.status] & REPORTABLE) if is_carrier else [],
            "customs_required": customs_required(s),
            "reviewed": reviewed is not None,
        }
    )


@router.get("/shipments/{shipment_id}")
def shipment(shipment_id: uuid.UUID, db: Db, me: Principal = require("shipments:read")) -> ShipmentDetail:
    return _detail(db, get_visible(db, shipment_id, me), me)


class AssignIn(In):
    vehicle_id: uuid.UUID
    driver_id: uuid.UUID


@router.post("/shipments/{shipment_id}/assign")
def assign_vehicle(
    shipment_id: uuid.UUID, body: AssignIn, db: Db, me: Principal = require("shipments:dispatch", verified=True)
) -> ShipmentDetail:
    s = get_visible(db, shipment_id, me, lock=True)
    if s.contract is None or s.carrier_id != me.company.id:
        raise ApiError(403, "carrier_authorisation_required")
    if s.status not in (ShipmentStatus.contract_accepted, ShipmentStatus.awaiting_collection):
        raise ApiError(409, "invalid_transition", {"from": s.status})
    vehicle, driver = db.get(Vehicle, body.vehicle_id), db.get(Driver, body.driver_id)
    if vehicle is None or driver is None or {vehicle.company_id, driver.company_id} != {me.company.id}:
        raise not_found()
    route = assign(db, s, vehicle, driver, me.company)
    db.flush()
    db.refresh(s)
    data = {"vehicle": vehicle.registration, "distance_km": float(route.distance_km)}
    if s.status == ShipmentStatus.contract_accepted:
        transition(db, s, ShipmentStatus.awaiting_collection, me, data=data)
    else:
        record(db, s, "reassigned", me, data=data)
    audit(db, me, "shipment.assigned", "shipment", s.id, vehicle=vehicle.id, driver=driver.id)
    db.flush()
    return _detail(db, s, me)


class StatusIn(In):
    status: ShipmentStatus
    note: str | None = Field(None, max_length=500)


@router.post("/shipments/{shipment_id}/status")
def report_status(
    shipment_id: uuid.UUID, body: StatusIn, db: Db, me: Principal = require("shipments:status")
) -> ShipmentDetail:
    s = get_visible(db, shipment_id, me, lock=True)
    if s.carrier_id != me.company.id:
        raise ApiError(403, "forbidden")
    if body.status not in REPORTABLE:
        raise ApiError(409, "invalid_transition", {"from": s.status, "to": body.status})
    transition(db, s, body.status, me, note=body.note)
    if body.status == ShipmentStatus.delivered:
        settle_documents(db, s, me)
    db.flush()
    return _detail(db, s, me)


def settle_documents(db: Session, s: Shipment, me: Principal | None) -> None:
    """A delivered shipment completes once proof of delivery is on file, and waits for it otherwise."""
    pod = db.scalar(
        select(TransportDocument.id)
        .where(TransportDocument.shipment_id == s.id, TransportDocument.kind == DocumentKind.pod)
        .limit(1)
    )
    if pod and s.status in (ShipmentStatus.delivered, ShipmentStatus.awaiting_documentation):
        transition(db, s, ShipmentStatus.completed, me)
    elif not pod and s.status == ShipmentStatus.delivered:
        transition(db, s, ShipmentStatus.awaiting_documentation, me)


class CancelIn(In):
    reason: str = Field(min_length=3, max_length=500)


@router.post("/shipments/{shipment_id}/cancel")
def cancel(
    shipment_id: uuid.UUID, body: CancelIn, db: Db, me: Principal = require("offers:award", "shipments:dispatch")
) -> ShipmentDetail:
    """Either contract party may cancel before collection. Who cancelled counts in the carrier score."""
    s = get_visible(db, shipment_id, me, lock=True)
    if s.contract_id is None:
        raise ApiError(409, "invalid_transition", {"from": s.status})
    transition(db, s, ShipmentStatus.cancelled, me, note=body.reason)
    db.flush()
    return _detail(db, s, me)


# ---------------------------------------------------------------- tracking


@router.get("/shipments/{shipment_id}/tracking")
def tracking(shipment_id: uuid.UUID, db: Db, me: Principal = require("shipments:read")) -> Tracking:
    s = get_visible(db, shipment_id, me)
    return track(db, s, "carrier" if me.company.id == s.carrier_id else "customer")


@router.get("/public/track/{reference}", tags=["public"])
def public_tracking(reference: str, request: Request, db: Db, lang: Lang) -> PublicTracking:
    rate_limit(f"track:{request.client.host}", settings().public_tracking_per_minute, 60)
    view = public_view(db, reference, lang)
    if view is None:
        raise not_found()
    return view


_positions = TypeAdapter(list[PositionIn])


@router.post("/telematics/positions", tags=["integrations"])
async def telematics(request: Request, db: Db, x_signature: Annotated[str, Header()]) -> dict[str, int]:
    """Endpoint for authorised telematics gateways, which sign the raw body with HMAC-SHA256."""
    body = await request.body()
    if len(body) > 1_000_000 or not valid_signature(settings().telematics_secret, body, x_signature):
        raise ApiError(401, "bad_signature")
    try:
        positions = _positions.validate_json(body)
    except ValidationError as error:
        raise ApiError(
            422, "validation_error", json.loads(error.json(include_url=False, include_input=False))[:5]
        ) from None
    return {"stored": await run_in_threadpool(ingest, db, positions, "telematics")}


# ---------------------------------------------------------------- documents


@router.post("/shipments/{shipment_id}/documents", status_code=201)
def upload(
    shipment_id: uuid.UUID,
    db: Db,
    kind: Annotated[DocumentKind, Form()],
    file: Annotated[UploadFile, File()],
    me: Principal = require("documents:write"),
) -> DocumentOut:
    s = get_visible(db, shipment_id, me, lock=True)
    content = file.file.read(settings().max_upload_bytes + 1)
    if kind == DocumentKind.pod and s.carrier_id != me.company.id:
        raise ApiError(403, "forbidden")
    row = files.store(db, s, me, kind, file.filename or "document", content)
    record(db, s, "document", me, data={"kind": kind, "filename": row.filename})
    if kind == DocumentKind.pod:
        settle_documents(db, s, me)
    return row


@router.get("/documents/{document_id}")
def download(document_id: uuid.UUID, db: Db, me: Principal = require("shipments:read")) -> Response:
    row = db.get(TransportDocument, document_id)
    if row is None:
        raise not_found()
    get_visible(db, row.shipment_id, me)
    if me.role == "driver" and row.company_id != me.company.id:
        raise not_found()
    audit(db, me, "document.read", "document", row.id)
    return Response(
        files.load(row),
        media_type=row.media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{row.id}.{row.media_type.split("/")[-1]}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/shipments/{shipment_id}/documents/cmr", status_code=201)
def generate_cmr(
    shipment_id: uuid.UUID, db: Db, me: Principal = require("offers:award", "shipments:dispatch")
) -> DocumentOut:
    s = get_visible(db, shipment_id, me)
    if s.contract is None:
        raise ApiError(409, "conflict")
    return files.store(db, s, me, DocumentKind.cmr, f"CMR-{s.reference}-draft.pdf", files.cmr_draft(s), generated=True)


@router.post("/shipments/{shipment_id}/documents/ecmr")
def request_ecmr(
    shipment_id: uuid.UUID, db: Db, me: Principal = require("offers:award", "shipments:dispatch")
) -> registry.Receipt:
    s = get_visible(db, shipment_id, me)
    if s.contract is None:
        raise ApiError(409, "conflict")
    receipt = registry.ecmr.issue(s.reference, s.contract.terms)
    record(db, s, "ecmr", me, data=receipt.model_dump())
    return receipt


# ---------------------------------------------------------------- customs


class CustomsIn(In):
    procedure: Literal["export", "import", "transit"]
    broker_id: uuid.UUID | None = None
    broker_name: str | None = Field(None, max_length=160)
    hs_code: str | None = Field(None, pattern=r"^\d{4,10}$")
    goods_value: Decimal | None = Field(None, gt=0)
    currency: Currency = "EUR"
    office_of_departure: str | None = Field(None, max_length=16)
    office_of_destination: str | None = Field(None, max_length=16)


@router.post("/shipments/{shipment_id}/customs", status_code=201)
def add_customs(
    shipment_id: uuid.UUID, body: CustomsIn, db: Db, me: Principal = require("customs:write")
) -> CustomsOut:
    s = get_visible(db, shipment_id, me)
    if body.broker_id:
        broker = db.get(Company, body.broker_id)
        if broker is None or broker.kind != CompanyKind.forwarder or broker.verification != Verification.verified:
            raise ApiError(422, "validation_error", "broker_id")
        body.broker_name = broker.legal_name
    complete = all((body.hs_code, body.goods_value, body.broker_name))
    row = CustomsRecord(
        shipment_id=s.id, status=CustomsStatus.ready if complete else CustomsStatus.draft, **body.model_dump()
    )
    db.add(row)
    db.flush()
    audit(db, me, "customs.recorded", "customs", row.id, procedure=body.procedure)
    return row


def _customs(db: Session, record_id: uuid.UUID, me: Principal) -> tuple[CustomsRecord, Shipment]:
    row = db.get(CustomsRecord, record_id)
    if row is None:
        raise not_found()
    return row, get_visible(db, row.shipment_id, me)


@router.post("/customs/{record_id}/submit")
def submit_customs(record_id: uuid.UUID, db: Db, me: Principal = require("customs:write")) -> registry.Receipt:
    row, s = _customs(db, record_id, me)
    if row.status != CustomsStatus.ready:
        raise ApiError(409, "conflict", row.status)
    receipt = registry.customs.submit_transit(
        {"procedure": row.procedure, "hs_code": row.hs_code, "shipment": s.reference}
    )
    row.status = CustomsStatus.submitted_simulated if receipt.simulated else CustomsStatus.submitted
    if receipt.simulated:
        row.simulated_ref = receipt.reference
    record(db, s, "customs", me, data=receipt.model_dump())
    audit(db, me, "customs.submitted", "customs", row.id, reference=receipt.reference, simulated=receipt.simulated)
    return receipt


class MrnIn(In):
    # Movement reference number as issued by customs: 18 characters, year and country first.
    mrn: str = Field(pattern=r"^\d{2}[A-Z]{2}[A-Z0-9]{14}$")


@router.post("/customs/{record_id}/mrn")
def enter_mrn(record_id: uuid.UUID, body: MrnIn, db: Db, me: Principal = require("customs:write")) -> CustomsOut:
    row, _ = _customs(db, record_id, me)
    row.mrn, row.status = body.mrn, CustomsStatus.released
    audit(db, me, "customs.mrn_entered", "customs", row.id, mrn=body.mrn)
    return row


# ---------------------------------------------------------------- reviews and disputes

Stars = Annotated[int, Field(ge=1, le=5)]


class ReviewIn(In):
    reliability: Stars
    punctuality: Stars
    communication: Stars
    documentation: Stars
    payment: Stars | None = None
    damage_reported: bool = False
    comment: str | None = Field(None, max_length=1000)


class ReviewOut(Out):
    id: uuid.UUID
    reviewer_id: uuid.UUID
    subject_id: uuid.UUID
    reliability: int
    punctuality: int
    communication: int
    documentation: int
    payment: int | None
    damage_reported: bool
    comment: str | None
    created_at: dt.datetime


@router.post("/shipments/{shipment_id}/review", status_code=201)
def review(shipment_id: uuid.UUID, body: ReviewIn, db: Db, me: Principal = require("reviews:write")) -> ReviewOut:
    s = get_visible(db, shipment_id, me)
    if s.status != ShipmentStatus.completed or me.company.verification != Verification.verified:
        raise ApiError(403, "review_not_allowed")
    by_carrier = s.carrier_id == me.company.id
    if body.payment is not None and not by_carrier:
        raise ApiError(422, "validation_error", "payment")
    row = CarrierRating(
        shipment_id=s.id,
        reviewer_id=me.company.id,
        subject_id=s.customer_id if by_carrier else s.carrier_id,
        **body.model_dump(),
    )
    try:
        with db.begin_nested():
            db.add(row)
    except IntegrityError:
        raise ApiError(409, "already_reviewed") from None
    audit(db, me, "review.submitted", "company", row.subject_id, shipment=s.reference)
    return row


@router.get("/companies/{company_id}/reviews")
def reviews(company_id: uuid.UUID, db: Db, _: Principal = require("company:read")) -> list[ReviewOut]:
    return db.scalars(
        select(CarrierRating)
        .join(Company, Company.id == CarrierRating.reviewer_id)
        .where(CarrierRating.subject_id == company_id, Company.verification == Verification.verified)
        .order_by(CarrierRating.created_at.desc())
        .limit(100)
    )


class DisputeIn(In):
    category: Literal["damage", "loss", "delay", "payment", "documentation", "other"]
    description: str = Field(min_length=10, max_length=4000)
    claimed_amount: Decimal | None = Field(None, gt=0)
    currency: Currency = "EUR"


@router.post("/shipments/{shipment_id}/disputes", status_code=201)
def open_dispute(
    shipment_id: uuid.UUID, body: DisputeIn, db: Db, me: Principal = require("disputes:open")
) -> DisputeOut:
    s = get_visible(db, shipment_id, me, lock=True)
    transition(db, s, ShipmentStatus.disputed, me, note=body.category)
    row = Dispute(shipment_id=s.id, opened_by_company=me.company.id, opened_by_user=me.user.id, **body.model_dump())
    db.add(row)
    db.flush()
    audit(db, me, "dispute.opened", "dispute", row.id, category=body.category, amount=body.claimed_amount)
    return row


class EvidenceIn(In):
    document_id: uuid.UUID
    note: str | None = Field(None, max_length=500)


@router.post("/disputes/{dispute_id}/evidence", status_code=204)
def add_evidence(
    dispute_id: uuid.UUID, body: EvidenceIn, db: Db, me: Principal = require("disputes:open", "platform:admin")
) -> None:
    dispute, document = db.get(Dispute, dispute_id), db.get(TransportDocument, body.document_id)
    if dispute is None or document is None or document.shipment_id != dispute.shipment_id:
        raise not_found()
    get_visible(db, dispute.shipment_id, me)
    if dispute.status == DisputeStatus.resolved:
        raise ApiError(409, "conflict")
    db.add(DisputeEvidence(dispute_id=dispute.id, document_id=document.id, company_id=me.company.id, note=body.note))
    audit(db, me, "dispute.evidence_added", "dispute", dispute.id, document=document.id)


@router.get("/disputes")
def disputes(
    db: Db, me: Principal = require("disputes:open", "platform:admin"), status: DisputeStatus | None = None
) -> list[DisputeOut]:
    query = select(Dispute).join(Shipment).where(visible(me))
    if status:
        query = query.where(Dispute.status == status)
    return db.scalars(query.order_by(Dispute.created_at.desc()).limit(200))


class ResolveIn(In):
    resolution: str = Field(min_length=10, max_length=4000)
    # Continue where the shipment stood, close it as completed, or cancel it.
    outcome: Literal["resume", "completed", "cancelled"]


@router.post("/disputes/{dispute_id}/resolve")
def resolve(dispute_id: uuid.UUID, body: ResolveIn, db: Db, me: Principal = require("platform:admin")) -> DisputeOut:
    dispute = db.scalar(select(Dispute).where(Dispute.id == dispute_id).with_for_update())
    if dispute is None:
        raise not_found()
    if dispute.status == DisputeStatus.resolved:
        raise ApiError(409, "conflict")
    s = get_visible(db, dispute.shipment_id, me, lock=True)
    target = ShipmentStatus(s.status_before_dispute) if body.outcome == "resume" else ShipmentStatus(body.outcome)
    dispute.status, dispute.resolution, dispute.resolved_by, dispute.resolved_at = (
        DisputeStatus.resolved,
        body.resolution,
        me.user.id,
        now(),
    )
    transition(db, s, target, me, note="dispute_resolved", force=True)
    audit(db, me, "dispute.resolved", "dispute", dispute.id, outcome=body.outcome)
    for company_id in (s.customer_id, s.carrier_id):
        notify(db, company_id, "dispute_resolved", shipment=s.reference)
    return dispute
