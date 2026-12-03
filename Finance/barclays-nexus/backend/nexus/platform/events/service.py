"""Domain events: transactional outbox, dispatcher and in-process bus.

``publish`` writes to ``platform.outbox_event`` inside the caller's transaction. The dispatcher moves
committed events to the in-process ``EventBus`` (and, from Phase 7, optionally to Kafka). Subscribers must be
idempotent on ``event_id``.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from nexus.core import clock
from nexus.platform.events.models import OutboxEvent

log = logging.getLogger("nexus.events")


@dataclass(frozen=True)
class DomainEvent:
    event_id: str
    event_type: str
    aggregate_type: str
    aggregate_id: str
    occurred_at: datetime
    payload: dict[str, Any]

    def as_message(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "event_type": self.event_type,
            "aggregate_type": self.aggregate_type,
            "aggregate_id": self.aggregate_id,
            "occurred_at": self.occurred_at.isoformat(),
            "payload": self.payload,
        }


def publish(db: Session, event_type: str, aggregate_type: str, aggregate_id: str | uuid.UUID, payload: dict[str, Any]) -> None:
    db.add(
        OutboxEvent(
            event_type=event_type,
            aggregate_type=aggregate_type,
            aggregate_id=str(aggregate_id),
            payload=payload,
            occurred_at=clock.now(),
        )
    )


Subscriber = Callable[[DomainEvent], None]


class EventBus:
    """In-process publish/subscribe. Handlers run on the dispatcher's event loop and must not block."""

    def __init__(self) -> None:
        self._subscribers: list[Subscriber] = []

    def subscribe(self, handler: Subscriber) -> Callable[[], None]:
        self._subscribers.append(handler)
        return lambda: self._subscribers.remove(handler)

    def deliver(self, event: DomainEvent) -> None:
        for handler in list(self._subscribers):
            try:
                handler(event)
            except Exception:  # a faulty subscriber must not stop delivery to others
                log.exception("Event subscriber failed", extra={"event_id": event.event_id})


bus = EventBus()


def dispatch_pending(db: Session, limit: int = 200) -> list[DomainEvent]:
    """Claim and mark a batch of undispatched events. Safe with several dispatchers (SKIP LOCKED)."""
    rows = db.execute(
        select(OutboxEvent)
        .where(OutboxEvent.dispatched_at.is_(None))
        .order_by(OutboxEvent.id)
        .limit(limit)
        .with_for_update(skip_locked=True)
    ).scalars().all()
    events = []
    now = clock.now()
    for row in rows:
        row.dispatched_at = now
        events.append(
            DomainEvent(str(row.event_id), row.event_type, row.aggregate_type, row.aggregate_id, row.occurred_at, row.payload)
        )
    return events


async def run_dispatcher(stop: asyncio.Event, poll_seconds: float) -> None:
    from starlette.concurrency import run_in_threadpool

    from nexus.core.db import session_factory

    def _claim() -> list[DomainEvent]:
        with session_factory()() as db:
            events = dispatch_pending(db)
            db.commit()
            return events

    while not stop.is_set():
        try:
            for event in await run_in_threadpool(_claim):
                bus.deliver(event)
        except Exception:
            log.exception("Outbox dispatch failed; will retry")
        try:
            await asyncio.wait_for(stop.wait(), timeout=poll_seconds)
        except TimeoutError:
            pass
