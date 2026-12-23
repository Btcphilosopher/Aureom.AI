"""Learns from measured outcomes which strategy to try on which problem.

A contextual bandit. For each strategy the chance of success is modelled by a Bayesian logistic regression over features
of the problem. Choosing draws from the posterior (Thompson sampling), so a strategy with few observations is still
tried now and then, and one that has failed often is not.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import numpy as np
from pydantic import BaseModel

from ..core.problem_representation import Domain, ProblemState
from ..evaluation.bayesian_logistic import Posterior, fit
from ..hypotheses.strategies import Strategy, fitting

# Order of preference before anything has been measured.
PRIOR_SUCCESS = {
    "direct": 0.5, "program": 0.5, "equations": 0.4, "constraints": 0.4, "check_backwards": 0.45,
    "first_principles": 0.45, "elimination": 0.45, "write_code": 0.55, "edge_cases_first": 0.5, "trace_examples": 0.5,
}  # fmt: skip
CONTEXT = ["bias", *(d.value for d in Domain), "quantities", "words", "equations", "dataset"]


class Observation(BaseModel):
    """One measured outcome of one strategy."""

    strategy: str
    signature: dict[str, Any]
    success: bool
    # `ground_truth` from a benchmark with known answers, `verified` from a decisive check during normal use.
    label: str = "verified"
    tokens: int = 0


def context_vector(signature: dict[str, Any]) -> np.ndarray:
    domain = signature["domain"]
    return np.array(
        [1.0, *(float(d.value == domain) for d in Domain), min(signature["quantities"], 12) / 12,
         min(signature["words"], 150) / 150, float(signature["equations"]), float(signature["dataset"])]
    )  # fmt: skip


class StrategySelector:
    def __init__(
        self, observations: list[Observation] | None = None, learned: bool = True, min_observations: int = 20,
        seed: int | None = 0,
    ) -> None:  # fmt: skip
        self.observations = observations or []
        self.learned = learned
        self.min_observations = min_observations
        self._random = np.random.default_rng(seed)
        self._posteriors: dict[str, Posterior] = {}
        self._stale = True
        self._lock = threading.Lock()

    @property
    def active(self) -> bool:
        return self.learned and len(self.observations) >= self.min_observations

    def observe(self, observation: Observation) -> None:
        self.observations.append(observation)
        self._stale = True

    def _prior(self, name: str) -> np.ndarray:
        mean = np.zeros(len(CONTEXT))
        p = PRIOR_SUCCESS.get(name, 0.4)
        mean[0] = np.log(p / (1 - p))
        return mean

    def _refit(self) -> None:
        with self._lock:
            if not self._stale:
                return
            for name in {o.strategy for o in self.observations}:
                mine = [o for o in self.observations if o.strategy == name]
                x = np.array([context_vector(o.signature) for o in mine])
                y = np.array([o.success for o in mine], dtype=float)
                # What was only verified during use is weaker evidence than an answer that was known.
                weights = np.array([1.0 if o.label == "ground_truth" else 0.5 for o in mine])
                self._posteriors[name] = fit(x, y, self._prior(name), 1.0, weights)
            self._stale = False

    def success(self, name: str, state: ProblemState) -> float:
        """The estimated chance that a strategy solves this problem."""
        if self.active:
            self._refit()
            if name in self._posteriors:
                return float(self._posteriors[name].probability(context_vector(state.signature))[0])
        return PRIOR_SUCCESS.get(name, 0.4)

    def choose(self, state: ProblemState, count: int, exploration: float = 0.0) -> list[Strategy]:
        """Up to `count` strategies, the most promising first, with a different kind of calculation in each if possible."""
        options = fitting(state)
        scores = {s.name: self.success(s.name, state) for s in options}
        if self.active and exploration > 0 and self._random.random() < exploration:
            features = context_vector(state.signature)
            for s in options:
                posterior = self._posteriors.get(s.name)
                if posterior:
                    scores[s.name] = float(1 / (1 + np.exp(-features @ posterior.sample(self._random))))
        ranked = sorted(options, key=lambda s: -scores[s.name])
        chosen: list[Strategy] = []
        for strategy in ranked:
            # Two approaches that calculate in the same way fail together. A new kind comes first.
            if strategy.method not in {c.method for c in chosen}:
                chosen.append(strategy)
        chosen += [s for s in ranked if s not in chosen]
        return sorted(chosen[:count], key=lambda s: -scores[s.name])

    def summary(self) -> list[dict[str, Any]]:
        """Measured success of every strategy in every domain."""
        rows = []
        for name in sorted({o.strategy for o in self.observations}):
            for domain in Domain:
                mine = [o for o in self.observations if o.strategy == name and o.signature["domain"] == domain.value]
                if mine:
                    rows.append({"strategy": name, "domain": domain.value, "trials": len(mine),
                                 "successes": sum(o.success for o in mine),
                                 "mean_tokens": round(sum(o.tokens for o in mine) / len(mine))})  # fmt: skip
        return rows

    def save(self, folder: Path) -> Path:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "strategies.json"
        path.write_text(json.dumps([o.model_dump() for o in self.observations]) + "\n")
        return path

    @classmethod
    def load(cls, folder: Path, **options: Any) -> StrategySelector:
        path = folder / "strategies.json"
        rows = json.loads(path.read_text()) if path.exists() else []
        return cls([Observation.model_validate(r) for r in rows], **options)
