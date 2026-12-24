"""Synthetic expansion stage: generate, validate, store and release synthetic data.

For every dataset version of the cycle with enough numeric training rows, each configured tabular generator
produces a batch; the knowledge graph's established facts feed the programmatic generator; the model can sample
text continuations. Every batch is checked by ``QualityControl`` against the dataset's *training* rows (for
copying) and its *held-out* rows (for drift, coverage and utility), then stored under ``synthetic/<batch>.json``
with its verdicts and recorded in ``synthetic_batches``.

Approved rows become training examples labelled ``synthetic``; the trainer caps them at
``synthetic.max_training_fraction`` of each task. Hypotheses are never turned into training data unless
``synthetic.use_hypotheses_in_training`` is set, and synthetic content is never written to the knowledge graph as
fact.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select

from ..common.logging import get_logger
from ..infrastructure.database import Database, SyntheticBatchRow
from ..infrastructure.object_store import ObjectStore
from ..learning.tasks import Example, synthetic_examples
from ..memory.knowledge_graph import Status
from .data_generator import SyntheticBatch, SyntheticGenerator
from .distribution_monitor import DistributionMonitor
from .quality_control import QualityControl

log = get_logger("synthetic.validator")


@dataclass
class ExpansionSummary:
    batches: list[dict[str, Any]] = field(default_factory=list)
    generated: int = 0
    approved: int = 0
    rejected_batches: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {"batches": self.batches, "generated": self.generated, "approved": self.approved,
                "rejected_batches": self.rejected_batches,
                "approval_rate": self.approved / self.generated if self.generated else None}


class SyntheticValidator:
    def __init__(self, settings: Any, db: Database, store: ObjectStore, kg: Any, extractor: Any, stats: Any) -> None:
        cfg = settings.synthetic
        self.cfg = cfg
        self.db = db
        self.store = store
        self.kg = kg
        self.generator = SyntheticGenerator(cfg.generators, cfg.per_dataset, settings.seed)
        self.monitor = DistributionMonitor(stats, cfg.drift_alpha)
        self.qc = QualityControl(kg, extractor, self.monitor, cfg.min_distance_to_record, cfg.min_coverage,
                                 settings.synthesis.numeric_tolerance)

    def _store(self, batch: SyntheticBatch, approved: list[bool], qc: dict[str, Any], cycle_id: str | None) -> str:
        payload = batch.to_dict()
        payload["approved"] = approved
        payload["qc"] = qc
        key = self.store.put(f"synthetic/{batch.id}.json", json.dumps(payload, default=str).encode("utf-8"))
        with self.db.session() as s:
            s.add(SyntheticBatchRow(id=batch.id, cycle_id=cycle_id, generator=batch.generator,
                                    source_dataset_id=batch.source_dataset_id, n_generated=len(batch.rows),
                                    n_approved=0 if qc.get("batch_rejected") else sum(approved), qc_json=qc,
                                    artifact_key=key))
        return key

    def _influences(self, version: Any) -> dict[str, list[str]]:
        """Causal / Granger edges among the dataset's variables, as agent influences."""
        out: dict[str, list[str]] = {}
        graph = self.kg.to_networkx({Status.HYPOTHESIS, Status.VERIFIED})
        for src, dst, data in graph.edges(data=True):
            if data.get("rel") not in {"may_cause", "causes"}:
                continue
            a, b = graph.nodes[src].get("attributes", {}), graph.nodes[dst].get("attributes", {})
            if a.get("dataset") == version.name and b.get("dataset") == version.name and a.get("column") and b.get("column"):
                out.setdefault(b["column"], []).append(a["column"])
        return out

    def expand(self, versions: list[Any], cycle_id: str | None, adapter: Any = None,
               done: set[str] | None = None, on_unit: Any = None) -> ExpansionSummary:
        summary = ExpansionSummary()
        done = done or set()
        for version in versions:
            unit = f"tabular:{version.version_id}"
            if unit in done:
                continue
            try:
                influences = self._influences(version) if version.schema.timestamp_column else None
                batches = self.generator.tabular(version, influences)
            except Exception as exc:  # noqa: BLE001
                log.warning("synthetic generation failed for %s: %s", version.name, exc)
                batches = []
            if batches:
                train = version.split("train").to_pylist()
                hold = version.split("holdout").to_pylist()
                for batch in batches:
                    numeric = [c for c in batch.columns if any(isinstance(r.get(c), (int, float)) for r in batch.rows[:5])]
                    units_of = {f.name: f.unit for f in version.schema.fields}
                    qc = self.qc.check_table(batch.rows, batch.columns, numeric, train, hold, units_of,
                                             batch.params.get("anonymised_columns"), version.schema)
                    self._record(summary, batch, qc, cycle_id, version.name)
            if on_unit:
                on_unit(unit, {"batches": len(batches)})
        if "knowledge" not in done:
            facts = self.kg.facts(statuses=Status.TRAINABLE)
            batch = self.generator.knowledge(facts, cycle_id)
            if batch is not None:
                qc = self.qc.check_examples(batch.rows)
                self._record(summary, batch, qc, cycle_id, "knowledge")
            if on_unit:
                on_unit("knowledge", {})
        if adapter is not None and "model" not in done:
            prefixes = [e["completion"] for e in self._recent_record_texts(versions)]
            batch = self.generator.model_samples(adapter, prefixes, cycle_id)
            if batch is not None:
                qc = self.qc.check_examples(batch.rows, allow_derived=False)
                self._record(summary, batch, qc, cycle_id, "model")
            if on_unit:
                on_unit("model", {})
        return summary

    def _recent_record_texts(self, versions: list[Any], limit: int = 200) -> list[dict[str, Any]]:
        from ..ingestion.pipeline import record_texts

        out = []
        for v in versions:
            if v.schema.text_column:
                out += [{"completion": t} for _, split, t in record_texts(v, v.split("train")) if t][:limit]
        return out[:limit]

    def _record(self, summary: ExpansionSummary, batch: SyntheticBatch, qc: Any, cycle_id: str | None,
                source: str) -> None:
        info = qc.to_dict()
        self._store(batch, qc.approved, info, cycle_id)
        summary.generated += qc.n
        summary.approved += qc.n_approved
        summary.rejected_batches += int(bool(qc.batch_rejected))
        summary.batches.append({"id": batch.id, "generator": batch.generator, "source": source, "n": qc.n,
                                "approved": qc.n_approved, "rejected": qc.batch_rejected, "reasons": qc.reasons,
                                "metrics": {k: v for k, v in qc.metrics.items() if k != "drift"},
                                "drift": qc.metrics.get("drift"), "seconds": round(batch.seconds, 3)})

    # ------------------------------------------------------------------------------------------- release
    def approved_examples(self, cycle_id: str | None, task_id: str, schema_by_dataset: dict[str, Any] | None = None,
                          limit: int = 2000) -> list[Example]:
        """Training examples from approved synthetic rows of a cycle. Table rows are rendered as record text in
        the same form as real records."""
        from ..ingestion.pipeline import record_text

        with self.db.session() as s:
            batches = list(s.execute(select(SyntheticBatchRow).where(SyntheticBatchRow.cycle_id == cycle_id,
                                                                     SyntheticBatchRow.n_approved > 0)).scalars())
        rows: list[dict[str, Any]] = []
        for b in batches:
            payload = json.loads(self.store.get(b.artifact_key))
            for row, ok in zip(payload["rows"], payload["approved"]):
                if not ok:
                    continue
                if payload["kind"] == "table":
                    schema = (schema_by_dataset or {}).get(b.source_dataset_id)
                    if schema is None:
                        continue
                    rows.append({"prompt": "", "completion": record_text(row, schema), "generator": b.generator,
                                 "batch_id": b.id, "weight": 0.5, "source_dataset_id": b.source_dataset_id})
                else:
                    rows.append({**row, "generator": b.generator, "batch_id": b.id, "weight": 0.5,
                                 "source_dataset_id": None})
        rows = rows[:limit]
        with self.db.session() as s:
            for b in batches:
                row = s.get(SyntheticBatchRow, b.id)
                row.used_in_training = sum(1 for r in rows if r["batch_id"] == b.id)
        return synthetic_examples(rows, task_id)
