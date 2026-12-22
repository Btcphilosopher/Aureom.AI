"""Live updates for the control centre."""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections import defaultdict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any


class EventBus:
    """In-process fan-out. Slow subscribers lose old events rather than holding up execution."""

    def __init__(self) -> None:
        self._queues: dict[str, set[asyncio.Queue[dict[str, Any]]]] = defaultdict(set)

    async def publish(self, org_id: str, event: dict[str, Any]) -> None:
        self._deliver(org_id, event)

    def _deliver(self, org_id: str, event: dict[str, Any]) -> None:
        for q in list(self._queues[org_id]):
            if q.full():
                q.get_nowait()
            q.put_nowait(event)

    @asynccontextmanager
    async def subscribe(self, org_id: str) -> AsyncIterator[asyncio.Queue[dict[str, Any]]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(500)
        self._queues[org_id].add(q)
        try:
            yield q
        finally:
            self._queues[org_id].discard(q)

    async def close(self) -> None:
        return None


class RedisEventBus(EventBus):
    """Carries events between API and worker processes."""

    def __init__(self, url: str) -> None:
        super().__init__()
        from redis.asyncio import Redis

        self._redis = Redis.from_url(url)
        self._task: asyncio.Task[None] | None = None

    async def publish(self, org_id: str, event: dict[str, Any]) -> None:
        # Losing a live update is acceptable; the database stays the source of truth.
        with contextlib.suppress(OSError, Exception):
            await self._redis.publish(f"genii:events:{org_id}", json.dumps(event, default=str))

    @asynccontextmanager
    async def subscribe(self, org_id: str) -> AsyncIterator[asyncio.Queue[dict[str, Any]]]:
        if self._task is None:
            self._task = asyncio.create_task(self._listen())
        async with super().subscribe(org_id) as q:
            yield q

    async def _listen(self) -> None:
        async with self._redis.pubsub() as channel:
            await channel.psubscribe("genii:events:*")
            async for message in channel.listen():
                if message["type"] == "pmessage":
                    self._deliver(message["channel"].decode().rsplit(":", 1)[-1], json.loads(message["data"]))

    async def close(self) -> None:
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
        await self._redis.aclose()
