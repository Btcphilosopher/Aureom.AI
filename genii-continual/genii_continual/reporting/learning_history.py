"""Learning history: metrics across cycles, model lineage and reconstruction of how any model version was made.

``reconstruct(version)`` walks from a model version back to the initial baseline and returns, for every step,
what was learned (tasks and their example manifests), from which dataset versions and synthetic batches, with
which configuration and seed, why it was accepted or rejected, and whether each artifact still verifies against
its recorded hash. Together with the immutable raw archive this is enough to re-run the learning history.
"""

from __future__ import annotations

import json
import math
from typing import Any

from sqlalchemy import select

from ..common.hashing import sha256_bytes
from ..infrastructure.database import (
    CycleRow,
    Database,
    DatasetVersionRow,
    MetricRow,
    ModelVersionRow,
    StageRunRow,
    SyntheticBatchRow,
)


def _finite(v: Any) -> bool:
    return isinstance(v, (int, float)) and not (isinstance(v, float) and (math.isnan(v) or math.isinf(v)))


def cycles(db: Database) -> list[CycleRow]:
    with db.session() as s:
        return list(s.execute(select(CycleRow).order_by(CycleRow.number)).scalars())


def cycle_metrics(db: Database, cycle_id: str) -> dict[str, float]:
    """The last recorded value of every metric in a cycle."""
    out: dict[str, float] = {}
    with db.session() as s:
        for name, value in s.execute(select(MetricRow.name, MetricRow.value).where(MetricRow.cycle_id == cycle_id)
                                     .order_by(MetricRow.id)):
            out[name] = value
    return out


def metric_history(db: Database, names: list[str] | None = None) -> dict[str, list[dict[str, Any]]]:
    """{metric: [{cycle, number, value}]} – one point per cycle (the cycle's last value)."""
    numbers = {c.id: c.number for c in cycles(db)}
    out: dict[str, dict[str, Any]] = {}
    with db.session() as s:
        q = select(MetricRow.cycle_id, MetricRow.name, MetricRow.value).where(MetricRow.cycle_id.is_not(None))
        if names:
            q = q.where(MetricRow.name.in_(names))
        for cycle_id, name, value in s.execute(q.order_by(MetricRow.id)):
            if cycle_id in numbers:
                out.setdefault(name, {})[cycle_id] = value
    return {name: sorted(({"cycle": c, "number": numbers[c], "value": v} for c, v in per.items()),
                         key=lambda p: p["number"]) for name, per in out.items()}


def compare_to_history(db: Database, cycle_id: str, names: list[str]) -> dict[str, dict[str, Any]]:
    """Each metric in this cycle vs the previous cycle and the mean/best of all earlier cycles."""
    hist = metric_history(db, names)
    numbers = {c.id: c.number for c in cycles(db)}
    current_number = numbers.get(cycle_id)
    out = {}
    for name in names:
        points = hist.get(name, [])
        current = next((p["value"] for p in points if p["cycle"] == cycle_id), None)
        earlier = [p["value"] for p in points if current_number is not None and p["number"] < current_number
                   and _finite(p["value"])]
        entry: dict[str, Any] = {"current": current, "previous": earlier[-1] if earlier else None,
                                 "mean_earlier": sum(earlier) / len(earlier) if earlier else None,
                                 "best_earlier": max(earlier) if earlier else None, "cycles_compared": len(earlier)}
        if _finite(current) and earlier:
            entry["change_vs_previous"] = current - earlier[-1]
        out[name] = entry
    return out


def model_lineage(db: Database) -> list[dict[str, Any]]:
    with db.session() as s:
        rows = list(s.execute(select(ModelVersionRow).order_by(ModelVersionRow.created_at)).scalars())
    return [{"id": r.id, "parent": r.parent_id, "status": r.status, "cycle_id": r.cycle_id,
             "kind": r.provenance_json.get("kind"), "objective": r.objective, "created_at": r.created_at.isoformat(),
             "tasks": r.provenance_json.get("tasks", []), "steps": r.provenance_json.get("steps"),
             "parameters_updated": r.n_parameters_updated, "decision": r.decision_json.get("status"),
             "gates": r.decision_json.get("gates")} for r in rows]


def reconstruct(db: Database, store: Any, version_id: str) -> dict[str, Any]:
    """The chain of model versions that produced ``version_id`` (oldest first), with full training provenance.

    Candidates superseded within a cycle (training → relearning) are followed through ``provenance.parent``, so
    the chain contains every learning step that touched the weights, not only accepted versions."""
    chain = []
    seen = set()
    current: str | None = version_id
    with db.session() as s:
        while current and current not in seen:
            seen.add(current)
            row = s.get(ModelVersionRow, current)
            if row is None:
                chain.append({"id": current, "missing": True})
                break
            prov = dict(row.provenance_json)
            step: dict[str, Any] = {"id": row.id, "status": row.status, "kind": prov.get("kind"),
                                    "cycle_id": row.cycle_id, "created_at": row.created_at.isoformat(),
                                    "config_hash": prov.get("config_hash"), "seed": prov.get("seed"),
                                    "strategies": prov.get("strategies"), "steps": prov.get("steps"),
                                    "decision": row.decision_json, "objective": row.objective}
            # checkpoint integrity
            if row.checkpoint_key and store.exists(row.checkpoint_key):
                step["checkpoint_verified"] = sha256_bytes(store.get(row.checkpoint_key)) == prov.get("checkpoint_sha256")
            else:
                step["checkpoint_verified"] = False
            # what was learned
            manifests = []
            for key in prov.get("task_manifests", []):
                if store.exists(key):
                    task = json.loads(store.get(key))
                    manifests.append({"task": task.get("id"), "kind": task.get("kind"), "key": key,
                                      "dataset_id": task.get("dataset_id"), "n_train": len(task.get("train", [])),
                                      "sha256": sha256_bytes(store.get(key))})
                else:
                    manifests.append({"key": key, "missing": True})
            step["learned"] = manifests
            if prov.get("targets"):
                step["relearned"] = prov["targets"]
            versions = []
            for m in manifests:
                if m.get("dataset_id"):
                    v = s.execute(select(DatasetVersionRow).where(DatasetVersionRow.dataset_id == m["dataset_id"],
                                                                  DatasetVersionRow.cycle_id == row.cycle_id)).scalars().first()
                    if v is not None:
                        versions.append({"version_id": v.id, "dataset_id": v.dataset_id, "sha256": v.content_sha256,
                                         "archive_manifest": v.archive_manifest_key})
            step["dataset_versions"] = versions
            batches = []
            for bid in prov.get("synthetic_batches", []):
                b = s.get(SyntheticBatchRow, bid)
                if b is not None:
                    batches.append({"id": b.id, "generator": b.generator, "approved": b.n_approved,
                                    "artifact": b.artifact_key, "label": "synthetic"})
            step["synthetic_batches"] = batches
            step["synthetic_examples"] = prov.get("synthetic_examples", 0)
            chain.append(step)
            current = prov.get("parent") or row.parent_id
    chain.reverse()
    return {"version": version_id, "steps": chain, "length": len(chain),
            "all_checkpoints_verified": all(st.get("checkpoint_verified", False) for st in chain
                                            if not st.get("missing"))}


def stage_timeline(db: Database, cycle_id: str) -> list[dict[str, Any]]:
    with db.session() as s:
        rows = list(s.execute(select(StageRunRow).where(StageRunRow.cycle_id == cycle_id)).scalars())
    order = {st: i for i, st in enumerate(["ingestion", "compression", "synthesis", "training", "relearning",
                                           "synthetic_expansion", "evaluation", "consolidation"])}
    rows.sort(key=lambda r: order.get(r.stage, 99))
    return [{"stage": r.stage, "status": r.status, "planned_start": r.planned_start.isoformat(),
             "planned_end": r.planned_end.isoformat(),
             "started_at": r.started_at.isoformat() if r.started_at else None,
             "ended_at": r.ended_at.isoformat() if r.ended_at else None, "compute_seconds": r.compute_seconds,
             "work_done": r.work_done, "error": (r.error or "").splitlines()[0] if r.error else None} for r in rows]


def learning_curve(db: Database, stats: Any, metric: str = "objective.G") -> dict[str, Any]:
    """Fit power-law and exponential learning curves to a metric across cycles (stats engine, R when available)."""
    points = [p for p in metric_history(db, [metric]).get(metric, []) if _finite(p["value"])]
    if len(points) < 4:
        return {"metric": metric, "n": len(points), "note": "at least 4 cycles are needed to fit a learning curve"}
    fit = stats.run("learning_curve", {"x": [p["number"] for p in points], "y": [p["value"] for p in points]})
    return {"metric": metric, **fit}
