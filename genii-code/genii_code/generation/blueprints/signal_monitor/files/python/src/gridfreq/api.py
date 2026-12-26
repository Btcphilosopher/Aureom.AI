"""HTTP interface used by the dashboard. The examples in `contract/` are generated from it."""

from __future__ import annotations

import io
import math
from typing import Annotated, Literal

import numpy as np
from fastapi import FastAPI, HTTPException, Query, Request, Response
from pydantic import BaseModel

from gridfreq import __version__, kernels, report
from gridfreq.analysis import Analysis, analyse
from gridfreq.ingest import IngestError, read_csv
from gridfreq.series import iso
from gridfreq.settings import Thresholds
from gridfreq.store import HistoryStore

MAX_UPLOAD = 200_000_000


class Status(BaseModel):
    version: str
    backend: str
    readings: int
    first: str | None
    last: str | None
    first_ns: int | None
    last_ns: int | None
    thresholds: dict


class SeriesView(BaseModel):
    """Chart data: one entry per bucket, null where the bucket holds no reading."""

    start_ns: int
    end_ns: int
    rate: float
    time_ns: list[int]
    low: list[float | None]
    high: list[float | None]
    mean: list[float | None]


class PeakView(BaseModel):
    frequency: float
    amplitude: float
    prominence: float


class SpectrumView(BaseModel):
    frequency: list[float]
    density: list[float]
    resolution: float
    peaks: list[PeakView]


class EventView(BaseModel):
    kind: str
    severity: Literal["info", "warning", "critical"]
    start: str
    end: str
    start_ns: int
    end_ns: int
    seconds: float
    peak: float | None
    description: str


class ImportResult(BaseModel):
    stored: int
    report: dict


def _numbers(values) -> list[float | None]:
    return [round(float(v), 6) if math.isfinite(v) else None for v in values]


Start = Annotated[int | None, Query(description="Start of the period, nanoseconds since 1970 (inclusive)")]
End = Annotated[int | None, Query(description="End of the period, nanoseconds since 1970 (exclusive)")]


def create_app(store: HistoryStore, thresholds: Thresholds | None = None) -> FastAPI:
    limits = thresholds or Thresholds()
    app = FastAPI(title="@{title}", version=__version__)
    app.state.store, app.state.thresholds = store, limits
    cache: dict[tuple, Analysis] = {}

    def analysed(start_ns: int | None, end_ns: int | None) -> Analysis:
        """Analysis of a period, reused until the stored readings change."""
        key = (start_ns, end_ns, store.extent())
        if key not in cache:
            try:
                result = analyse(store.load(start_ns, end_ns), limits)
            except LookupError as exc:
                raise HTTPException(404, str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            if len(cache) >= 8:
                cache.pop(next(iter(cache)))
            cache[key] = result
        return cache[key]

    @app.get("/api/v1/status")
    def status() -> Status:
        extent = store.extent()
        first, last, count = extent or (None, None, 0)
        return Status(version=__version__, backend=kernels.backend(), readings=count, first=iso(first) if first is not None else None,
                      last=iso(last) if last is not None else None, first_ns=first, last_ns=last, thresholds=limits.as_dict())  # fmt: skip

    @app.get("/api/v1/series")
    def series(start_ns: Start = None, end_ns: End = None, points: Annotated[int, Query(ge=2, le=5000)] = 800) -> SeriesView:
        try:
            data = store.load(start_ns, end_ns)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        buckets = min(points, len(data))
        low, high, mean = kernels.envelope(data.values, buckets)
        times = [data.time_ns(b * len(data) // buckets) for b in range(buckets)]
        return SeriesView(start_ns=data.start_ns, end_ns=data.end_ns, rate=data.rate, time_ns=times, low=_numbers(low), high=_numbers(high), mean=_numbers(mean))

    @app.get("/api/v1/summary")
    def summary(start_ns: Start = None, end_ns: End = None) -> dict:
        return analysed(start_ns, end_ns).summary

    @app.get("/api/v1/spectrum")
    def spectrum(start_ns: Start = None, end_ns: End = None, max_frequency: float = 2.0) -> SpectrumView:
        result = analysed(start_ns, end_ns).spectrum
        shown = (result.frequencies > 0) & (result.frequencies <= max_frequency)
        return SpectrumView(
            frequency=np.round(result.frequencies[shown], 6).tolist(), density=result.density[shown].tolist(), resolution=result.resolution,
            peaks=[PeakView(frequency=p.frequency, amplitude=p.amplitude, prominence=p.prominence) for p in result.peaks[:10]],
        )  # fmt: skip

    @app.get("/api/v1/events")
    def events(start_ns: Start = None, end_ns: End = None, kind: str | None = None) -> list[EventView]:
        found = [e for e in analysed(start_ns, end_ns).events if kind is None or e.kind == kind]
        return [EventView(**{**e.as_dict(), "peak": e.peak if math.isfinite(e.peak) else None}) for e in found]

    @app.get("/api/v1/report")
    def get_report(start_ns: Start = None, end_ns: End = None, format: Literal["markdown", "html", "json"] = "markdown") -> Response:
        analysis = analysed(start_ns, end_ns)
        if format == "json":
            return Response(report.to_json(analysis), media_type="application/json")
        if format == "html":
            return Response(report.to_html(analysis, limits), media_type="text/html")
        return Response(report.to_markdown(analysis, limits), media_type="text/markdown")

    @app.post("/api/v1/import")
    async def import_csv(request: Request) -> ImportResult:
        """Store a CSV file sent as the request body."""
        body = b""
        async for chunk in request.stream():
            body += chunk
            if len(body) > MAX_UPLOAD:
                raise HTTPException(413, f"The file is larger than {MAX_UPLOAD // 1_000_000} MB.")
        try:
            data, ingested = read_csv(io.StringIO(body.decode("utf-8-sig"), newline=""), thresholds=limits)
        except (IngestError, UnicodeDecodeError) as exc:
            raise HTTPException(422, str(exc)) from exc
        return ImportResult(stored=store.append(data), report=ingested.as_dict())
#% if r_statistics

    @app.get("/api/v1/statistics")
    def statistics(start_ns: Start = None, end_ns: End = None) -> dict:
        """Tail risk, persistence and distribution of the deviations, computed in R."""
        from gridfreq import statistics_r

        try:
            return statistics_r.run(analysed(start_ns, end_ns).cleaned.despiked, limits)
        except statistics_r.RUnavailable as exc:
            raise HTTPException(503, str(exc)) from exc
#% endif
#% if realtime

    from gridfreq.realtime import LiveMonitor, add_routes

    app.state.live = LiveMonitor(store, limits)
    add_routes(app, app.state.live)
#% endif

    return app
