"""Experience replay with importance sampling.

The buffer keeps a bounded sample of training examples from every task seen so far:

* **Admission** – per-task reservoir sampling, with capacity shared equally between tasks (a new task takes its
  share from the others), so early tasks are never crowded out by large later ones.
* **Prioritised sampling** – examples are drawn with probability p_i ∝ (loss_i + ε)^α (Schaul et al., 2016): what
  the model currently gets wrong is rehearsed more often.
* **Importance weights** – w_i = (N·p_i)^(−β), normalised by max w, correct the bias that prioritisation
  introduces into the gradient; β anneals towards 1 over training.

Only training examples are admitted (never evaluation examples); synthetic examples are admitted with their
synthetic label and are capped at ``max_synthetic_fraction`` of the buffer.
"""

from __future__ import annotations

import json
import random
from typing import Any

import numpy as np

from ..infrastructure.object_store import ObjectStore
from .tasks import Example


class ReplayBuffer:
    def __init__(self, capacity: int = 3000, alpha: float = 0.6, beta: float = 0.4, eps: float = 0.05,
                 max_synthetic_fraction: float = 0.2, seed: int = 0) -> None:
        self.capacity = capacity
        self.alpha = alpha
        self.beta = beta
        self.eps = eps
        self.max_synthetic_fraction = max_synthetic_fraction
        self.by_task: dict[str, list[Example]] = {}
        self.seen: dict[str, int] = {}
        self.priority: dict[str, float] = {}
        self.rng = random.Random(seed)

    def __len__(self) -> int:
        return sum(len(v) for v in self.by_task.values())

    def _quota(self) -> int:
        return max(1, self.capacity // max(1, len(self.by_task)))

    def add(self, examples: list[Example]) -> int:
        added = 0
        for ex in examples:
            if ex.origin == "synthetic" and self._synthetic_count() >= self.max_synthetic_fraction * self.capacity:
                continue
            bucket = self.by_task.setdefault(ex.task_id, [])
            self.seen[ex.task_id] = self.seen.get(ex.task_id, 0) + 1
            quota = self._quota()
            if len(bucket) < quota:
                bucket.append(ex)
                added += 1
            else:
                j = self.rng.randrange(self.seen[ex.task_id])
                if j < quota:
                    bucket[j] = ex
                    added += 1
            self.priority.setdefault(ex.key, 1.0)
        self._shrink()
        return added

    def _synthetic_count(self) -> int:
        return sum(1 for v in self.by_task.values() for e in v if e.origin == "synthetic")

    def _shrink(self) -> None:
        quota = self._quota()
        for task, bucket in self.by_task.items():
            if len(bucket) > quota:
                self.rng.shuffle(bucket)
                del bucket[quota:]
        live = {e.key for v in self.by_task.values() for e in v}
        self.priority = {k: v for k, v in self.priority.items() if k in live}

    def update_priorities(self, examples: list[Example], losses: list[float]) -> None:
        for ex, loss in zip(examples, losses):
            if ex.key in self.priority:
                self.priority[ex.key] = float(loss)

    def sample(self, n: int, exclude_task: str | None = None) -> tuple[list[Example], np.ndarray]:
        pool = [e for t, v in self.by_task.items() if t != exclude_task for e in v]
        if not pool or n <= 0:
            return [], np.zeros(0, dtype=np.float32)
        p = np.array([(self.priority.get(e.key, 1.0) + self.eps) ** self.alpha for e in pool], dtype=np.float64)
        p /= p.sum()
        idx = np.random.default_rng(self.rng.randrange(2**31)).choice(len(pool), size=min(n, len(pool)),
                                                                     replace=len(pool) < n, p=p)
        weights = (len(pool) * p[idx]) ** (-self.beta)
        weights = weights / weights.max()
        return [pool[i] for i in idx], weights.astype(np.float32)

    def anneal(self, progress: float, beta_end: float = 1.0) -> None:
        self.beta = self.beta + (beta_end - self.beta) * min(1.0, max(0.0, progress))

    def tasks(self) -> dict[str, int]:
        return {t: len(v) for t, v in self.by_task.items()}

    def stats(self) -> dict[str, Any]:
        pr = list(self.priority.values())
        return {"size": len(self), "capacity": self.capacity, "tasks": self.tasks(),
                "synthetic": self._synthetic_count(), "mean_priority": float(np.mean(pr)) if pr else None}

    # -- persistence
    def save(self, store: ObjectStore, key: str = "learning/replay.json") -> None:
        payload = {"by_task": {t: [e.to_dict() for e in v] for t, v in self.by_task.items()}, "seen": self.seen,
                   "priority": self.priority, "beta": self.beta}
        store.put(key, json.dumps(payload, ensure_ascii=False).encode("utf-8"))

    def load(self, store: ObjectStore, key: str = "learning/replay.json") -> bool:
        if not store.exists(key):
            return False
        data = json.loads(store.get(key))
        self.by_task = {t: [Example.from_dict(e) for e in v] for t, v in data["by_task"].items()}
        self.seen = {k: int(v) for k, v in data["seen"].items()}
        self.priority = {k: float(v) for k, v in data["priority"].items()}
        self.beta = float(data.get("beta", self.beta))
        return True
