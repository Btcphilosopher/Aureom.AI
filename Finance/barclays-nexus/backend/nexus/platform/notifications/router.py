from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from nexus.core.context import Actor
from nexus.core.db import get_db
from nexus.platform.iam.deps import current_actor
from nexus.platform.notifications import service as notifications

router = APIRouter(prefix="/api/v1/notifications", tags=["Notifications"])


class NotificationOut(BaseModel):
    id: uuid.UUID
    severity: str
    category: str
    title: str
    body: str | None
    link: str | None
    resource_type: str | None
    resource_ref: str | None
    created_at: datetime
    read_at: datetime | None


class NotificationList(BaseModel):
    unread: int
    items: list[NotificationOut]


class MarkRead(BaseModel):
    ids: list[uuid.UUID] | None = None


@router.get("", response_model=NotificationList)
def list_notifications(unread_only: bool = False, db: Session = Depends(get_db), actor: Actor = Depends(current_actor)) -> NotificationList:
    items = notifications.list_for(db, actor.user_id, unread_only=unread_only)
    return NotificationList(unread=notifications.unread_count(db, actor.user_id),
                            items=[NotificationOut.model_validate(n, from_attributes=True) for n in items])


@router.post("/read", summary="Mark notifications read (all when ids omitted)")
def mark_read(body: MarkRead, db: Session = Depends(get_db), actor: Actor = Depends(current_actor)) -> dict[str, int]:
    return {"updated": notifications.mark_read(db, actor.user_id, body.ids)}
