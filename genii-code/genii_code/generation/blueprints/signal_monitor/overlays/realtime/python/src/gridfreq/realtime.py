"""Real-time ingestion: readings are checked, stored, analysed as they arrive and pushed to subscribers.

Three interfaces share one monitor:

    POST /api/v1/live/readings   a batch of readings
    GET  /api/v1/live/stream     server-sent events, one per accepted batch
    GET  /api/v1/live/state      current value, rate of change and open alarms
"""

from __future__ import annotations

import asyncio
import json
import math
import threading
import time
from collections import deque
from collections.abc import AsyncIterator, Callable

import numpy as np
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from gridfreq.series import NS, FrequencySeries, iso
from gridfreq.settings import Thresholds
from gridfreq.store import HistoryStore


class Reading(BaseModel):
    time_ns: int
    hz: float


class Batch(BaseModel):
    readings: list[Reading] = Field(min_length=1, max_length=100_000)


class Alarm(BaseModel):
    kind: str  # limit_excursion | rocof
    severity: str
    since_ns: int
    since: str
    peak: float


class LiveUpdate(BaseModel):
    """State after a batch. `readings` holds the accepted part of the batch, for live charts."""

    sequence: int
    time_ns: int | None = None
    time: str | None = None
    frequency: float | None = None
    rocof: float | None = None
    accepted: int = 0
    rejected: int = 0
    late: int = 0
    alarms: list[Alarm] = []
    #: Alarms that ended with this batch.
    cleared: list[Alarm] = []
    readings: list[Reading] = []


class LiveMonitor:
    """Incremental detection with bounded memory.

    An alarm opens when a limit is crossed and closes after the signal has stayed inside it for `hold`
    seconds, so a frequency hovering at the limit is one alarm and not dozens.
    """

    def __init__(self, store: HistoryStore, thresholds: Thresholds | None = None, *, hold: float = 2.0) -> None:
        self.store = store
        self.limits = thresholds or Thresholds()
        self.hold_ns = round(hold * NS)
        self._window: deque[tuple[int, float]] = deque()
        self._alarms: dict[str, Alarm] = {}
        self._last_outside: dict[str, int] = {}
        self._last_ns: int | None = None
        self._lock = threading.Lock()
        self._subscribers: set[Callable[[LiveUpdate], None]] = set()
        self.state = LiveUpdate(sequence=0)

    def ingest(self, readings: list[tuple[int, float]]) -> LiveUpdate:
        """Process a batch. Late readings are stored but do not change alarms that have moved on."""
        low, high = (self.limits.nominal * (1 + s * self.limits.plausible) for s in (-1, 1))
        with self._lock:
            valid = sorted((t, v) for t, v in readings if math.isfinite(v) and low <= v <= high)
            self.store.append_readings(valid)
            cleared: list[Alarm] = []
            fresh = [(t, v) for t, v in valid if self._last_ns is None or t > self._last_ns]
            rate = self.state.rocof
            for time_ns, value in fresh:
                rate = self._advance(time_ns, value, cleared)
            last = fresh[-1] if fresh else None
            self.state = LiveUpdate(
                sequence=self.state.sequence + 1, time_ns=last[0] if last else self.state.time_ns, time=iso(last[0]) if last else self.state.time,
                frequency=last[1] if last else self.state.frequency, rocof=rate, accepted=len(valid), rejected=len(readings) - len(valid),
                late=len(valid) - len(fresh), alarms=list(self._alarms.values()), cleared=cleared,
                readings=[Reading(time_ns=t, hz=v) for t, v in fresh[-2000:]],
            )  # fmt: skip
            update, subscribers = self.state, list(self._subscribers)
        for notify in subscribers:
            notify(update)
        return update

    def _advance(self, time_ns: int, value: float, cleared: list[Alarm]) -> float | None:
        self._last_ns = time_ns
        window_ns = round(self.limits.rocof_window * NS)
        self._window.append((time_ns, value))
        while self._window and time_ns - self._window[0][0] > window_ns:
            self._window.popleft()
        rate = self._slope(window_ns)
        deviation = value - self.limits.nominal
        self._track("limit_excursion", time_ns, value, abs(deviation) > self.limits.operational, abs(deviation) > self.limits.statutory, cleared)
        if rate is not None:
            self._track("rocof", time_ns, rate, abs(rate) > self.limits.rocof_warning, abs(rate) > self.limits.rocof_critical, cleared)
        return rate

    def _slope(self, window_ns: int) -> float | None:
        """Least-squares slope over the window, once it is at least 80 % covered."""
        if len(self._window) < 3 or self._window[-1][0] - self._window[0][0] < 0.8 * window_ns:
            return None
        origin = self._window[0][0]
        t = np.array([(time_ns - origin) / NS for time_ns, _ in self._window])
        v = np.array([value for _, value in self._window])
        t -= t.mean()
        return float(t @ v / (t @ t))

    def _track(self, kind: str, time_ns: int, value: float, outside: bool, critical: bool, cleared: list[Alarm]) -> None:
        alarm = self._alarms.get(kind)
        reference = self.limits.nominal if kind == "limit_excursion" else 0.0
        if outside:
            self._last_outside[kind] = time_ns
            if alarm is None:
                self._alarms[kind] = Alarm(kind=kind, severity="critical" if critical else "warning", since_ns=time_ns, since=iso(time_ns), peak=value)
            else:
                if abs(value - reference) > abs(alarm.peak - reference):
                    alarm.peak = value
                if critical:
                    alarm.severity = "critical"
        elif alarm is not None and time_ns - self._last_outside[kind] >= self.hold_ns:
            cleared.append(self._alarms.pop(kind))

    # ------------------------------------------------------------------ subscriptions

    def subscribe(self, notify: Callable[[LiveUpdate], None]) -> Callable[[], None]:
        with self._lock:
            self._subscribers.add(notify)

        def cancel() -> None:
            with self._lock:
                self._subscribers.discard(notify)

        return cancel

    async def stream(self, disconnected: Callable[[], object] | None = None, *, heartbeat: float = 15.0) -> AsyncIterator[str]:
        """Server-sent events. A subscriber that falls behind loses its oldest updates, not the newest."""
        queue: asyncio.Queue[LiveUpdate] = asyncio.Queue(maxsize=100)
        loop = asyncio.get_running_loop()

        def deliver(update: LiveUpdate) -> None:
            if queue.full():
                queue.get_nowait()
            queue.put_nowait(update)

        cancel = self.subscribe(lambda update: loop.call_soon_threadsafe(deliver, update))
        try:
            yield f"data: {self.state.model_dump_json()}\n\n"
            while disconnected is None or not await disconnected():
                try:
                    update = await asyncio.wait_for(queue.get(), heartbeat)
                    yield f"id: {update.sequence}\ndata: {update.model_dump_json()}\n\n"
                except TimeoutError:
                    yield ": still here\n\n"
        finally:
            cancel()


def add_routes(app: FastAPI, monitor: LiveMonitor) -> None:
    @app.post("/api/v1/live/readings")
    def ingest(batch: Batch) -> LiveUpdate:
        update = monitor.ingest([(r.time_ns, r.hz) for r in batch.readings])
        if update.accepted == 0:
            raise HTTPException(422, "No reading in the batch is a plausible frequency.")
        return update

    @app.get("/api/v1/live/state")
    def state() -> LiveUpdate:
        return monitor.state

    @app.get("/api/v1/live/stream")
    async def stream(request: Request) -> StreamingResponse:
        return StreamingResponse(monitor.stream(request.is_disconnected), media_type="text/event-stream", headers={"Cache-Control": "no-store"})


def replay(series: FrequencySeries, url: str, speed: float = 1.0, *, batch_seconds: float = 0.5) -> int:
    """Send a recorded series to a running server, re-stamped as if it were being measured now."""
    from urllib.request import Request as HttpRequest
    from urllib.request import urlopen

    size = max(1, round(batch_seconds * speed * series.rate))
    started, origin, sent = time.monotonic(), time.time_ns(), 0
    for first in range(0, len(series), size):
        readings = [{"time_ns": origin + series.time_ns(i) - series.start_ns, "hz": float(series.values[i])}
                    for i in range(first, min(first + size, len(series))) if math.isfinite(series.values[i])]  # fmt: skip
        wait = started + first / series.rate / speed - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        if readings:
            request = HttpRequest(f"{url.rstrip('/')}/api/v1/live/readings", json.dumps({"readings": readings}).encode(), {"Content-Type": "application/json"})
            with urlopen(request, timeout=10) as response:
                response.read()
            sent += len(readings)
    return sent
