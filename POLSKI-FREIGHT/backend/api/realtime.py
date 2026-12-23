"""WebSocket feed of a company's shipment, offer and position events."""

import asyncio
import contextlib

import redis.asyncio as aioredis
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool

from backend.core.config import settings
from backend.core.db import SessionLocal
from backend.core.deps import load_principal
from backend.core.errors import ApiError
from backend.core.events import channel

router = APIRouter()
UNAUTHORISED = 4401


def _channel_for(token: str) -> str | None:
    with SessionLocal() as db:
        try:
            principal = load_principal(db, token)
        except ApiError:
            return None
        # Drivers receive their work through the API, not their company's whole feed.
        return None if principal.role == "driver" else channel(principal.company.id)


@router.websocket("/ws")
async def feed(socket: WebSocket) -> None:
    """The first message must be the access token, which keeps it out of URLs and proxy logs.

    The socket closes when the token's lifetime ends; the client reconnects with a fresh one.
    """
    await socket.accept()
    try:
        token = await asyncio.wait_for(socket.receive_text(), timeout=10)
    except (TimeoutError, WebSocketDisconnect):
        with contextlib.suppress(RuntimeError):
            await socket.close(UNAUTHORISED)
        return
    name = await run_in_threadpool(_channel_for, token)
    if name is None:
        await socket.close(UNAUTHORISED)
        return
    connection = aioredis.Redis.from_url(settings().redis_url)
    pubsub = connection.pubsub()

    async def forward() -> None:
        async for message in pubsub.listen():
            if message["type"] == "message":
                await socket.send_text(message["data"].decode())

    async def until_closed() -> None:
        while True:
            await socket.receive_text()

    try:
        await pubsub.subscribe(name)
        await socket.send_text('{"type":"ready"}')
        tasks = [asyncio.create_task(forward()), asyncio.create_task(until_closed())]
        done, pending = await asyncio.wait(
            tasks, timeout=settings().access_token_minutes * 60, return_when=asyncio.FIRST_COMPLETED
        )
        for task in pending:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if not done:
            await socket.close(UNAUTHORISED)
    finally:
        await pubsub.aclose()
        await connection.aclose()
