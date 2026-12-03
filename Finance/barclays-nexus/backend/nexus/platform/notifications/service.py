from __future__ import annotations

import uuid
from collections.abc import Iterable

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from nexus.core import clock
from nexus.platform.notifications.models import Notification


def notify(
    db: Session,
    recipients: Iterable[uuid.UUID],
    *,
    category: str,
    title: str,
    body: str | None = None,
    severity: str = "INFO",
    link: str | None = None,
    resource_type: str | None = None,
    resource_ref: str | None = None,
    exclude: Iterable[uuid.UUID] = (),
) -> int:
    excluded = set(exclude)
    n = 0
    for user_id in dict.fromkeys(recipients):  # de-duplicate, keep order
        if user_id in excluded:
            continue
        db.add(
            Notification(
                recipient_id=user_id, category=category, title=title, body=body, severity=severity, link=link,
                resource_type=resource_type, resource_ref=resource_ref, created_at=clock.now(),
            )
        )
        n += 1
    return n


def list_for(db: Session, user_id: uuid.UUID, *, unread_only: bool = False, limit: int = 50) -> list[Notification]:
    q = select(Notification).where(Notification.recipient_id == user_id)
    if unread_only:
        q = q.where(Notification.read_at.is_(None))
    return list(db.execute(q.order_by(Notification.created_at.desc()).limit(limit)).scalars())


def unread_count(db: Session, user_id: uuid.UUID) -> int:
    return db.execute(
        select(func.count()).where(Notification.recipient_id == user_id, Notification.read_at.is_(None))
    ).scalar_one()


def mark_read(db: Session, user_id: uuid.UUID, ids: list[uuid.UUID] | None) -> int:
    stmt = update(Notification).where(Notification.recipient_id == user_id, Notification.read_at.is_(None))
    if ids is not None:
        stmt = stmt.where(Notification.id.in_(ids))
    return db.execute(stmt.values(read_at=clock.now())).rowcount
