"""Turns evidence into a probability of being right, and measures whether that probability means what it says."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

import numpy as np
from pydantic import BaseModel

from ..core.cognitive_state import Candidate, Outcome, VerificationReport
from .bayesian_logistic import fit, sigmoid

# What a pass and a failure of each check are worth in log-odds before anything has been measured. `calibrate` replaces
# them with values fitted to labelled results.
DEFAULT_EVIDENCE: dict[str, tuple[float, float]] = {
    "examples": (3.0, -4.0),
    "equations": (5.0, -5.0),
    "statistic": (4.0, -4.0),
    "dimensions": (0.2, -4.0),
    "bounds": (0.0, -3.0),
    "formal_model": (1.6, -0.9),
    "second_solution": (1.3, -0.9),
    "arithmetic": (0.2, -0.8),
    "constants": (0.1, -0.5),
    "reproduction": (0.1, -1.5),
    "static_analysis": (0.1, -2.0),
    "probing": (0.4, -0.6),
    "integration": (0.3, -0.8),
    "types": (0.1, -0.4),
}
_OTHER = {"bias": 0.0, "agreement": 1.2, "disagreement": -0.6, "by_program": 0.0, "by_solver": 0.0}
FEATURES = [*(f"{n}_{o}" for n in DEFAULT_EVIDENCE for o in ("pass", "fail")), *_OTHER]


def evidence_features(
    candidate: Candidate, report: VerificationReport, agreeing: float, disagreeing: float, separate_verifier: bool
) -> dict[str, float]:
    """What is known about a candidate, without knowing whether it is right."""
    values = dict.fromkeys(FEATURES, 0.0)
    for check in report.checks:
        if check.name not in DEFAULT_EVIDENCE or check.outcome is Outcome.INCONCLUSIVE:
            continue
        # A reading by the model that also wrote the candidate is worth half.
        scale = 0.5 if check.basis == "model" and not separate_verifier else 1.0
        if check.outcome is Outcome.PASS:
            values[f"{check.name}_pass"] = scale
        else:
            values[f"{check.name}_fail"] = scale
    values["bias"] = 1.0
    values["agreement"] = agreeing
    values["disagreement"] = disagreeing
    values["by_program"] = float(candidate.method == "sandbox")
    values["by_solver"] = float(candidate.method == "solver")
    return values


def _default_weights() -> dict[str, float]:
    weights = {f"{name}_pass": p for name, (p, _) in DEFAULT_EVIDENCE.items()}
    weights |= {f"{name}_fail": f for name, (_, f) in DEFAULT_EVIDENCE.items()}
    return weights | _OTHER


class CorrectnessModel(BaseModel):
    """P(right | evidence). `fitted_on` is the number of labelled results behind it, zero for the defaults."""

    weights: dict[str, float]
    fitted_on: int = 0
    description: str = "default weights, not calibrated"

    @classmethod
    def default(cls) -> CorrectnessModel:
        return cls(weights=_default_weights())

    @property
    def calibrated(self) -> bool:
        return self.fitted_on > 0

    def probability(self, features: dict[str, float]) -> float:
        return float(sigmoid(sum(self.weights.get(name, 0.0) * value for name, value in features.items())))

    @classmethod
    def fitted(cls, rows: Sequence[dict[str, float]], correct: Sequence[bool], description: str) -> CorrectnessModel:
        """Fit to labelled results. The defaults are the prior, so a check that was rarely seen keeps its default."""
        prior = _default_weights()
        x = np.array([[row.get(name, 0.0) for name in FEATURES] for row in rows], dtype=float).reshape(-1, len(FEATURES))
        posterior = fit(x, np.array(correct, dtype=float), np.array([prior[n] for n in FEATURES]), 1.0)
        weights = dict(zip(FEATURES, map(float, posterior.mean), strict=True))
        return cls(weights=weights, fitted_on=len(rows), description=description)

    @classmethod
    def load(cls, folder: Path) -> CorrectnessModel:
        path = folder / "correctness.json"
        return cls.model_validate_json(path.read_text()) if path.exists() else cls.default()

    def save(self, folder: Path) -> Path:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "correctness.json"
        path.write_text(json.dumps(self.model_dump(), indent=2) + "\n")
        return path


# Measuring


def brier_score(confidence: Sequence[float], correct: Sequence[bool]) -> float:
    return float(np.mean((np.asarray(confidence) - np.asarray(correct, dtype=float)) ** 2))


def log_loss(confidence: Sequence[float], correct: Sequence[bool]) -> float:
    p = np.clip(np.asarray(confidence, dtype=float), 1e-6, 1 - 1e-6)
    y = np.asarray(correct, dtype=float)
    return float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))


class Bin(BaseModel):
    low: float
    high: float
    count: int
    confidence: float
    accuracy: float


def reliability(confidence: Sequence[float], correct: Sequence[bool], bins: int = 5) -> list[Bin]:
    """Bins of equal width: in each, how sure the system was and how often it was right."""
    p, y = np.asarray(confidence, dtype=float), np.asarray(correct, dtype=float)
    index = np.minimum((p * bins).astype(int), bins - 1)
    return [
        Bin(low=k / bins, high=(k + 1) / bins, count=int((index == k).sum()), confidence=float(p[index == k].mean()),
            accuracy=float(y[index == k].mean()))
        for k in range(bins) if (index == k).any()
    ]  # fmt: skip


def expected_calibration_error(confidence: Sequence[float], correct: Sequence[bool], bins: int = 5) -> float:
    """The average gap between confidence and accuracy, weighted by how many results fall in each bin."""
    total = len(confidence)
    return sum(b.count / total * abs(b.confidence - b.accuracy) for b in reliability(confidence, correct, bins))
