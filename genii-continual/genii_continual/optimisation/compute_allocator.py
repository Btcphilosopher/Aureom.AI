"""Compute-aware allocation of training effort.

Training time is the scarcest resource of a cycle. The allocator splits the training stage's step budget between
the cycle's new tasks, and the relearning stage's budget between earlier tasks, in proportion to how much there is
to gain:

* **novelty** of a new task – the current model's loss on it (high loss → much to learn); tasks the model already
  represents well get few steps (and their examples are skipped by the dynamic sampler);
* **size** – more distinct examples justify more steps, with diminishing returns (square root);
* **forgetting** – for relearning, the measured drop since the task's best score, plus a weakness term.

Budgets respect a floor (``min_steps``) so no task is ignored, and the totals scale to the time actually available
in the stage window, measured from the observed seconds per step.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any


@dataclass
class Allocation:
    task_id: str
    steps: int
    weight: float
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {"task_id": self.task_id, "steps": self.steps, "weight": round(self.weight, 4), "reason": self.reason}


def steps_for_time(seconds_available: float, seconds_per_step: float | None, default_steps: int,
                   safety: float = 0.8) -> int:
    if not seconds_per_step or seconds_per_step <= 0 or not math.isfinite(seconds_available):
        return default_steps
    return max(1, int(seconds_available * safety / seconds_per_step))


def allocate_new_tasks(tasks: list[dict[str, Any]], total_steps: int, min_steps: int = 20,
                       well_represented_loss: float = 0.35) -> list[Allocation]:
    """``tasks``: dicts with id, n_train and loss (current model's mean loss on the task)."""
    if not tasks:
        return []
    weights = []
    for t in tasks:
        novelty = max(0.0, float(t.get("loss", 1.0)) - well_represented_loss)
        size = math.sqrt(max(1, int(t.get("n_train", 1))))
        weights.append(novelty * size)
    total_w = sum(weights)
    out = []
    budget = max(total_steps, min_steps * len(tasks))
    for t, w in zip(tasks, weights):
        if total_w <= 0:
            steps, reason = budget // len(tasks), "uniform"
        else:
            steps = int(round(budget * w / total_w))
            reason = "well_represented" if w == 0 else "novelty×size"
        out.append(Allocation(t["id"], max(min_steps, steps), w, reason))
    return out


def allocate_relearning(scores: dict[str, dict[str, Any]], forgetting: dict[str, float], total_steps: int,
                        min_steps: int = 10, max_tasks: int = 6) -> list[Allocation]:
    candidates = []
    for task_id, s in scores.items():
        retention = s.get("retention")
        if retention is None or (isinstance(retention, float) and math.isnan(retention)):
            continue
        w = 2.0 * forgetting.get(task_id, 0.0) + (1.0 - retention)
        candidates.append((w, task_id))
    candidates.sort(reverse=True)
    chosen = [(w, t) for w, t in candidates[:max_tasks] if w > 0]
    total_w = sum(w for w, _ in chosen)
    return [Allocation(t, max(min_steps, int(round(total_steps * w / total_w))), w,
                       "forgetting" if forgetting.get(t, 0) > 0 else "weak") for w, t in chosen] if total_w else []
