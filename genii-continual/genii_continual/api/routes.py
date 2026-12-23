"""Telemetry and control API (FastAPI). The Kotlin dashboard reads everything it shows from here.

Access control
  * ``GENII_CONTINUAL_TOKEN`` (name configurable as ``api.token_env``) – operator token: read and control.
  * ``GENII_CONTINUAL_VIEW_TOKEN`` – optional read-only token.
  * With no token configured the API serves reads to anyone who can reach it, and accepts control requests only
    from the local machine (loopback). Every control action is written to the audit log with the caller's role.
"""

from __future__ import annotations

import hmac
import json
import os
import threading
from datetime import UTC, datetime
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, PlainTextResponse
from sqlalchemy import func, select

from ..common.config import STAGE_ORDER
from ..infrastructure.database import (
    AuditEventRow,
    CycleRow,
    DatasetRow,
    DatasetVersionRow,
    HypothesisRow,
    KGNodeRow,
    MetricRow,
    ModelVersionRow,
    ReportRow,
    StageRunRow,
    SyntheticBatchRow,
    TaskRow,
    WorkUnitRow,
)
from ..reporting import dataset_analytics as da
from ..reporting import learning_history as lh
from .schemas import (
    ControlIn,
    CycleProgress,
    DecisionIn,
    Headline,
    SearchIn,
    StageRunOut,
    StatusOut,
)

VIEW_TOKEN_ENV = "GENII_CONTINUAL_VIEW_TOKEN"


# ------------------------------------------------------------------------------------------------- payload helpers

def latest_metrics(db: Any, names: list[str]) -> dict[str, float]:
    out: dict[str, float] = {}
    with db.session() as s:
        for name in names:
            row = s.execute(select(MetricRow.value).where(MetricRow.name == name).order_by(MetricRow.id.desc())
                            .limit(1)).first()
            if row is not None:
                out[name] = row[0]
    return out


def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return (dt if dt.tzinfo else dt.replace(tzinfo=UTC)).isoformat()


def cycle_progress(rt: Any) -> CycleProgress:
    status = rt.db.get_control("scheduler.status", {})
    control = rt.db.get_control("scheduler.control", {"paused": False})
    with rt.db.session() as s:
        cycle = None
        if status.get("cycle_id"):
            cycle = s.get(CycleRow, status["cycle_id"])
        if cycle is None:
            cycle = s.execute(select(CycleRow).order_by(CycleRow.number.desc())).scalars().first()
        if cycle is None:
            return CycleProgress(paused=bool(control.get("paused")))
        runs = list(s.execute(select(StageRunRow).where(StageRunRow.cycle_id == cycle.id)).scalars())
    order = {st: i for i, st in enumerate(STAGE_ORDER)}
    runs.sort(key=lambda r: order.get(r.stage, 99))
    def clock(r: Any, key: str) -> str | None:
        value = ((r.result_json or {}).get("_clock") or {}).get(key)
        return value if isinstance(value, str) else None

    timeline = [StageRunOut(stage=r.stage, status=r.status, planned_start=_iso(r.planned_start),
                            planned_end=_iso(r.planned_end), started_at=_iso(r.started_at), ended_at=_iso(r.ended_at),
                            cycle_time_start=clock(r, "start"), cycle_time_end=clock(r, "end"),
                            compute_seconds=r.compute_seconds or 0.0, work_done=r.work_done or 0,
                            work_total=r.work_total or 0,
                            error=(r.error or "").splitlines()[0] if r.error else None) for r in runs]
    heartbeat = status.get("heartbeat")
    age = None
    if heartbeat:
        age = (datetime.now(UTC) - datetime.fromisoformat(heartbeat)).total_seconds()
    fraction = None
    vnow = status.get("virtual_now")
    if vnow and status.get("cycle_id") == cycle.id and cycle.status in {"running", "paused"}:
        start = datetime.fromisoformat(_iso(cycle.planned_start))
        end = datetime.fromisoformat(_iso(cycle.planned_end))
        fraction = max(0.0, min(1.0, (datetime.fromisoformat(vnow) - start) / (end - start)))
    elif cycle.status == "completed":
        fraction = 1.0
    current = next((r.stage for r in runs if r.status in {"running", "paused"}), None)
    return CycleProgress(cycle_id=cycle.id, number=cycle.number, status=cycle.status, mode=status.get("mode", cycle.mode),
                         time_scale=status.get("time_scale"), current_stage=current,
                         stages_completed=sum(1 for r in runs if r.status in {"completed", "skipped"}),
                         stages_total=len(STAGE_ORDER), time_fraction=fraction, virtual_now=vnow, heartbeat=heartbeat,
                         heartbeat_age_seconds=age, paused=bool(control.get("paused")),
                         cycle_start=_iso(cycle.planned_start), cycle_end=_iso(cycle.planned_end), timeline=timeline)


def headline(rt: Any) -> Headline:
    totals = da.totals(rt.db)
    kg = rt.kg.stats()
    m = latest_metrics(rt.db, ["training.tokens", "training.seconds", "training.steps", "objective.I", "objective.G",
                               "objective.R", "objective.E", "objective.F", "objective.J"])
    with rt.db.session() as s:
        examples = int(s.execute(select(func.coalesce(func.sum(TaskRow.n_train), 0))).scalar() or 0)
        synthetic = int(s.execute(select(func.coalesce(func.sum(SyntheticBatchRow.n_approved), 0))).scalar() or 0)
        concepts = int(s.execute(select(func.count()).select_from(KGNodeRow)
                                 .where(KGNodeRow.concept.not_in(["dataset", "variable"]))).scalar() or 0)
    prod = rt.checkpoints.production()
    sample = rt.resources.sample()
    tokens, secs, steps = m.get("training.tokens"), m.get("training.seconds"), m.get("training.steps")
    return Headline(
        total_records_processed=totals["records_processed"], current_records=totals["records_current"],
        total_dataset_bytes=totals["dataset_bytes"], lossless_bytes=totals["lossless_bytes"],
        compressed_bytes=totals["selected_representation_bytes"], compression_ratio=totals["lossless_ratio"],
        representation_ratio=totals["representation_ratio"], unique_concepts=concepts, kg_nodes=kg["nodes"],
        kg_edges=kg["edges"], kg_claims=kg["claims"], kg_contested=kg["contested"], training_examples=examples,
        synthetic_examples_approved=synthetic, model_parameters=prod.n_parameters if prod else None,
        model_parameters_updated=prod.n_parameters_updated if prod else None,
        training_tokens_per_second=tokens / secs if tokens and secs else None,
        training_steps_per_second=steps / secs if steps and secs else None, gpu=sample.gpu,
        process_rss_bytes=sample.process_rss_bytes, system_memory_fraction=sample.memory_fraction,
        cpu_percent=sample.cpu_percent, knowledge_retention=m.get("objective.I"),
        validation_performance=m.get("objective.G"), retrieval_recall=m.get("objective.R"),
        benchmark_score=m.get("objective.E"), forgetting=m.get("objective.F"), objective_j=m.get("objective.J"))


def _model(row: ModelVersionRow | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {"id": row.id, "status": row.status, "parent": row.parent_id, "adapter": row.adapter,
            "objective": row.objective, "parameters": row.n_parameters, "parameters_updated": row.n_parameters_updated,
            "cycle_id": row.cycle_id, "created_at": _iso(row.created_at), "kind": row.provenance_json.get("kind"),
            "tasks": row.provenance_json.get("tasks", []), "decision": row.decision_json}


def status_payload(rt: Any) -> dict[str, Any]:
    with rt.db.session() as s:
        waiting = [_model(r) for r in s.execute(select(ModelVersionRow).where(
            ModelVersionRow.status == "awaiting_approval")).scalars()]
    out = StatusOut(engine=rt.describe(), cycle=cycle_progress(rt), headline=headline(rt),
                    production_model=_model(rt.checkpoints.production()), awaiting_approval=waiting)
    return json.loads(out.model_dump_json())


# ------------------------------------------------------------------------------------------------- app

def create_app(rt: Any, with_scheduler: bool = False) -> FastAPI:
    app = FastAPI(title="GENII-CONTINUAL", version="0.1.0",
                  description="Telemetry and control of the GENII continual learning engine")
    operator_token = os.environ.get(rt.settings.api.token_env) or None
    view_token = os.environ.get(VIEW_TOKEN_ENV) or None
    state: dict[str, Any] = {"scheduler": None, "thread": None}

    def role(request: Request) -> str:
        header = request.headers.get("authorization", "")
        token = header[7:] if header.lower().startswith("bearer ") else request.query_params.get("token", "")
        if operator_token and token and hmac.compare_digest(token, operator_token):
            return "operator"
        if view_token and token and hmac.compare_digest(token, view_token):
            return "viewer"
        if operator_token or view_token:
            raise HTTPException(401, "a valid bearer token is required")
        client = request.client.host if request.client else ""
        return "operator" if client in {"127.0.0.1", "::1", "localhost", "testclient"} else "viewer"

    def reader(request: Request) -> str:
        return role(request)

    def operator(request: Request) -> str:
        r = role(request)
        if r != "operator":
            raise HTTPException(403, "this action requires the operator role")
        return r

    def scheduler() -> Any:
        from ..core.cycle_scheduler import CycleScheduler

        return state["scheduler"] or CycleScheduler(rt)

    if with_scheduler:
        @app.on_event("startup")
        def _start() -> None:  # pragma: no cover - exercised by `serve --with-scheduler`
            from ..core.cycle_scheduler import CycleScheduler

            state["scheduler"] = CycleScheduler(rt)
            state["thread"] = threading.Thread(target=state["scheduler"].run, name="cycle-scheduler", daemon=True)
            state["thread"].start()

        @app.on_event("shutdown")
        def _stop() -> None:  # pragma: no cover
            if state["scheduler"]:
                state["scheduler"].request_stop()

    # ------------------------------------------------------------------------------------------- reads
    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {"ok": True, "scheduler_in_process": state["scheduler"] is not None}

    @app.get("/api/status")
    def status(_: str = Depends(reader)) -> dict[str, Any]:
        return status_payload(rt)

    @app.get("/api/cycles")
    def cycles(_: str = Depends(reader)) -> list[dict[str, Any]]:
        out = []
        for c in lh.cycles(rt.db):
            out.append({"id": c.id, "number": c.number, "mode": c.mode, "status": c.status,
                        "planned_start": _iso(c.planned_start), "planned_end": _iso(c.planned_end),
                        "ended_at": _iso(c.ended_at), "objective": c.objective_json.get("J") if c.objective_json else None,
                        "decision": (c.objective_json or {}).get("decision", {}).get("status")})
        return out

    @app.get("/api/cycles/{number}")
    def cycle(number: int, _: str = Depends(reader)) -> dict[str, Any]:
        with rt.db.session() as s:
            c = s.execute(select(CycleRow).where(CycleRow.number == number)).scalars().first()
            if c is None:
                raise HTTPException(404, "no such cycle")
            runs = {r.id: r.stage for r in s.execute(select(StageRunRow).where(StageRunRow.cycle_id == c.id)).scalars()}
            units = [{"stage": runs.get(u.stage_run_id), "key": u.key, "status": u.status, "seconds": u.seconds}
                     for u in s.execute(select(WorkUnitRow).where(WorkUnitRow.stage_run_id.in_(list(runs)))).scalars()]
        return {"id": c.id, "number": c.number, "status": c.status, "plan": c.plan_json, "objective": c.objective_json,
                "timeline": lh.stage_timeline(rt.db, c.id), "work_units": units,
                "metrics": lh.cycle_metrics(rt.db, c.id)}

    @app.get("/api/datasets")
    def datasets(_: str = Depends(reader)) -> dict[str, Any]:
        return {"datasets": da.inventory(rt.db), "totals": da.totals(rt.db)}

    @app.get("/api/datasets/{dataset_id}")
    def dataset(dataset_id: str, _: str = Depends(reader)) -> dict[str, Any]:
        with rt.db.session() as s:
            d = s.get(DatasetRow, dataset_id)
            if d is None:
                raise HTTPException(404, "no such dataset")
            versions = list(s.execute(select(DatasetVersionRow).where(DatasetVersionRow.dataset_id == dataset_id)
                                      .order_by(DatasetVersionRow.number)).scalars())
        return {"id": d.id, "name": d.name, "uri": d.uri, "domain": d.domain, "modality": d.modality,
                "versions": [{"id": v.id, "number": v.number, "records": v.n_records, "new": v.n_new_records,
                              "removed": v.n_removed_records, "bytes": v.size_bytes, "sha256": v.content_sha256,
                              "status": v.status, "schema": v.schema_json, "validation": v.validation_json,
                              "provenance": v.provenance_json, "created_at": _iso(v.created_at)} for v in versions]}

    @app.get("/api/compression")
    def compression(cycle_id: str | None = None, _: str = Depends(reader)) -> dict[str, Any]:
        return {"by_method": da.compression_by_method(rt.db, cycle_id), "totals": da.totals(rt.db)}

    @app.get("/api/knowledge")
    def knowledge(_: str = Depends(reader)) -> dict[str, Any]:
        with rt.db.session() as s:
            hyps = list(s.execute(select(HypothesisRow).order_by(HypothesisRow.created_at.desc()).limit(100)).scalars())
        return {"stats": rt.kg.stats(),
                "hypotheses": [{"id": h.id, "kind": h.kind, "statement": h.statement, "status": h.status,
                                "created_cycle": h.created_cycle_id, "resolved_cycle": h.resolved_cycle_id} for h in hyps]}

    @app.get("/api/knowledge/graph")
    def graph(limit: int = Query(300, le=5000), status: str | None = None, _: str = Depends(reader)) -> dict[str, Any]:
        statuses = status.split(",") if status else None
        g = rt.kg.to_networkx(statuses)
        degree = dict(g.degree())
        keep = set(sorted(degree, key=lambda n: -degree[n])[:limit])
        nodes = [{"id": n, "label": d.get("label"), "concept": d.get("concept"), "status": d.get("status"),
                  "degree": degree[n]} for n, d in g.nodes(data=True) if n in keep]
        edges = [{"src": u, "dst": v, "rel": d.get("rel"), "status": d.get("status"),
                  "confidence": d.get("confidence"), "strength": d.get("strength")}
                 for u, v, d in g.edges(data=True) if u in keep and v in keep]
        return {"nodes": nodes, "edges": edges, "total_nodes": g.number_of_nodes(), "total_edges": g.number_of_edges()}

    @app.get("/api/knowledge/node/{node_id}")
    def node(node_id: str, _: str = Depends(reader)) -> dict[str, Any]:
        detail = rt.kg.node(node_id)
        if detail is None:
            raise HTTPException(404, "no such node")
        return detail

    @app.get("/api/learning")
    def learning(_: str = Depends(reader)) -> dict[str, Any]:
        from ..core.learning_controller import LearningController

        controller = LearningController(rt)
        matrix, order = controller.accuracy_matrix()
        with rt.db.session() as s:
            tasks = [{"id": t.id, "domain": t.domain, "kind": t.kind, "n_train": t.n_train, "n_holdout": t.n_holdout,
                      "cycle": t.created_cycle_id} for t in s.execute(select(TaskRow)).scalars()]
        return {"tasks": tasks, "trained": controller.trained_tasks(),
                "matrix": {**matrix.to_dict(), "metrics": matrix.metrics(order), "order": order},
                "lineage": lh.model_lineage(rt.db), "strategies": list(rt.settings.learning.strategies),
                "promotion": rt.settings.learning.promotion.model_dump(),
                "learning_curve": lh.learning_curve(rt.db, rt.stats)}

    @app.get("/api/models")
    def models(_: str = Depends(reader)) -> list[dict[str, Any]]:
        return [_model(r) for r in rt.checkpoints.history(200)]

    @app.get("/api/models/{version_id}/history")
    def model_history(version_id: str, _: str = Depends(reader)) -> dict[str, Any]:
        return lh.reconstruct(rt.db, rt.store, version_id)

    @app.get("/api/synthetic")
    def synthetic(_: str = Depends(reader)) -> list[dict[str, Any]]:
        with rt.db.session() as s:
            rows = list(s.execute(select(SyntheticBatchRow).order_by(SyntheticBatchRow.created_at.desc()).limit(200)).scalars())
        return [{"id": b.id, "cycle_id": b.cycle_id, "generator": b.generator, "source_dataset_id": b.source_dataset_id,
                 "generated": b.n_generated, "approved": b.n_approved, "qc": b.qc_json,
                 "used_in_training": b.used_in_training, "created_at": _iso(b.created_at)} for b in rows]

    @app.get("/api/memory")
    def memory(_: str = Depends(reader)) -> dict[str, Any]:
        from ..memory.semantic_memory import memory_items

        return {"semantic": rt.semantic_memory.stats(), "procedural": rt.procedural.summary(),
                "tiers": {tier: len(memory_items(rt.db, tier, 100000)) for tier in
                          ("raw", "compressed", "semantic", "procedural", "neural")}}

    @app.post("/api/memory/search")
    def search(body: SearchIn, _: str = Depends(reader)) -> dict[str, Any]:
        return rt.semantic_memory.retrieve(body.query, k=body.k, entity=body.entity, source=body.source,
                                           subject=body.subject, kind=body.kind, date_from=body.date_from,
                                           date_to=body.date_to)

    @app.get("/api/memory/trace/{memory_id:path}")
    def trace(memory_id: str, _: str = Depends(reader)) -> dict[str, Any]:
        return rt.semantic_memory.trace(memory_id)

    @app.get("/api/metrics")
    def metrics(names: str = "", _: str = Depends(reader)) -> dict[str, Any]:
        return lh.metric_history(rt.db, [n for n in names.split(",") if n] or None)

    @app.get("/api/resources")
    def resources(_: str = Depends(reader)) -> dict[str, Any]:
        return rt.resources.summary()

    @app.get("/api/reports")
    def reports(_: str = Depends(reader)) -> list[dict[str, Any]]:
        numbers = {c.id: c.number for c in lh.cycles(rt.db)}
        with rt.db.session() as s:
            rows = list(s.execute(select(ReportRow).order_by(ReportRow.created_at.desc())).scalars())
        return [{"id": r.id, "cycle_id": r.cycle_id, "cycle": numbers.get(r.cycle_id), "summary": r.summary_json,
                 "created_at": _iso(r.created_at)} for r in rows]

    @app.get("/api/reports/{number}")
    def report(number: int, format: str = "json", _: str = Depends(reader)) -> Any:
        with rt.db.session() as s:
            c = s.execute(select(CycleRow).where(CycleRow.number == number)).scalars().first()
            r = s.execute(select(ReportRow).where(ReportRow.cycle_id == (c.id if c else ""))
                          .order_by(ReportRow.created_at.desc())).scalars().first()
        if r is None:
            raise HTTPException(404, "no report for that cycle")
        if format == "markdown":
            return PlainTextResponse(rt.store.get(r.markdown_key).decode("utf-8"))
        if format == "html":
            return HTMLResponse(rt.store.get(r.html_key).decode("utf-8"))
        return json.loads(rt.store.get(r.json_key))

    @app.get("/api/audit")
    def audit(limit: int = Query(100, le=2000), _: str = Depends(reader)) -> dict[str, Any]:
        ok, n = rt.db.verify_audit_chain()
        with rt.db.session() as s:
            rows = list(s.execute(select(AuditEventRow).order_by(AuditEventRow.id.desc()).limit(limit)).scalars())
        return {"chain_ok": ok, "events": n,
                "latest": [{"at": _iso(r.at), "actor": r.actor, "action": r.action, "target": r.target,
                            "details": r.details_json} for r in rows]}

    # ------------------------------------------------------------------------------------------- control
    @app.post("/api/control/pause")
    def pause(body: ControlIn, who: str = Depends(operator)) -> dict[str, Any]:
        scheduler().pause(f"api:{who}", body.reason)
        return {"paused": True}

    @app.post("/api/control/resume")
    def resume(who: str = Depends(operator)) -> dict[str, Any]:
        scheduler().resume(f"api:{who}")
        return {"paused": False}

    @app.post("/api/models/{version_id}/approve")
    def approve(version_id: str, who: str = Depends(operator)) -> dict[str, Any]:
        from ..core.learning_controller import LearningController

        try:
            LearningController(rt).approve(version_id, f"api:{who}")
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        return {"approved": version_id}

    @app.post("/api/models/{version_id}/reject")
    def reject(version_id: str, body: DecisionIn, who: str = Depends(operator)) -> dict[str, Any]:
        from ..core.learning_controller import LearningController

        try:
            LearningController(rt).reject(version_id, f"api:{who}", body.reason)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        return {"rejected": version_id}

    @app.post("/api/models/{version_id}/rollback")
    def rollback(version_id: str, who: str = Depends(operator)) -> dict[str, Any]:
        try:
            rt.checkpoints.rollback(version_id, f"api:{who}")
        except (KeyError, ValueError) as exc:
            raise HTTPException(409, str(exc)) from exc
        return {"production": version_id}

    return app
