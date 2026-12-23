"""Frozen benchmark suite and Bayesian retention analysis.

The benchmark (the E term of the objective) must stay comparable across model versions and cycles, so it is
*frozen*: items are drawn once from evaluation-vault examples and probes, written to
``learning/benchmark/v<k>.json``, and never edited. When new tasks appear a new suite version is created that keeps
every earlier item and adds items for the new tasks; comparisons between model versions use the items both were
scored on (``common_score``). Benchmark items are evaluation data: they come only from held-out examples.

Retention is also analysed statistically: with k_ref/n_ref correct before and k/n after, the stats engine (R when
available) returns Beta posteriors of both accuracies, P(improved), the expected change and the posterior
probability that accuracy dropped by more than the tolerance.
"""

from __future__ import annotations

import json
import random
from typing import Any

import numpy as np

from ..common.hashing import stable_seed
from ..common.ids import utcnow
from ..infrastructure.object_store import ObjectStore
from ..learning.tasks import Task
from .learning_metrics import loss_to_score, probe_accuracy


class BenchmarkSuite:
    prefix = "learning/benchmark"

    def __init__(self, store: ObjectStore, per_task: int = 24) -> None:
        self.store = store
        self.per_task = per_task
        self.version = 0
        self.items: list[dict[str, Any]] = []
        self._load_latest()

    def _load_latest(self) -> None:
        versions = sorted(int(k.rsplit("/v", 1)[1].split(".")[0]) for k in self.store.list(self.prefix)
                          if k.endswith(".json"))
        if versions:
            self.version = versions[-1]
            self.items = json.loads(self.store.get(f"{self.prefix}/v{self.version}.json"))["items"]

    def tasks(self) -> set[str]:
        return {i["task_id"] for i in self.items}

    def extend(self, tasks: list[Task]) -> bool:
        """Add items for tasks not yet covered; returns True when a new suite version was written."""
        new_items = []
        covered = self.tasks()
        for task in tasks:
            if task.id in covered:
                continue
            rng = random.Random(stable_seed("benchmark", task.id))
            if task.kind == "facts":
                probes = [p for p in task.probes if p["split"] == "holdout"]
                for p in rng.sample(probes, min(self.per_task, len(probes))):
                    new_items.append({"task_id": task.id, "type": "probe", **p})
            hold = task.holdout
            for e in rng.sample(hold, min(self.per_task, len(hold))):
                new_items.append({"task_id": task.id, "type": "lm", "prompt": e.prompt, "completion": e.completion,
                                  "record_id": e.record_id})
        if not new_items:
            return False
        self.version += 1
        self.items = self.items + new_items
        payload = {"version": self.version, "created_at": utcnow().isoformat(), "items": self.items}
        self.store.put(f"{self.prefix}/v{self.version}.json", json.dumps(payload, ensure_ascii=False).encode("utf-8"))
        return True

    def score(self, adapter: Any, items: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        items = self.items if items is None else items
        probes = [i for i in items if i["type"] == "probe"]
        lm = [i for i in items if i["type"] == "lm"]
        out: dict[str, Any] = {"suite_version": self.version, "n_items": len(items)}
        parts = []
        if probes:
            acc, n = probe_accuracy(adapter, probes)
            out.update(probe_accuracy=acc, n_probes=n)
            parts.append((acc, n))
        if lm:
            losses = -adapter.score([i["prompt"] for i in lm], [i["completion"] for i in lm])
            out.update(lm_loss=float(np.mean(losses)), lm_score=loss_to_score(float(np.mean(losses))), n_lm=len(lm))
            per_task: dict[str, list[float]] = {}
            for item, loss in zip(lm, losses):
                per_task.setdefault(item["task_id"], []).append(float(loss))
            out["per_task_lm_score"] = {t: loss_to_score(float(np.mean(v))) for t, v in per_task.items()}
            parts.append((out["lm_score"], len(lm)))
        out["score"] = (sum(v * n for v, n in parts) / sum(n for _, n in parts)) if parts else float("nan")
        return out

    def common_score(self, adapter: Any, task_ids: set[str]) -> dict[str, Any]:
        return self.score(adapter, [i for i in self.items if i["task_id"] in task_ids])


def bayesian_retention(stats_engine: Any, tasks: dict[str, dict[str, int]], tolerance: float = 0.03) -> dict[str, Any]:
    """``tasks``: task id -> {successes, trials, previous_successes, previous_trials}. Returns per-task Beta
    posteriors, P(improved), expected change and P(degraded by more than ``tolerance``)."""
    return stats_engine.run("bayesian_retention", {"tasks": tasks, "tolerance": tolerance})
