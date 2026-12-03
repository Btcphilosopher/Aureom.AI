from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from nexus.core.context import Actor
from nexus.core.db import get_db
from nexus.modules.crm import service
from nexus.modules.crm.models import LegalEntity
from nexus.modules.crm.schemas import ClientCreate, ClientDetail, ClientPage, ClientSummary, ClientUpdate
from nexus.platform.iam import service as iam
from nexus.platform.iam.deps import require

router = APIRouter(prefix="/api/v1/clients", tags=["Clients"])


def _detail(db: Session, c: LegalEntity) -> ClientDetail:
    names = iam.user_names(db, {c.relationship_manager_id})
    parent = db.get(LegalEntity, c.parent_id) if c.parent_id else None
    return ClientDetail.model_validate(c, from_attributes=True).model_copy(update={
        "relationship_manager_name": names.get(c.relationship_manager_id) if c.relationship_manager_id else None,
        "parent_name": parent.legal_name if parent else None,
    })


@router.get("", response_model=ClientPage)
def list_clients(
    q: str | None = Query(default=None, max_length=100), status: str | None = None, kyc_status: str | None = None,
    client_type: str | None = None, relationship_manager_id: uuid.UUID | None = None,
    page: int = Query(default=1, ge=1), page_size: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db), actor: Actor = Depends(require("client.read")),
) -> ClientPage:
    rows, total = service.list_clients(db, actor, q=q, status=status, kyc_status=kyc_status, client_type=client_type,
                                       relationship_manager_id=relationship_manager_id, page=page, page_size=page_size)
    items = [ClientSummary.model_validate(c, from_attributes=True).model_copy(update={"relationship_manager_name": rm})
             for c, rm in rows]
    return ClientPage(items=items, total=total, page=page, page_size=page_size)


@router.get("/{reference}", response_model=ClientDetail)
def get_client(reference: str, db: Session = Depends(get_db), actor: Actor = Depends(require("client.read"))) -> ClientDetail:
    return _detail(db, service.get_by_ref(db, actor, reference))


@router.post("", response_model=ClientDetail, status_code=201)
def create_client(body: ClientCreate, db: Session = Depends(get_db), actor: Actor = Depends(require("client.create"))) -> ClientDetail:
    return _detail(db, service.create(db, actor, body.model_dump()))


@router.patch("/{reference}", response_model=ClientDetail,
              summary="Update a client (status/KYC fields require client.kyc_manage)")
def update_client(reference: str, body: ClientUpdate, db: Session = Depends(get_db),
                  actor: Actor = Depends(require("client.update", "client.kyc_manage", any_of=True))) -> ClientDetail:
    client = service.get_by_ref(db, actor, reference)
    return _detail(db, service.update(db, actor, client.id, body.model_dump(exclude_unset=True)))
