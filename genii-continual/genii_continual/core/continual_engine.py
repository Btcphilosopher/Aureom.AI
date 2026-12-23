"""The continual engine: what each stage of the cycle does.

    M(t+1) = R(M(t), C(D), K(D), S(D))

R (relearning/training) updates the model from the compressed data C(D), the synthesised knowledge K(D) and
validated synthetic data S(D). Each stage below is one of those operators; stages communicate only through the
database and object store, so any stage can be interrupted, resumed or re-run.

==================  ===================================================================================
ingestion            discover and version new data; archive raw bytes; validate; index records
compression          lossless + semantic + statistical + neural + knowledge compression; select a
                     representation per version; embed records and concepts into semantic memory
synthesis            knowledge graph update, entity resolution, statistical relationships, hypotheses
training             candidate model learns the cycle's tasks (strategies from ``learning.strategies``)
relearning           measure forgetting, rehearse regressed and weak tasks
synthetic_expansion  generate synthetic data, quality-control it, release approved rows for the next cycle
evaluation           evaluate candidate vs production, objective J, independent validation, promotion
consolidation        memory tiers, importance, pruning, fact re-indexing, daily report
==================  ===================================================================================
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from sqlalchemy import select

from ..common.logging import get_logger
from ..infrastructure.database import CycleRow, StageRunRow
from ..ingestion.pipeline import IngestionEngine, versions_for_cycle
from .learning_controller import LearningController

log = get_logger("engine")

UnitCallback = Callable[[str, dict[str, Any]], None]


class StageContext:
    def __init__(self, cycle_id: str, cycle_number: int, deadline: float | None, should_stop: Callable[[], bool],
                 done: set[str], on_unit: UnitCallback) -> None:
        self.cycle_id = cycle_id
        self.cycle_number = cycle_number
        self.deadline = deadline
        self.should_stop = should_stop
        self.done = done
        self.on_unit = on_unit


class ContinualEngine:
    def __init__(self, rt: Any) -> None:
        self.rt = rt
        self.settings = rt.settings
        self.controller = LearningController(rt)

    # ------------------------------------------------------------------------------------------- work estimates
    def estimate_work(self) -> dict[str, float]:
        """Work waiting for each stage, in the units its throughput is measured in (used to plan the cycle)."""
        ingest = IngestionEngine(self.settings, self.rt.db, self.rt.store, self.rt.stats)
        try:
            pending = ingest.pending_files()
        except Exception:  # noqa: BLE001 - estimates are advisory
            pending = 0
        tasks_waiting = len([r for r in self.controller.builder.tasks()
                             if r.id not in set(self.controller.trained_tasks())])
        return {"ingestion": float(pending), "compression": float(pending), "synthesis": float(pending),
                "training": float(max(tasks_waiting, pending)), "relearning": 1.0,
                "synthetic_expansion": float(pending), "evaluation": 1.0, "consolidation": 1.0}

    # ------------------------------------------------------------------------------------------- stages
    def run_stage(self, stage: str, ctx: StageContext) -> dict[str, Any]:
        handler = getattr(self, f"stage_{stage}")
        self.rt.resources.require()
        return handler(ctx)

    def stage_ingestion(self, ctx: StageContext) -> dict[str, Any]:
        summary = IngestionEngine(self.settings, self.rt.db, self.rt.store, self.rt.stats).run(ctx.cycle_id)
        ctx.on_unit("ingest", {"versions": len(summary.versions)})
        self.rt.db.record_metrics({"ingestion.records_new": summary.records_new,
                                   "ingestion.records_total": summary.records_total,
                                   "ingestion.versions": len(summary.versions),
                                   "ingestion.bytes": summary.bytes_ingested,
                                   "ingestion.duplicates_removed": summary.duplicates_removed,
                                   "ingestion.errors": len(summary.errors)}, ctx.cycle_id, "ingestion")
        return summary.to_dict()

    def stage_compression(self, ctx: StageContext) -> dict[str, Any]:
        from ..compression.engine import CompressionEngine

        versions = versions_for_cycle(self.rt.db, self.rt.store, ctx.cycle_id)
        engine = CompressionEngine(self.settings, self.rt.db, self.rt.store, self.rt.embedder, self.rt.extractor,
                                   self.rt.procedural)
        summary = engine.run(versions, ctx.cycle_id, ctx.done, ctx.on_unit)
        indexed = 0
        for v in versions:
            unit = f"index:{v.version_id}"
            if unit in ctx.done:
                continue
            indexed += self.rt.semantic_memory.index_version(v)
            ctx.on_unit(unit, {})
        if "index:concepts" not in ctx.done:
            indexed += self.rt.semantic_memory.index_concepts(summary.concepts)
            ctx.on_unit("index:concepts", {})
        self.rt.semantic_memory.save()
        out = summary.to_dict()
        out["memory_indexed"] = indexed
        self.rt.db.record_metrics({"compression.ratio_lossless": summary.ratio,
                                   "compression.original_bytes": summary.original_bytes,
                                   "compression.concepts": len(summary.concepts),
                                   "memory.indexed": indexed}, ctx.cycle_id, "compression")
        return out

    def stage_synthesis(self, ctx: StageContext) -> dict[str, Any]:
        from ..compression.engine import load_concepts
        from ..synthesis.entity_resolution import EntityResolver
        from ..synthesis.knowledge_synthesiser import KnowledgeSynthesiser

        cfg = self.settings.synthesis
        versions = versions_for_cycle(self.rt.db, self.rt.store, ctx.cycle_id)
        synthesiser = KnowledgeSynthesiser(self.rt.kg, self.rt.extractor,
                                           EntityResolver(cfg.entity_resolution_threshold, self.rt.embedder),
                                           self.rt.hypotheses, alpha=cfg.significance_alpha,
                                           granger_max_lag=cfg.granger_max_lag)
        result = synthesiser.run(versions, load_concepts(self.rt.store, versions), ctx.cycle_id)
        ctx.on_unit("synthesis", {"claims": result.claims})
        facts = self.rt.semantic_memory.index_facts()
        self.rt.semantic_memory.save()
        stats = self.rt.kg.stats()
        self.rt.db.record_metrics({"kg.nodes": stats["nodes"], "kg.edges": stats["edges"], "kg.claims": stats["claims"],
                                   "kg.contested": stats["contested"], "synthesis.claims": result.claims,
                                   "synthesis.hypotheses_created": len(result.hypotheses_created),
                                   "synthesis.hypotheses_resolved": len(result.hypotheses_resolved),
                                   "memory.facts_indexed": facts}, ctx.cycle_id, "synthesis")
        out = result.to_dict()
        out["kg"] = stats
        return out

    def stage_training(self, ctx: StageContext) -> dict[str, Any]:
        return self.controller.train(ctx.cycle_id, ctx.deadline, ctx.should_stop, ctx.done, ctx.on_unit)

    def stage_relearning(self, ctx: StageContext) -> dict[str, Any]:
        return self.controller.relearn(ctx.cycle_id, ctx.deadline, ctx.should_stop, ctx.done, ctx.on_unit)

    def stage_synthetic_expansion(self, ctx: StageContext) -> dict[str, Any]:
        from ..synthetic.synthetic_validator import SyntheticValidator

        versions = versions_for_cycle(self.rt.db, self.rt.store, ctx.cycle_id)
        validator = SyntheticValidator(self.settings, self.rt.db, self.rt.store, self.rt.kg, self.rt.extractor,
                                       self.rt.stats)
        adapter = None
        if "transformer" in self.settings.synthetic.generators:
            state = self.controller.state
            version = state.candidate_id(ctx.cycle_id) or state.production_id()
            adapter = state.load(version) if version else None
        summary = validator.expand(versions, ctx.cycle_id, adapter, ctx.done, ctx.on_unit)
        self.rt.db.record_metrics({"synthetic.generated": summary.generated, "synthetic.approved": summary.approved,
                                   "synthetic.rejected_batches": summary.rejected_batches}, ctx.cycle_id,
                                  "synthetic_expansion")
        return summary.to_dict()

    def _compute_seconds(self, cycle_id: str, stages: tuple[str, ...] = ("training", "relearning")) -> float:
        with self.rt.db.session() as s:
            rows = s.execute(select(StageRunRow).where(StageRunRow.cycle_id == cycle_id,
                                                       StageRunRow.stage.in_(stages))).scalars()
            return float(sum(r.compute_seconds for r in rows))

    def stage_evaluation(self, ctx: StageContext) -> dict[str, Any]:
        from ..evaluation.compression_benchmarks import cycle_summary

        result = self.controller.evaluate(ctx.cycle_id, self._compute_seconds(ctx.cycle_id))
        result["compression"] = cycle_summary(self.rt.db, ctx.cycle_id)
        ctx.on_unit("evaluation", {"decision": result.get("decision", {}).get("status")})
        return result

    def stage_consolidation(self, ctx: StageContext) -> dict[str, Any]:
        from ..memory.memory_consolidation import MemoryConsolidator
        from ..memory.raw_memory import RawArchive
        from ..reporting.daily_report import DailyReport

        with self.rt.db.session() as s:
            numbers = {c.id: c.number for c in s.execute(select(CycleRow)).scalars()}
        consolidator = MemoryConsolidator(self.rt.db, self.rt.store, self.rt.semantic_memory, self.rt.kg,
                                          RawArchive(self.rt.store))
        result = consolidator.consolidate(ctx.cycle_id, self.controller.state.production_id(), ctx.cycle_number,
                                          numbers)
        self.rt.save_embedder()
        ctx.on_unit("consolidation", {})
        out = result.to_dict()
        report = DailyReport(self.rt).build(ctx.cycle_id, out)
        out["report"] = report.get("keys")
        return out
