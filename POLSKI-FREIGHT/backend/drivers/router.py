import datetime as dt
import uuid
from typing import Literal

from fastapi import APIRouter
from pydantic import AwareDatetime, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, aliased

from backend.core.db import now
from backend.core.deps import Db, Principal, audit, require
from backend.core.errors import ApiError, not_found
from backend.core.models import CompanyAccount, Driver, DriverDocument, DutyKind, DutyRecord, Role, Shipment, Vehicle
from backend.core.schemas import In, Num, Out
from backend.drivers.compliance import Compliance, assess
from backend.shipments.lifecycle import ALLOCATED

router = APIRouter(prefix="/drivers", tags=["drivers"])


class DriverIn(In):
    full_name: str = Field(min_length=2, max_length=160)
    phone: str | None = Field(None, max_length=32)
    employment: Literal["employee", "contractor", "agency"] = "employee"
    employed_since: dt.date | None = None
    licence_no: str = Field(min_length=3, max_length=40)
    licence_categories: list[Literal["B", "BE", "C1", "C1E", "C", "CE"]] = Field(min_length=1)
    licence_valid_until: dt.date
    languages: list[str] = Field([], max_length=10)
    hourly_cost_eur: float = Field(15, ge=0, le=200)
    # Links the driver's own login, so they can report status and duty from the app.
    user_id: uuid.UUID | None = None


class DocumentIn(In):
    kind: Literal["tachograph_card", "code_95", "adr", "medical", "psychological", "training", "a1_certificate"]
    number: str | None = Field(None, max_length=64)
    issued_on: dt.date | None = None
    valid_until: dt.date | None = None


class DocumentOut(Out):
    id: uuid.UUID
    kind: str
    number: str | None
    issued_on: dt.date | None
    valid_until: dt.date | None


class DriverOut(Out):
    id: uuid.UUID
    full_name: str
    phone: str | None
    employment: str
    employed_since: dt.date | None
    licence_no: str
    licence_categories: list[str]
    licence_valid_until: dt.date
    languages: list[str]
    hourly_cost_eur: Num
    is_active: bool
    vehicle_registration: str | None = None
    current_shipment: str | None = None
    available: bool = True
    delivered: int = 0
    on_time_share: float | None = None
    documents: list[DocumentOut] = []
    compliance: Compliance | None = None


def current_records(db: Session, driver_ids: list[uuid.UUID], days: int = 35) -> dict[uuid.UUID, list[DutyRecord]]:
    """Duty records that no later correction supersedes."""
    later = aliased(DutyRecord)
    rows = db.scalars(
        select(DutyRecord)
        .where(
            DutyRecord.driver_id.in_(driver_ids),
            DutyRecord.ends_at > now() - dt.timedelta(days=days),
            ~select(later.id).where(later.supersedes_id == DutyRecord.id).exists(),
        )
        .order_by(DutyRecord.starts_at)
    )
    grouped: dict[uuid.UUID, list[DutyRecord]] = {d: [] for d in driver_ids}
    for row in rows:
        grouped[row.driver_id].append(row)
    return grouped


def _present(db: Session, drivers: list[Driver], zone: str) -> list[DriverOut]:
    ids = [d.id for d in drivers]
    vehicles = dict(db.execute(select(Vehicle.driver_id, Vehicle.registration).where(Vehicle.driver_id.in_(ids))).all())
    shipments = db.execute(
        select(
            Shipment.driver_id, Shipment.reference, Shipment.status, Shipment.delivered_at, Shipment.scheduled_delivery
        ).where(Shipment.driver_id.in_(ids))
    ).all()
    documents = db.scalars(
        select(DriverDocument).where(DriverDocument.driver_id.in_(ids)).order_by(DriverDocument.kind)
    ).all()
    duty = current_records(db, ids)
    out = []
    for d in drivers:
        item = DriverOut.model_validate({f: getattr(d, f) for f in DriverOut.model_fields if hasattr(d, f)})
        own = [s for s in shipments if s.driver_id == d.id]
        done = [s for s in own if s.delivered_at]
        item.vehicle_registration = vehicles.get(d.id)
        item.current_shipment = next((s.reference for s in own if s.status in ALLOCATED), None)
        item.available = d.is_active and item.current_shipment is None
        item.delivered = len(done)
        item.on_time_share = (
            round(sum(s.delivered_at <= s.scheduled_delivery for s in done) / len(done), 3) if done else None
        )
        item.documents = [DocumentOut.model_validate(x) for x in documents if x.driver_id == d.id]
        item.compliance = assess(duty[d.id], now(), zone)
        out.append(item)
    return out


def own_driver(db: Session, driver_id: uuid.UUID, me: Principal) -> Driver:
    driver = db.get(Driver, driver_id)
    if driver is None or driver.company_id != me.company.id:
        raise not_found()
    return driver


def _check_login(db: Session, me: Principal, user_id: uuid.UUID | None) -> None:
    if user_id is None:
        return
    member = db.scalar(
        select(CompanyAccount.id)
        .join(Role)
        .where(CompanyAccount.user_id == user_id, CompanyAccount.company_id == me.company.id, Role.code == "driver")
    )
    if member is None:
        raise ApiError(422, "validation_error", "user_id")


@router.get("")
def drivers(db: Db, me: Principal = require("drivers:read")) -> list[DriverOut]:
    rows = list(db.scalars(select(Driver).where(Driver.company_id == me.company.id).order_by(Driver.full_name)))
    return _present(db, rows, me.company.time_zone)


@router.post("", status_code=201)
def add_driver(body: DriverIn, db: Db, me: Principal = require("drivers:write")) -> DriverOut:
    _check_login(db, me, body.user_id)
    driver = Driver(company_id=me.company.id, **body.model_dump())
    db.add(driver)
    db.flush()
    audit(db, me, "driver.added", "driver", driver.id)
    db.refresh(driver)
    return _present(db, [driver], me.company.time_zone)[0]


@router.put("/{driver_id}")
def update_driver(driver_id: uuid.UUID, body: DriverIn, db: Db, me: Principal = require("drivers:write")) -> DriverOut:
    driver = own_driver(db, driver_id, me)
    _check_login(db, me, body.user_id)
    for field, value in body.model_dump(exclude_unset=True).items():
        setattr(driver, field, value)
    audit(db, me, "driver.updated", "driver", driver.id)
    db.flush()
    db.refresh(driver)
    return _present(db, [driver], me.company.time_zone)[0]


@router.post("/{driver_id}/documents", status_code=201)
def add_document(
    driver_id: uuid.UUID, body: DocumentIn, db: Db, me: Principal = require("drivers:write")
) -> DocumentOut:
    own_driver(db, driver_id, me)
    row = DriverDocument(driver_id=driver_id, **body.model_dump())
    db.add(row)
    db.flush()
    audit(db, me, "driver.document_added", "driver", driver_id, kind=body.kind, valid_until=body.valid_until)
    return row


class DutyIn(In):
    kind: DutyKind
    starts_at: AwareDatetime
    ends_at: AwareDatetime
    # A correction names the record it replaces and why; the original is kept.
    supersedes_id: uuid.UUID | None = None
    reason: str | None = Field(None, min_length=5, max_length=300)


class DutyOut(Out):
    id: uuid.UUID
    kind: str
    starts_at: dt.datetime
    ends_at: dt.datetime
    source: str
    supersedes_id: uuid.UUID | None
    reason: str | None
    created_at: dt.datetime


@router.get("/{driver_id}/duty")
def duty(driver_id: uuid.UUID, db: Db, me: Principal = require("drivers:read")) -> list[DutyOut]:
    """Every record, including superseded ones, so corrections stay visible."""
    own_driver(db, driver_id, me)
    return db.scalars(
        select(DutyRecord)
        .where(DutyRecord.driver_id == driver_id, DutyRecord.ends_at > now() - dt.timedelta(days=35))
        .order_by(DutyRecord.starts_at)
    )


@router.post("/{driver_id}/duty", status_code=201)
def add_duty(
    driver_id: uuid.UUID, body: DutyIn, db: Db, me: Principal = require("drivers:write", "duty:own")
) -> DutyOut:
    driver = own_driver(db, driver_id, me)
    if not me.can("drivers:write") and driver.user_id != me.user.id:
        raise not_found()
    if body.ends_at <= body.starts_at or body.ends_at > now() or body.ends_at - body.starts_at > dt.timedelta(days=7):
        raise ApiError(422, "validation_error", "ends_at")
    if body.supersedes_id:
        original = db.get(DutyRecord, body.supersedes_id)
        if original is None or original.driver_id != driver_id or body.reason is None:
            raise ApiError(422, "validation_error", "supersedes_id")
        if original.source == "tachograph":
            # Tachograph data is corrected in the tachograph, never here.
            raise ApiError(403, "forbidden", "tachograph_record")
        if db.scalar(select(DutyRecord.id).where(DutyRecord.supersedes_id == original.id)):
            raise ApiError(409, "conflict", "already_superseded")
    clash = [
        r
        for r in current_records(db, [driver_id])[driver_id]
        if r.id != body.supersedes_id and r.starts_at < body.ends_at and r.ends_at > body.starts_at
    ]
    if clash:
        raise ApiError(409, "schedule_conflict", str(clash[0].id))
    row = DutyRecord(driver_id=driver_id, source="manual", recorded_by=me.user.id, **body.model_dump())
    db.add(row)
    db.flush()
    audit(
        db,
        me,
        "driver.duty_corrected" if body.supersedes_id else "driver.duty_recorded",
        "driver",
        driver_id,
        kind=body.kind,
        starts_at=body.starts_at,
        ends_at=body.ends_at,
        reason=body.reason,
    )
    return row


@router.get("/{driver_id}/schedule")
def schedule(driver_id: uuid.UUID, db: Db, me: Principal = require("drivers:read")) -> list[dict]:
    own_driver(db, driver_id, me)
    rows = db.scalars(
        select(Shipment)
        .where(Shipment.driver_id == driver_id, Shipment.status.in_(ALLOCATED))
        .order_by(Shipment.scheduled_collection)
    )
    return [
        {
            "shipment": s.reference,
            "from": s.scheduled_collection,
            "until": s.scheduled_delivery,
            "status": s.status,
            "vehicle": s.vehicle and s.vehicle.registration,
            "lane": f"{s.listing.origin.name_pl} → {s.listing.destination.name_pl}",
        }
        for s in rows
    ]
