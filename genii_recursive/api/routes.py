"""The HTTP side: start and cancel runs, follow them live, look into every iteration, search memory.

It listens on this computer unless a token is set. Requests that a web page makes to it are refused by their Host and
Origin headers, so that no site a browser happens to show can start a run.
"""

from __future__ import annotations

import asyncio
import difflib
import json
import os
import re
import secrets
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from .. import __version__
from ..core.answers import same_answer
from ..core.config import Settings
from ..core.recursive_controller import NodeRecord, RecursiveEngine, RunRecord
from ..infrastructure.events import Event
from ..infrastructure.task_scheduler import Services
from ..memory.reasoning_memory import ReasoningMemory
from .graph import graph_of
from .runs import RunManager
from .schemas import CandidateView, Comparison, Graph, RunRequest, RunSummary, Status

LOOPBACK = {"127.0.0.1", "localhost", "::1", "[::1]"}
EXAMPLES = Path(__file__).parents[1] / "examples"
RESULTS = Path(__file__).parents[1] / "results"

router = APIRouter(prefix="/v1")


def manager_of(request: Request) -> RunManager:
    return request.app.state.runs


Runs = Annotated[RunManager, Depends(manager_of)]


async def _record(runs: RunManager, run_id: str) -> RunRecord:
    record = await runs.record(run_id)
    if record is None:
        raise HTTPException(404, f"There is no run {run_id}")
    return record


@router.get("/status")
async def status(runs: Runs) -> Status:
    engine = runs.engine
    backend = await engine.services.sandbox.backend()
    running, queued = runs.counts
    return Status(
        version=__version__, models={role: engine.models.get(role).identity for role in ("generator", "critic", "verifier")},
        model_problems=await engine.models.check(), separate_verifier=engine.models.independent("generator", "verifier"),
        sandbox=backend, sandbox_problem=engine.services.sandbox.reason or None if backend == "none" else None,
        scheduler=getattr(engine.scheduler, "name", "asyncio"),
        memory=runs.memory.engine.dialect.name if runs.memory else None, calibrated=engine.correctness.calibrated,
        calibration=engine.correctness.description, policy_active=engine.selector.active,
        observations=len(engine.selector.observations), running=running, queued=queued,
        limits=engine.settings.budget.model_dump() | engine.settings.recursion.model_dump(),
    )  # fmt: skip


@router.get("/runs")
async def list_runs(runs: Runs, limit: Annotated[int, Query(ge=1, le=500)] = 50) -> list[RunSummary]:
    return await runs.list(limit)


@router.post("/runs", status_code=202)
async def start_run(runs: Runs, body: RunRequest) -> RunSummary:
    try:
        return runs.submit(body)
    except ValueError as error:
        raise HTTPException(422, str(error)) from None


@router.get("/runs/{run_id}")
async def get_run(runs: Runs, run_id: str) -> RunRecord:
    return await _record(runs, run_id)


@router.get("/runs/{run_id}/graph")
async def get_graph(runs: Runs, run_id: str) -> Graph:
    return graph_of(await _record(runs, run_id), runs.events(run_id))


@router.post("/runs/{run_id}/cancel")
async def cancel_run(runs: Runs, run_id: str) -> dict[str, bool]:
    if run_id not in runs.entries:
        raise HTTPException(404, f"There is no run {run_id} in progress")
    return {"cancelled": runs.cancel(run_id)}


@router.get("/runs/{run_id}/events")
async def follow(
    runs: Runs, run_id: str, after: Annotated[int, Query(ge=0)] = 0, last_event_id: Annotated[int | None, Header()] = None
) -> StreamingResponse:
    """Server-sent events, from the beginning or after a given event, until the run is over."""
    entry = runs.entries.get(run_id)
    if entry is None:
        raise HTTPException(404, f"There is no run {run_id} whose events are kept")
    stream = entry.run.log.follow(last_event_id or after)
    return StreamingResponse(_as_sse(stream), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


async def _as_sse(events: AsyncIterator[Event]) -> AsyncIterator[str]:
    """A comment every 15 seconds keeps the connection open while a model is thinking."""
    pending: asyncio.Task[Event] | None = None
    try:
        while True:
            pending = pending or asyncio.ensure_future(anext(events))  # type: ignore[arg-type]
            done, _ = await asyncio.wait({pending}, timeout=15)
            if not done:
                yield ": still running\n\n"
                continue
            try:
                event = pending.result()
            except StopAsyncIteration:
                yield "event: end\ndata: {}\n\n"
                return
            pending = None
            yield f"id: {event.sequence}\nevent: {event.kind}\ndata: {event.model_dump_json()}\n\n"
    finally:
        if pending:
            pending.cancel()


def _view(record: RunRecord, candidate_id: str) -> tuple[CandidateView, NodeRecord]:
    for node in record.nodes.values():
        for step in node.iterations:
            if step.candidate_id == candidate_id:
                candidate = next(c for c in node.candidates if c.id == candidate_id)
                view = CandidateView(
                    candidate=candidate, report=step.report, quality=node.quality.get(candidate_id, step.quality), critique=step.critique,
                    accepted=step.accepted, reason=step.reason, is_best=node.best_id == candidate_id,
                )  # fmt: skip
                return view, node
    raise HTTPException(404, f"There is no candidate {candidate_id} in this run")


@router.get("/runs/{run_id}/candidates/{candidate_id}")
async def get_candidate(runs: Runs, run_id: str, candidate_id: str) -> CandidateView:
    return _view(await _record(runs, run_id), candidate_id)[0]


@router.get("/runs/{run_id}/compare")
async def compare(runs: Runs, run_id: str, a: str, b: str) -> Comparison:
    record = await _record(runs, run_id)
    (first, node), (second, _) = _view(record, a), _view(record, b)
    x, y = first.candidate, second.candidate
    outcomes = [{c.name: c.outcome.value for c in v.report.checks} for v in (first, second)]
    pairs = {n: tuple(o.get(n, "not run") for o in outcomes) for n in [*outcomes[0], *outcomes[1]]}
    same = x.answer_key is not None and x.answer_key == y.answer_key
    if not same and x.answer and y.answer and node.state and node.state.entry_point is None:
        same = same_answer(x.answer, y.answer, node.state.answer_kind, node.state.tolerance, node.state.choices)
    before, after = ((c.code or c.reasoning).splitlines() for c in (x, y))
    return Comparison(
        a=first, b=second, same_answer=same, difference=list(difflib.unified_diff(before, after, lineterm="", n=2))[2:],
        checks=[(name, one, other) for name, (one, other) in pairs.items() if one != other],
    )  # fmt: skip


@router.get("/memory")
async def search_memory(
    runs: Runs, q: Annotated[str, Query(min_length=2)], limit: Annotated[int, Query(ge=1, le=50)] = 10
) -> list[dict[str, Any]]:
    return await runs.memory.find(q, limit) if runs.memory else []


@router.get("/strategies")
async def strategies(runs: Runs) -> list[dict[str, Any]]:
    """Measured success of every strategy, by domain."""
    return runs.engine.selector.summary()


@router.get("/examples")
async def examples() -> list[dict[str, Any]]:
    return [json.loads(p.read_text(encoding="utf-8")) | {"name": p.stem} for p in sorted(EXAMPLES.glob("*.json"))]


@router.get("/benchmarks")
async def benchmarks() -> list[dict[str, Any]]:
    """The summaries of the benchmarks in `results/`."""
    found = []
    for path in sorted(RESULTS.glob("*/summary.json")):
        meta = path.with_name("meta.json")
        found.append(
            {"name": path.parent.name, "meta": json.loads(meta.read_text()) if meta.exists() else {}, **json.loads(path.read_text())}
        )
    return found


def build_engine(settings: Settings, services: Services | None = None) -> RecursiveEngine:
    memory = ReasoningMemory(settings.memory) if settings.memory.enabled else None
    return RecursiveEngine(settings, services=services, memory=memory)


def create_app(settings: Settings, engine: RecursiveEngine | None = None) -> FastAPI:
    token = os.environ.get(settings.api.token_env, "")
    if not token and settings.api.host not in LOOPBACK:
        raise ValueError(f"Set {settings.api.token_env} before listening on {settings.api.host}, or anyone could start runs")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.runs = RunManager(engine or build_engine(settings))
        yield
        await app.state.runs.close()

    app = FastAPI(title="GENII-RECURSIVE INTELLIGENCE", version=__version__, lifespan=lifespan)

    @app.middleware("http")
    async def guard(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        if not token:
            host = request.headers.get("host") or ""
            if re.sub(r":\d+$", "", host) not in LOOPBACK:
                return JSONResponse({"detail": "Without a token only this computer may ask"}, 403)
            origin = request.headers.get("origin")
            if origin and origin.split("://")[-1] != host:
                return JSONResponse({"detail": "Requests from other web pages are not accepted"}, 403)
        elif request.url.path != "/health":
            given = request.headers.get("authorization", "").removeprefix("Bearer ")
            if not secrets.compare_digest(given.encode(), token.encode()):
                return JSONResponse({"detail": "The token is missing or wrong"}, 401, {"WWW-Authenticate": "Bearer"})
        return await call_next(request)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    app.include_router(router)
    return app
