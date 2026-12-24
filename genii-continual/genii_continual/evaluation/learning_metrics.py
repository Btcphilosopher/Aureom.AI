"""Learning metrics and the cycle objective.

Task scores (all in [0, 1], higher is better):

* record tasks: s = 1 − L / ln 256, where L is the mean next-byte negative log-likelihood (nats). 0 means no
  better than uniform over bytes, 1 means perfect prediction.
* fact tasks: multiple-choice accuracy — the true object must have the highest mean log-likelihood among the
  options (true object and objects of other facts with the same relation).

Each task is scored on two disjoint example sets: ``retention`` (a fixed sample of its *training* examples, i.e.
what was learned) and ``holdout`` (its evaluation-vault examples, i.e. generalisation).

Continual-learning metrics over the accuracy matrix R (R[i, j] = score on task j after the i-th training step;
Lopez-Paz & Ranzato, 2017; Chaudhry et al., 2018):

* average accuracy  A_T = mean_j R[T, j]
* backward transfer BWT = mean_{j<T} (R[T, j] − R[j, j])  (negative = forgetting)
* forward transfer  FWT = mean_{j>1} (R[j−1, j] − b_j), b_j the score of the initial model
* forgetting        f_j = max_{l<T} R[l, j] − R[T, j]

Objective (configurable weights):  J = α·I + β·G + γ·R + δ·E − λ·F − μ·C
with I retention, G generalisation, R retrieval accuracy, E benchmark score, F forgetting and C compute cost
(seconds / budget). Every term is reported separately; J is never computed from training loss alone.
"""

from __future__ import annotations

import math
import random
import time
from dataclasses import asdict, dataclass, field
from typing import Any

import numpy as np

from ..common.hashing import stable_seed
from ..learning.tasks import Task

LN256 = math.log(256.0)


def loss_to_score(loss: float) -> float:
    if loss is None or not math.isfinite(loss):
        return float("nan")
    return float(min(1.0, max(0.0, 1.0 - loss / LN256)))


def probe_accuracy(adapter: Any, probes: list[dict[str, Any]]) -> tuple[float, int]:
    """Multiple-choice accuracy: score every option of every probe in one batched pass."""
    if not probes:
        return float("nan"), 0
    prompts, completions, owner = [], [], []
    for i, p in enumerate(probes):
        for option in p["options"]:
            prompts.append(p["prompt"])
            completions.append(option)
            owner.append(i)
    scores = adapter.score(prompts, completions)
    best: dict[int, tuple[float, str]] = {}
    for i, option, s in zip(owner, completions, scores):
        if i not in best or s > best[i][0]:
            best[i] = (float(s), option)
    correct = sum(1 for i, p in enumerate(probes) if best.get(i, (0, None))[1] == p["answer"])
    return correct / len(probes), len(probes)


def mean_loss(adapter: Any, examples: list[Any]) -> float:
    if not examples:
        return float("nan")
    return float(-np.mean(adapter.score([e.prompt for e in examples], [e.completion for e in examples])))


@dataclass
class TaskScore:
    task_id: str
    kind: str
    retention: float
    holdout: float
    retention_loss: float
    holdout_loss: float
    n_retention: int
    n_holdout: int
    probe_train: float | None = None
    probe_holdout: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def retention_sample(task: Task, n: int = 96) -> list[Any]:
    rng = random.Random(stable_seed("retention", task.id))
    return rng.sample(task.train, min(n, len(task.train)))


def retention_score(adapter: Any, task: Task, n: int = 48) -> float:
    """Retention only (train-probe accuracy for fact tasks, else the fixed retention sample's score): the cheap
    measurement used for accuracy-matrix rows after every task."""
    if task.kind == "facts" and task.probes:
        acc, k = probe_accuracy(adapter, [p for p in task.probes if p["split"] == "train"][:n])
        if k:
            return acc
    return loss_to_score(mean_loss(adapter, retention_sample(task, n)))


def score_task(adapter: Any, task: Task, n: int = 96) -> TaskScore:
    keep = retention_sample(task, n)
    hold = task.holdout[:n]
    r_loss, h_loss = mean_loss(adapter, keep), mean_loss(adapter, hold)
    if task.kind == "facts" and task.probes:
        p_train, n_pt = probe_accuracy(adapter, [p for p in task.probes if p["split"] == "train"][:n])
        p_hold, n_ph = probe_accuracy(adapter, [p for p in task.probes if p["split"] == "holdout"][:n])
        retention = p_train if n_pt else loss_to_score(r_loss)
        holdout = p_hold if n_ph else loss_to_score(h_loss)
        return TaskScore(task.id, task.kind, retention, holdout, r_loss, h_loss, n_pt or len(keep),
                         n_ph or len(hold), p_train if n_pt else None, p_hold if n_ph else None)
    return TaskScore(task.id, task.kind, loss_to_score(r_loss), loss_to_score(h_loss), r_loss, h_loss,
                     len(keep), len(hold))


# ------------------------------------------------------------------------------------------------ matrix

@dataclass
class AccuracyMatrix:
    tasks: list[str]
    rows: list[list[float]] = field(default_factory=list)  # one row per training step, NaN before a task exists
    labels: list[str] = field(default_factory=list)
    baseline: dict[str, float] = field(default_factory=dict)

    def add_row(self, label: str, scores: dict[str, float]) -> None:
        self.labels.append(label)
        self.rows.append([scores.get(t, float("nan")) for t in self.tasks])

    def matrix(self) -> np.ndarray:
        return np.array(self.rows, dtype=np.float64) if self.rows else np.zeros((0, len(self.tasks)))

    def metrics(self, trained_order: list[str] | None = None) -> dict[str, Any]:
        """Metrics assume row i was recorded after training task ``trained_order[i]``."""
        R = self.matrix()
        if R.size == 0:
            return {}
        order = trained_order or self.tasks[: len(R)]
        col = {t: i for i, t in enumerate(self.tasks)}
        last = R[-1]
        valid = ~np.isnan(last)
        out: dict[str, Any] = {"average_accuracy": float(np.nanmean(last)) if valid.any() else float("nan")}
        bwt, fwt, forgetting = [], [], {}
        for i, t in enumerate(order[:-1]):
            j = col.get(t)
            if j is None or i >= len(R):
                continue
            if not math.isnan(R[i, j]) and not math.isnan(last[j]):
                bwt.append(last[j] - R[i, j])
            history = R[: len(R) - 1, j]
            history = history[~np.isnan(history)]
            if len(history) and not math.isnan(last[j]):
                forgetting[t] = float(max(0.0, history.max() - last[j]))
        for i, t in enumerate(order[1:], start=1):
            j = col.get(t)
            if j is None or i - 1 >= len(R):
                continue
            before = R[i - 1, j]
            if t in self.baseline and not math.isnan(before):
                fwt.append(before - self.baseline[t])
        out["backward_transfer"] = float(np.mean(bwt)) if bwt else float("nan")
        out["forward_transfer"] = float(np.mean(fwt)) if fwt else float("nan")
        out["forgetting"] = float(np.mean(list(forgetting.values()))) if forgetting else 0.0
        out["forgetting_by_task"] = forgetting
        return out

    def to_dict(self) -> dict[str, Any]:
        return {"tasks": self.tasks, "labels": self.labels,
                "rows": [[None if math.isnan(v) else round(v, 6) for v in r] for r in self.rows],
                "baseline": self.baseline}


# ------------------------------------------------------------------------------------------------ objective

@dataclass
class ObjectiveTerms:
    retention: float  # I
    generalisation: float  # G
    retrieval: float  # R
    benchmark: float  # E
    forgetting: float  # F
    compute: float  # C (seconds / budget)

    def to_dict(self) -> dict[str, float]:
        return asdict(self)


def objective(terms: ObjectiveTerms, weights: Any) -> dict[str, Any]:
    """J = αI + βG + γR + δE − λF − μC. Missing (NaN) terms contribute 0 and are listed."""
    w = {"retention": weights.alpha, "generalisation": weights.beta, "retrieval": weights.gamma,
         "benchmark": weights.delta, "forgetting": -weights.lambda_, "compute": -weights.mu}
    contributions, missing = {}, []
    for name, weight in w.items():
        value = getattr(terms, name)
        if value is None or (isinstance(value, float) and math.isnan(value)):
            missing.append(name)
            contributions[name] = 0.0
        else:
            contributions[name] = weight * value
    return {"J": float(sum(contributions.values())), "terms": terms.to_dict(), "contributions": contributions,
            "weights": {"alpha": weights.alpha, "beta": weights.beta, "gamma": weights.gamma,
                        "delta": weights.delta, "lambda": weights.lambda_, "mu": weights.mu},
            "missing": missing}


def pareto_front(points: list[dict[str, float]], maximise: list[str], minimise: list[str]) -> list[int]:
    """Indices of non-dominated points (multi-objective comparison of candidates or strategies)."""
    front = []
    for i, p in enumerate(points):
        dominated = False
        for j, q in enumerate(points):
            if i == j:
                continue
            ge = all(q[k] >= p[k] for k in maximise) and all(q[k] <= p[k] for k in minimise)
            gt = any(q[k] > p[k] for k in maximise) or any(q[k] < p[k] for k in minimise)
            if ge and gt:
                dominated = True
                break
        if not dominated:
            front.append(i)
    return front


def learning_efficiency(score_gain: float, compute_seconds: float) -> float:
    """Score gained per compute-minute."""
    return score_gain / max(compute_seconds / 60.0, 1e-9)


def inference_performance(adapter: Any, prompts: list[str], completions: list[str], generate_prompts: list[str],
                          max_new_tokens: int = 32) -> dict[str, float]:
    """Scoring throughput (tokens/s) and generation latency (s per prompt, tokens/s)."""
    out: dict[str, float] = {}
    if prompts:
        tokens = sum(len(adapter.tokenizer.encode(p)) + len(adapter.tokenizer.encode(c)) + 2
                     for p, c in zip(prompts, completions)) if hasattr(adapter, "tokenizer") else 0
        t = time.perf_counter()
        adapter.score(prompts, completions)
        dt = time.perf_counter() - t
        out["score_tokens_per_second"] = tokens / dt if dt > 0 else float("nan")
        out["score_seconds"] = dt
    if generate_prompts and hasattr(adapter, "generate"):
        t = time.perf_counter()
        produced = 0
        for i, p in enumerate(generate_prompts):
            text = adapter.generate(p, max_new_tokens=max_new_tokens, temperature=0.7, seed=i)
            produced += len(text.encode("utf-8"))
        dt = time.perf_counter() - t
        out["generate_latency_seconds"] = dt / len(generate_prompts)
        out["generate_tokens_per_second"] = produced / dt if dt > 0 else float("nan")
    return out
