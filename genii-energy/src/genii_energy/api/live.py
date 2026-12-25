"""One WebSocket per page. It says what changed; the page then asks for it."""

from __future__ import annotations

import asyncio
import logging
from contextlib import suppress
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy import func, select

from genii_energy.api.deps import COOKIE, hurdle, look_up
from genii_energy.db import tables as t
from genii_energy.db.base import Database

router = APIRouter()
log = logging.getLogger("genii_energy.live")


class Hub:
    """Reads the table of changes once for all pages of this process."""

    def __init__(self, db: Database, every: float = 0.4) -> None:
        self.db, self.every = db, every
        self.pages: dict[asyncio.Queue[dict[str, Any]], str] = {}
        self._task: asyncio.Task[None] | None = None
        self._last = 0

    def _newest(self) -> int:
        with self.db.session() as s:
            return s.scalar(select(func.max(t.Change.id))) or 0

    def _read(self) -> list[tuple[int, str, dict[str, Any]]]:
        with self.db.session() as s:
            rows = s.scalars(select(t.Change).where(t.Change.id > self._last).order_by(t.Change.id).limit(500))
            return [(r.id, r.organisation_id, {"topic": r.topic, "id": r.object_id, **r.detail}) for r in rows]

    async def _run(self) -> None:
        self._last = await asyncio.to_thread(self._newest)
        while self.pages:
            await asyncio.sleep(self.every)
            try:
                rows = await asyncio.to_thread(self._read)
            except Exception:
                log.exception("The changes could not be read")
                await asyncio.sleep(2)
                continue
            for number, org, event in rows:
                self._last = max(self._last, number)
                for queue, owner in self.pages.items():
                    if owner == org:
                        with suppress(asyncio.QueueFull):
                            queue.put_nowait(event)

    def join(self, org: str) -> asyncio.Queue[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(1000)
        self.pages[queue] = org
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run())
        return queue

    def leave(self, queue: asyncio.Queue[dict[str, Any]]) -> None:
        self.pages.pop(queue, None)


def who(db: Database, token: str | None) -> str | None:
    with db.session() as s:
        p = look_up(s, token)
        return p.organisation.id if p and hurdle(p) is None else None


@router.websocket("/ws")
async def live(ws: WebSocket) -> None:
    """Announces changes of models, runs, messages, reports and data of the organisation."""
    app = ws.app
    origin = ws.headers.get("origin")
    if origin and urlsplit(origin).netloc != ws.headers.get("host") and origin not in app.state.settings.cors_origins:
        await ws.close(4403)
        return
    token = ws.cookies.get(COOKIE)
    org = await asyncio.to_thread(who, app.state.db, token)
    if org is None:
        await ws.close(4401)
        return
    await ws.accept()
    hub: Hub = app.state.hub
    queue = hub.join(org)
    reader = asyncio.create_task(ws.receive_text())
    getter: asyncio.Task[dict[str, Any]] | None = None
    quiet = 0
    try:
        await ws.send_json({"topic": "hello"})
        while True:
            getter = asyncio.create_task(queue.get())
            done, _ = await asyncio.wait({getter, reader}, timeout=20, return_when=asyncio.FIRST_COMPLETED)
            if reader in done:
                reader.result()  # Raises when the page has gone.
                reader = asyncio.create_task(ws.receive_text())
            if getter in done:
                await ws.send_json(getter.result())
                continue
            getter.cancel()
            if not done:
                quiet += 1
                await ws.send_json({"topic": "alive"})
                if quiet % 3 == 0 and await asyncio.to_thread(who, app.state.db, token) != org:
                    await ws.close(4401)
                    return
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        reader.cancel()
        if getter:
            getter.cancel()
        hub.leave(queue)
