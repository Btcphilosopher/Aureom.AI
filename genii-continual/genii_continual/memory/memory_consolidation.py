"""Memory tiers and their consolidation.

The engine keeps five tiers:

=============  ================================================================  =================================
tier           holds                                                             storage
=============  ================================================================  =================================
raw            every source file, byte for byte (content-defined chunks)        immutable ``archive/`` objects
compressed     the selected representation of each dataset version               Parquet / GCC / JSON artifacts
semantic       facts, concepts, relationships, embedded records                 SQL knowledge graph + vector memory
procedural     methods that worked: codecs, strategies, extraction patterns     ``procedures`` table
neural         model checkpoints (production, candidates, archived)             checkpoint objects
=============  ================================================================  =================================

Consolidation runs at the end of each cycle. It never deletes raw data. It re-embeds facts whose status changed,
drops vectors of records removed from their dataset, recomputes importance (access frequency with exponential
recency decay plus graph centrality), registers the selected representation of every version and the production
checkpoint, and prunes lossy artifacts that were neither selected nor needed for reconstruction once they are
older than ``prune_after_cycles``.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Any

from sqlalchemy import func, select

from ..common.hashing import sha256_json
from ..common.ids import utcnow
from ..common.logging import get_logger
from ..infrastructure.database import (
    CompressionResultRow,
    Database,
    DatasetVersionRow,
    KGNodeRow,
    MemoryItemRow,
    ModelVersionRow,
    ProcedureRow,
    RecordRow,
)
from ..infrastructure.object_store import ObjectStore

log = get_logger("memory.consolidation")

TIERS = ("raw", "compressed", "semantic", "procedural", "neural")


class ProceduralMemory:
    """Remembers which method worked in which context and how well, so later cycles start from what worked.

    ``record(kind, context, params, gain)`` accumulates the observed gain of a method; ``best`` returns the
    parameters with the highest mean gain (an upper-confidence bonus favours methods tried only a few times, so a
    lucky single result does not lock in a method forever and untried alternatives still get explored)."""

    def __init__(self, db: Database) -> None:
        self.db = db

    @staticmethod
    def _id(kind: str, context_key: str, params: dict[str, Any]) -> str:
        return "p_" + sha256_json([kind, context_key, params])[:24]

    def record(self, kind: str, context_key: str, params: dict[str, Any], gain: float) -> None:
        if gain is None or (isinstance(gain, float) and math.isnan(gain)):
            return
        pid = self._id(kind, context_key, params)
        with self.db.session() as s:
            row = s.get(ProcedureRow, pid)
            if row is None:
                row = ProcedureRow(id=pid, kind=kind, context_key=context_key[:200], params_json=params, uses=0,
                                   total_gain=0.0)
                s.add(row)
            row.uses += 1
            row.total_gain += float(gain)
            row.last_gain = float(gain)
            row.updated_at = utcnow()

    def candidates(self, kind: str, context_key: str | None = None) -> list[dict[str, Any]]:
        with self.db.session() as s:
            q = select(ProcedureRow).where(ProcedureRow.kind == kind)
            if context_key is not None:
                q = q.where(ProcedureRow.context_key == context_key)
            return [{"params": r.params_json, "uses": r.uses, "mean_gain": r.total_gain / max(1, r.uses),
                     "last_gain": r.last_gain, "context": r.context_key} for r in s.execute(q).scalars()]

    def best(self, kind: str, context_key: str, default: dict[str, Any] | None = None,
             exploration: float = 0.1) -> dict[str, Any] | None:
        rows = self.candidates(kind, context_key)
        if not rows:
            rows = self.candidates(kind)  # fall back to the method's record in any context
            if not rows:
                return default
        total = sum(r["uses"] for r in rows)
        scored = [(r["mean_gain"] + exploration * math.sqrt(math.log(total + 1) / r["uses"]), r) for r in rows]
        return max(scored, key=lambda x: x[0])[1]["params"]

    def summary(self) -> list[dict[str, Any]]:
        with self.db.session() as s:
            rows = s.execute(select(ProcedureRow).order_by(ProcedureRow.kind, ProcedureRow.total_gain.desc())).scalars()
            return [{"kind": r.kind, "context": r.context_key, "params": r.params_json, "uses": r.uses,
                     "mean_gain": round(r.total_gain / max(1, r.uses), 6)} for r in rows]


@dataclass
class ConsolidationResult:
    tiers: dict[str, dict[str, Any]] = field(default_factory=dict)
    facts_indexed: int = 0
    vectors_removed: int = 0
    representations_registered: int = 0
    artifacts_pruned: int = 0
    bytes_pruned: int = 0
    importance_updated: int = 0
    lora_merged: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class MemoryConsolidator:
    def __init__(self, db: Database, store: ObjectStore, semantic: Any, kg: Any, archive: Any | None = None,
                 decay: float = 0.85, prune_after_cycles: int = 3) -> None:
        self.db = db
        self.store = store
        self.semantic = semantic
        self.kg = kg
        self.archive = archive
        self.decay = decay
        self.prune_after_cycles = prune_after_cycles

    # ------------------------------------------------------------------------------------------- tiers
    def inventory(self) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        if self.archive is not None:
            out["raw"] = self.archive.stats()
        with self.db.session() as s:
            selected = s.execute(select(func.count(), func.coalesce(func.sum(CompressionResultRow.compressed_bytes), 0))
                                 .where(CompressionResultRow.details_json["selected"].as_boolean())).one()
            out["compressed"] = {"artifacts": int(s.execute(select(func.count(CompressionResultRow.id))).scalar() or 0),
                                 "selected": int(selected[0]), "selected_bytes": int(selected[1])}
            out["procedural"] = {"procedures": int(s.execute(select(func.count(ProcedureRow.id))).scalar() or 0)}
            models = dict(s.execute(select(ModelVersionRow.status, func.count()).group_by(ModelVersionRow.status)).all())
            out["neural"] = {"model_versions": {k: int(v) for k, v in models.items()}}
        out["semantic"] = {**self.kg.stats(), "vectors": self.semantic.stats() if self.semantic else {}}
        return out

    def register_representations(self) -> int:
        """Record the selected representation of each version in the compressed tier."""
        count = 0
        with self.db.session() as s:
            for v in s.execute(select(DatasetVersionRow)).scalars():
                rep = (v.metadata_json or {}).get("representation") or {}
                chosen = rep.get("chosen")
                if not chosen:
                    continue
                result = s.execute(select(CompressionResultRow).where(CompressionResultRow.version_id == v.id,
                                                                      CompressionResultRow.method == chosen)).scalars().first()
                if result is not None and not (result.details_json or {}).get("selected"):
                    result.details_json = {**(result.details_json or {}), "selected": True}
                item_id = "mem_r_" + v.id
                row = s.get(MemoryItemRow, item_id)
                if row is None:
                    s.add(MemoryItemRow(id=item_id, tier="compressed", kind="representation",
                                        ref_key=(result.artifact_key if result is not None and result.artifact_key
                                                 else v.table_key or ""),
                                        subject=chosen[:200], dataset_id=v.dataset_id,
                                        source_refs_json=[{"version_id": v.id,
                                                           "archive_manifest_key": v.archive_manifest_key}],
                                        item_date=v.created_at, details_json=rep))
                    count += 1
        return count

    def register_checkpoint(self, model_version_id: str | None) -> None:
        if not model_version_id:
            return
        with self.db.session() as s:
            mv = s.get(ModelVersionRow, model_version_id)
            if mv is None:
                return
            for row in s.execute(select(MemoryItemRow).where(MemoryItemRow.tier == "neural",
                                                             MemoryItemRow.kind == "production_model")).scalars():
                row.kind = "previous_model"
            item_id = "mem_n_" + mv.id
            row = s.get(MemoryItemRow, item_id)
            if row is None:
                row = MemoryItemRow(id=item_id, tier="neural", kind="production_model", ref_key=mv.checkpoint_key or "",
                                    subject=mv.adapter, item_date=mv.created_at)
                s.add(row)
            row.kind = "production_model"
            row.details_json = {"param_hash": mv.param_hash, "objective": mv.objective, "metrics": mv.metrics_json}

    def drop_removed_records(self) -> int:
        if self.semantic is None:
            return 0
        with self.db.session() as s:
            removed = [f"rec:{rid}" for (rid,) in s.execute(select(RecordRow.id).where(RecordRow.removed.is_(True)))]
        present = set(self.semantic.vectors.all_ids())
        doomed = [r for r in removed if r in present]
        return self.semantic.vectors.remove(doomed) if doomed else 0

    def update_importance(self) -> int:
        """importance = decayed previous importance + log(1 + accesses since last cycle) + graph centrality."""
        centrality: dict[str, float] = {}
        with self.db.session() as s:
            for n in s.execute(select(KGNodeRow)).scalars():
                centrality[n.label.lower()] = float(n.importance or 0.0)
            count = 0
            for row in s.execute(select(MemoryItemRow).where(MemoryItemRow.kind != "access")).scalars():
                accesses = row.access_count
                bonus = centrality.get((row.subject or "").lower(), 0.0)
                row.importance = self.decay * float(row.importance or 0.0) + math.log1p(accesses) + 10 * bonus
                row.access_count = 0
                row.updated_at = utcnow()
                count += 1
            for row in s.execute(select(MemoryItemRow).where(MemoryItemRow.kind == "access")).scalars():
                row.importance = self.decay * float(row.importance or 0.0) + math.log1p(row.access_count)
                row.access_count = 0
        return count

    def prune_artifacts(self, current_cycle_number: int, cycle_numbers: dict[str, int]) -> tuple[int, int]:
        """Delete lossy compression artifacts that were not selected, are not lossless, and are older than
        ``prune_after_cycles``. Raw archive objects are immutable and never touched."""
        pruned, freed = 0, 0
        with self.db.session() as s:
            for r in s.execute(select(CompressionResultRow).where(CompressionResultRow.lossless.is_(False),
                                                                  CompressionResultRow.artifact_key.is_not(None))).scalars():
                if (r.details_json or {}).get("selected") or (r.details_json or {}).get("pruned"):
                    continue
                age = current_cycle_number - cycle_numbers.get(r.cycle_id or "", current_cycle_number)
                if age < self.prune_after_cycles or (r.artifact_key or "").startswith("archive/"):
                    continue
                if self.store.exists(r.artifact_key):
                    freed += self.store.size(r.artifact_key)
                    self.store.delete(r.artifact_key)
                r.details_json = {**(r.details_json or {}), "pruned": True}
                pruned += 1
        if pruned:
            self.db.audit("consolidation", "prune_artifacts", "", count=pruned, bytes=freed)
        return pruned, freed

    def consolidate(self, cycle_id: str | None = None, production_model_id: str | None = None,
                    cycle_number: int | None = None, cycle_numbers: dict[str, int] | None = None) -> ConsolidationResult:
        result = ConsolidationResult()
        result.representations_registered = self.register_representations()
        self.register_checkpoint(production_model_id)
        result.vectors_removed = self.drop_removed_records()
        if self.semantic is not None:
            self.kg.update_importance()
            result.facts_indexed = self.semantic.index_facts()
            self.semantic.save()
        result.importance_updated = self.update_importance()
        if cycle_number is not None and cycle_numbers:
            result.artifacts_pruned, result.bytes_pruned = self.prune_artifacts(cycle_number, cycle_numbers)
        result.tiers = self.inventory()
        if cycle_id:
            flat = {"memory.facts_indexed": result.facts_indexed, "memory.vectors_removed": result.vectors_removed,
                    "memory.artifacts_pruned": result.artifacts_pruned}
            vec = result.tiers.get("semantic", {}).get("vectors", {})
            if vec:
                flat["memory.vectors"] = vec.get("count", 0)
            raw = result.tiers.get("raw")
            if raw:
                flat["memory.raw_logical_bytes"] = raw["logical_bytes"]
                flat["memory.raw_stored_bytes"] = raw["stored_bytes"]
            self.db.record_metrics(flat, cycle_id, "consolidation")
        return result
