"""WebSocket hub: pushes committed domain events to connected users who may see the underlying record.

Authentication uses the same session as HTTP (cookie or ``?token=``). Browser connections must come from an
allowed Origin (prevents cross-site WebSocket hijacking). Sessions are re-validated periodically, so logout,
revocation and expiry also end the live feed.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import uuid
from dataclasses import dataclass, field

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from nexus.core.config import get_settings
from nexus.core.context import Actor
from nexus.core.db import session_factory
from nexus.core.errors import NexusError
from nexus.modules.crm import policy as client_policy
from nexus.modules.crm.models import LegalEntity
from nexus.modules.deal import policy as deal_policy
from nexus.modules.deal.models import Transaction
from nexus.platform.events.service import DomainEvent, bus
from nexus.platform.iam import service as iam

log = logging.getLogger("nexus.realtime")
router = APIRouter(tags=["Realtime"])
REVALIDATE_SECONDS = 60


@dataclass(eq=False)
class Connection:
    actor: Actor
    token: str
    queue: asyncio.Queue = field(default_factory=lambda: asyncio.Queue(maxsize=500))


class Hub:
    def __init__(self) -> None:
        self.connections: set[Connection] = set()
        self._loop: asyncio.AbstractEventLoop | None = None

    def attach(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop
        bus.subscribe(self.on_event)

    def on_event(self, event: DomainEvent) -> None:
        if self.connections and self._loop is not None:
            self._loop.create_task(self._fanout(event))

    async def _fanout(self, event: DomainEvent) -> None:
        targets = await run_in_threadpool(self._recipients, event, list(self.connections))
        message = event.as_message()
        for conn in targets:
            try:
                conn.queue.put_nowait(message)
            except asyncio.QueueFull:
                log.warning("Dropping event for slow WebSocket client %s", conn.actor.username)

    @staticmethod
    def _recipients(event: DomainEvent, conns: list[Connection]) -> list[Connection]:
        with session_factory()() as db:
            txn_id: str | None = None
            if event.aggregate_type == "transaction":
                txn_id = event.aggregate_id
            elif event.aggregate_type == "approval" and event.payload.get("subject_type") == "transaction":
                txn_id = event.payload.get("subject_id")
            if txn_id:
                row = db.execute(
                    select(Transaction, LegalEntity).join(LegalEntity, LegalEntity.id == Transaction.client_id)
                    .where(Transaction.id == uuid.UUID(txn_id))
                ).first()
                if row is None:
                    return []
                txn, client = row
                return [c for c in conns if deal_policy.can_read(c.actor, txn, client)]
            if event.aggregate_type == "client":
                client = db.get(LegalEntity, uuid.UUID(event.aggregate_id))
                return [c for c in conns if client and c.actor.has("client.read") and client_policy.can_read(c.actor, client)]
        return []


hub = Hub()


def _authenticate(token: str) -> Actor:
    with session_factory()() as db:
        session, user = iam.resolve_session(db, token)
        if user.mfa_enabled and not session.mfa_verified:
            raise NexusError("MFA required", code="MFA_REQUIRED")
        actor = iam.build_actor(db, user, session)
        db.commit()
        return actor


@router.websocket("/api/v1/ws")
async def events_socket(websocket: WebSocket) -> None:
    s = get_settings()
    origin = websocket.headers.get("origin")
    token = websocket.query_params.get("token") or websocket.cookies.get(s.session_cookie_name)
    if (origin and origin not in s.allowed_origins) or not token:
        await websocket.close(code=1008)
        return
    try:
        actor = await run_in_threadpool(_authenticate, token)
    except NexusError:
        await websocket.close(code=1008)
        return
    await websocket.accept()
    conn = Connection(actor, token)
    hub.connections.add(conn)
    await websocket.send_json({"event_type": "system.connected", "payload": {"user": actor.username}})

    async def pump() -> None:
        while True:
            try:
                message = await asyncio.wait_for(conn.queue.get(), timeout=REVALIDATE_SECONDS)
                await websocket.send_json(message)
            except TimeoutError:
                await run_in_threadpool(_authenticate, conn.token)  # raises when revoked/expired
                await websocket.send_json({"event_type": "system.heartbeat", "payload": {}})

    async def drain() -> None:
        while True:
            await websocket.receive_text()  # client pings; content ignored

    tasks = [asyncio.create_task(pump()), asyncio.create_task(drain())]
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for t in done:
            if (exc := t.exception()) and not isinstance(exc, WebSocketDisconnect | NexusError):
                log.warning("WebSocket closed with error: %r", exc)
    finally:
        for t in tasks:
            t.cancel()
        hub.connections.discard(conn)
        with contextlib.suppress(Exception):
            await websocket.close(code=1000)
