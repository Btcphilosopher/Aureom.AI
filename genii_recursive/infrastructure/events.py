"""What happened in a run, in order. The dashboard and the command line only ever show these and the run's state."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Callable
from typing import Any

from pydantic import BaseModel, Field


class Event(BaseModel):
    sequence: int
    at: float
    kind: str
    node_id: str | None = None
    branch_id: str | None = None
    data: dict[str, Any] = Field(default_factory=dict)


class EventLog:
    def __init__(self, listener: Callable[[Event], None] | None = None) -> None:
        self.events: list[Event] = []
        self.closed = False
        self._listener = listener
        self._changed = asyncio.Event()

    def add(self, kind: str, node_id: str | None = None, branch_id: str | None = None, **data: Any) -> None:
        event = Event(sequence=len(self.events) + 1, at=time.time(), kind=kind, node_id=node_id, branch_id=branch_id, data=data)
        self.events.append(event)
        if self._listener:
            self._listener(event)
        self._wake()

    def close(self) -> None:
        self.closed = True
        self._wake()

    def _wake(self) -> None:
        self._changed.set()
        self._changed = asyncio.Event()

    async def follow(self, after: int = 0) -> AsyncIterator[Event]:
        """Every event after `after`, then new ones as they come, until the run is over."""
        position = after
        while True:
            changed = self._changed
            while position < len(self.events):
                yield self.events[position]
                position += 1
            if self.closed:
                return
            await changed.wait()
