"""Client (legal entity) service — Phase 1 core record."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from nexus.core import clock, ids
from nexus.core.context import Actor
from nexus.core.errors import Conflict, Forbidden, NotFound, ValidationFailed
from nexus.modules.crm import policy
from nexus.modules.crm.models import CLIENT_STATUSES, CLIENT_TYPES, KYC_STATUSES, RISK_CLASSES, LegalEntity
from nexus.platform.audit import service as audit
from nexus.platform.events import service as events
from nexus.platform.iam.models import User
from nexus.platform.search.service import SearchHit, like_pattern

COMPLIANCE_FIELDS = {"status", "kyc_status", "kyc_review_due"}
DESCRIPTIVE_FIELDS = {
    "short_name", "registered_address", "industry_sector", "risk_classification", "internal_credit_rating",
    "relationship_manager_id", "is_restricted", "notes",
}


def get(db: Session, actor: Actor, client_id: uuid.UUID, *, for_update: bool = False) -> LegalEntity:
    q = select(LegalEntity).where(LegalEntity.id == client_id)
    if for_update:
        q = q.with_for_update()
    client = db.execute(q).scalar_one_or_none()
    if client is None or not policy.can_read(actor, client):
        if client is not None:
            audit.record_failure(action="client.read", resource_type="client", resource_id=client.id,
                                 resource_ref=client.reference, actor=actor, details={"reason": "information_barrier"})
        raise NotFound("Client not found")
    return client


def get_by_ref(db: Session, actor: Actor, reference: str) -> LegalEntity:
    client_id = db.execute(select(LegalEntity.id).where(LegalEntity.reference == reference.upper())).scalar_one_or_none()
    if client_id is None:
        raise NotFound("Client not found")
    return get(db, actor, client_id)


def list_clients(
    db: Session, actor: Actor, *, q: str | None = None, status: str | None = None, kyc_status: str | None = None,
    client_type: str | None = None, relationship_manager_id: uuid.UUID | None = None, page: int = 1, page_size: int = 50,
) -> tuple[list[tuple[LegalEntity, str | None]], int]:
    stmt = (
        select(LegalEntity, User.full_name)
        .outerjoin(User, User.id == LegalEntity.relationship_manager_id)
        .where(policy.visible_condition(actor))
    )
    if q:
        pat = like_pattern(q)
        stmt = stmt.where(or_(LegalEntity.legal_name.ilike(pat), LegalEntity.reference.ilike(pat),
                              LegalEntity.lei.ilike(pat), LegalEntity.short_name.ilike(pat)))
    if status:
        stmt = stmt.where(LegalEntity.status == status)
    if kyc_status:
        stmt = stmt.where(LegalEntity.kyc_status == kyc_status)
    if client_type:
        stmt = stmt.where(LegalEntity.client_type == client_type)
    if relationship_manager_id:
        stmt = stmt.where(LegalEntity.relationship_manager_id == relationship_manager_id)
    total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()
    rows = db.execute(stmt.order_by(LegalEntity.legal_name).offset((page - 1) * page_size).limit(page_size)).all()
    return [(r[0], r[1]) for r in rows], total


def _validate_common(db: Session, data: dict[str, Any]) -> None:
    if data.get("client_type") is not None and data["client_type"] not in CLIENT_TYPES:
        raise ValidationFailed(f"client_type must be one of {', '.join(CLIENT_TYPES)}")
    if data.get("risk_classification") is not None and data["risk_classification"] not in RISK_CLASSES:
        raise ValidationFailed(f"risk_classification must be one of {', '.join(RISK_CLASSES)}")
    if data.get("status") is not None and data["status"] not in CLIENT_STATUSES:
        raise ValidationFailed(f"status must be one of {', '.join(CLIENT_STATUSES)}")
    if data.get("kyc_status") is not None and data["kyc_status"] not in KYC_STATUSES:
        raise ValidationFailed(f"kyc_status must be one of {', '.join(KYC_STATUSES)}")
    rm_id = data.get("relationship_manager_id")
    if rm_id is not None:
        rm = db.get(User, rm_id)
        if rm is None or not rm.is_active:
            raise ValidationFailed("Relationship manager must be an active user", code="INVALID_RM")


def create(db: Session, actor: Actor, data: dict[str, Any], *, is_synthetic: bool = False) -> LegalEntity:
    data = {k: v for k, v in data.items() if v is not None}
    _validate_common(db, data)
    if lei := data.get("lei"):
        data["lei"] = lei = lei.strip().upper()
        if not policy.lei_is_valid(lei):
            raise ValidationFailed("LEI fails the ISO 17442 format or check-digit test", code="INVALID_LEI")
        if db.execute(select(LegalEntity.id).where(LegalEntity.lei == lei)).first():
            raise Conflict("A client with this LEI already exists", code="DUPLICATE_LEI")
    if db.execute(select(LegalEntity.id).where(func.lower(LegalEntity.legal_name) == data["legal_name"].lower())).first():
        raise Conflict("A client with this legal name already exists", code="DUPLICATE_CLIENT")
    if (parent_id := data.get("parent_id")) is not None:
        get(db, actor, parent_id)
    data.setdefault("relationship_manager_id", actor.user_id)
    now = clock.now()
    client = LegalEntity(
        **data, reference=ids.client_ref(db), status="PROSPECT", kyc_status="NOT_STARTED",
        is_synthetic=is_synthetic, created_by=actor.user_id, created_at=now, updated_at=now, row_version=1,
    )
    db.add(client)
    db.flush()
    events.publish(db, "client.created", "client", client.id, _payload(client))
    audit.record(db, action="client.created", resource_type="client", resource_id=client.id,
                 resource_ref=client.reference, actor=actor, details={"legal_name": client.legal_name})
    return client


def update(db: Session, actor: Actor, client_id: uuid.UUID, changes: dict[str, Any]) -> LegalEntity:
    expected = changes.pop("expected_row_version")
    # `changes` holds only fields the caller sent: an explicit null (or blank text) clears an optional field.
    changes = {k: (None if isinstance(v, str) and not v.strip() else v) for k, v in changes.items()}
    columns = LegalEntity.__table__.c
    required = sorted(k for k, v in changes.items() if v is None and not columns[k].nullable)
    if required:
        raise ValidationFailed(f"{', '.join(required)} cannot be cleared", code="REQUIRED_FIELD")
    touched = set(changes)
    if touched & COMPLIANCE_FIELDS and not actor.has("client.kyc_manage"):
        audit.record_failure(action="client.update", resource_type="client", resource_id=client_id, actor=actor,
                             details={"reason": "kyc_manage_required", "fields": sorted(touched & COMPLIANCE_FIELDS)})
        raise Forbidden("Changing status or KYC fields requires client.kyc_manage", code="PERMISSION_DENIED")
    if touched & DESCRIPTIVE_FIELDS and not actor.has("client.update"):
        raise Forbidden("Requires permission client.update", code="PERMISSION_DENIED")
    _validate_common(db, changes)

    client = get(db, actor, client_id, for_update=True)
    if client.row_version != expected:
        raise Conflict("Client was modified by someone else; reload and retry", code="STALE_VERSION",
                       extra={"current_row_version": client.row_version})
    new_status = changes.get("status", client.status)
    new_kyc = changes.get("kyc_status", client.kyc_status)
    if new_status == "ACTIVE" and client.status != "ACTIVE" and new_kyc != "APPROVED":
        raise ValidationFailed("A client can only be activated with KYC APPROVED", code="KYC_NOT_APPROVED")

    diff = {}
    for field, value in changes.items():
        if getattr(client, field) != value:
            diff[field] = {"from": _s(getattr(client, field)), "to": _s(value)}
            setattr(client, field, value)
    if not diff:
        return client
    client.row_version += 1
    client.updated_at = clock.now()
    db.flush()
    events.publish(db, "client.updated", "client", client.id, {**_payload(client), "changes": diff})
    audit.record(db, action="client.updated", resource_type="client", resource_id=client.id,
                 resource_ref=client.reference, actor=actor, details=diff)
    return client


def search_provider(db: Session, actor: Actor, q: str, limit: int) -> list[SearchHit]:
    pat = like_pattern(q)
    rows = db.execute(
        select(LegalEntity)
        .where(policy.visible_condition(actor),
               or_(LegalEntity.legal_name.ilike(pat), LegalEntity.reference.ilike(pat), LegalEntity.lei.ilike(pat)))
        .order_by(func.similarity(LegalEntity.legal_name, q).desc())
        .limit(limit)
    ).scalars()
    return [
        SearchHit("client", str(c.id), c.reference, c.legal_name, f"{c.client_type.replace('_', ' ').title()} · {c.country_of_incorporation} · KYC {c.kyc_status}", f"/clients/{c.reference}")
        for c in rows
    ]


def _payload(c: LegalEntity) -> dict[str, Any]:
    return {"reference": c.reference, "legal_name": c.legal_name, "status": c.status, "kyc_status": c.kyc_status,
            "is_restricted": c.is_restricted, "relationship_manager_id": str(c.relationship_manager_id) if c.relationship_manager_id else None}


def _s(v: Any) -> Any:
    return v if isinstance(v, (str, int, bool, type(None))) else str(v)
