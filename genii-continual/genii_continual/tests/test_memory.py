"""Memory tiers: vector backends, semantic retrieval by similarity/entity/date/source/subject with traceability,
procedural memory and consolidation."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pytest

from genii_continual.infrastructure.object_store import LocalObjectStore
from genii_continual.memory.vector_memory import (
    IVFPQVectorMemory,
    NumpyVectorMemory,
    matches,
)


def _vectors(n: int, dim: int, seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    centres = rng.normal(size=(20, dim))
    x = centres[rng.integers(0, 20, n)] + 0.3 * rng.normal(size=(n, dim))
    return (x / np.linalg.norm(x, axis=1, keepdims=True)).astype(np.float32)


def test_filters() -> None:
    payload = {"dataset_id": "d1", "entities": ["water", "ice"], "date": "2026-03-01", "split": "train"}
    assert matches(payload, {"dataset_id": "d1"})
    assert matches(payload, {"entities": "water"})
    assert matches(payload, {"date": {"gte": "2026-01-01", "lte": "2026-12-31"}})
    assert not matches(payload, {"split": "holdout"})


@pytest.mark.parametrize("backend", ["numpy", "ivfpq", "faiss"])
def test_vector_backends_recall_and_persist(tmp_path: Path, backend: str) -> None:
    dim, n = 64, 3000
    x = _vectors(n, dim)
    store = LocalObjectStore(tmp_path)
    ids = [f"v{i}" for i in range(n)]
    payloads = [{"group": i % 3} for i in range(n)]
    if backend == "numpy":
        mem = NumpyVectorMemory(dim, store, "t")
    elif backend == "ivfpq":
        mem = IVFPQVectorMemory(dim, store, "t")
    else:
        pytest.importorskip("faiss")
        from genii_continual.memory.vector_memory import FaissVectorMemory

        mem = FaissVectorMemory(dim, store, "t")
    mem.add(ids, x, payloads)
    exact = NumpyVectorMemory(dim)
    exact.add(ids, x, payloads)
    queries = x[:50] + 0.05 * np.random.default_rng(1).normal(size=(50, dim)).astype(np.float32)
    recall = []
    for q in queries:
        truth = {h.id for h in exact.search(q, 10)}
        got = {h.id for h in mem.search(q, 10)}
        recall.append(len(truth & got) / 10)
    assert np.mean(recall) > 0.9
    hits = mem.search(queries[0], 10, where={"group": 1})
    assert hits and all(h.payload["group"] == 1 for h in hits)
    assert mem.remove(["v0", "v1"]) == 2 and mem.count() == n - 2
    mem.save()
    again = type(mem)(dim, store, "t")
    assert again.count() == n - 2 and {h.id for h in again.search(x[5], 3)} & {"v5"}


def test_semantic_retrieval_is_traceable(synthesised: dict[str, Any]) -> None:
    rt = synthesised["rt"]
    mem = rt.semantic_memory
    res = mem.retrieve("boiling point of water", k=5)
    assert res["hits"]
    hit = res["hits"][0]
    trace = mem.trace(hit["id"])
    assert trace.get("dataset") or trace.get("evidence")  # every entry leads back to its source
    by_entity = mem.retrieve(entity="water", k=10)
    assert by_entity["hits"] and all("water" in [e.lower() for e in h["payload"].get("entities", [])] or
                                     "water" in h["payload"].get("text", "").lower() for h in by_entity["hits"])
    facts = mem.retrieve("Copper density", k=5, kind="fact")
    assert facts["hits"] and all(h["payload"]["kind"] == "fact" for h in facts["hits"])
    some = res["hits"][0]["payload"].get("dataset_id")
    if some:
        by_source = mem.retrieve(source=some, k=5)
        assert all(h["payload"]["dataset_id"] == some for h in by_source["hits"])
    # trainable_only returns only established facts, never hypotheses or contested claims
    from genii_continual.memory.knowledge_graph import Status

    established = mem.retrieve("melting point", k=20, trainable_only=True)
    assert established["hits"] and all(h["payload"]["status"] in Status.TRAINABLE for h in established["hits"])


def test_procedural_memory_prefers_what_worked(tmp_path: Path) -> None:
    from genii_continual.infrastructure.database import Database
    from genii_continual.memory.memory_consolidation import ProceduralMemory

    db = Database(f"sqlite:///{tmp_path}/p.db")
    db.create_all()
    pm = ProceduralMemory(db)
    for _ in range(5):
        pm.record("codec", "tabular", {"codec": "zstd"}, 4.0)
        pm.record("codec", "tabular", {"codec": "lz4"}, 2.5)
    assert pm.best("codec", "tabular") == {"codec": "zstd"}
    assert pm.best("codec", "unseen-context") == {"codec": "zstd"}  # falls back to the method's overall record


def test_consolidation_registers_tiers(synthesised: dict[str, Any]) -> None:
    from genii_continual.memory.memory_consolidation import MemoryConsolidator
    from genii_continual.memory.raw_memory import RawArchive

    rt = synthesised["rt"]
    cycle = synthesised["cycle"]
    result = MemoryConsolidator(rt.db, rt.store, rt.semantic_memory, rt.kg, RawArchive(rt.store)).consolidate(
        cycle.id, None, cycle.number, {cycle.id: cycle.number})
    tiers = result.tiers
    assert {"raw", "compressed", "semantic", "procedural", "neural"} <= set(tiers)
    assert tiers["raw"]["stored_bytes"] < tiers["raw"]["logical_bytes"]
    assert result.representations_registered > 0
