"""Compression evaluation: storage reduction, reconstruction error, semantic retention, retrieval accuracy and
downstream task performance - and the rule that a smaller representation is only chosen when it keeps enough of
what downstream learning needs."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

import numpy as np


@dataclass
class CompressionEvaluation:
    method: str
    lossless: bool
    original_bytes: int
    compressed_bytes: int
    reconstruction_error: float | None = None  # relative RMSE (0 for lossless)
    semantic_retention: float | None = None  # cosine similarity of meaning, 1 = unchanged
    retrieval_accuracy: float | None = None  # recall of the right neighbours / concepts
    downstream_score: float | None = None  # downstream metric on compressed data / on original data
    seconds: float = 0.0
    details: dict[str, Any] = field(default_factory=dict)

    @property
    def ratio(self) -> float:
        return self.original_bytes / max(1, self.compressed_bytes)

    @property
    def storage_reduction(self) -> float:
        return 1.0 - self.compressed_bytes / max(1, self.original_bytes)

    def retention(self) -> float:
        """The weakest of the quality measures that apply: a representation is as good as its worst loss."""
        if self.lossless:
            return 1.0
        scores = [s for s in (self.semantic_retention, self.retrieval_accuracy, self.downstream_score) if s is not None]
        if self.reconstruction_error is not None:
            scores.append(max(0.0, 1.0 - self.reconstruction_error))
        return float(min(scores)) if scores else 0.0

    def to_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out.update(ratio=self.ratio, storage_reduction=self.storage_reduction, retention=self.retention())
        return out


def select_representation(evaluations: list[CompressionEvaluation], min_retention: float = 0.9) -> dict[str, Any]:
    """Pick the representation for downstream learning: the best ratio among those whose retention is at least
    ``min_retention``; lossless representations always qualify. Smaller alone is never enough."""
    if not evaluations:
        return {"chosen": None, "reason": "nothing evaluated"}
    eligible = [e for e in evaluations if e.retention() >= min_retention]
    rejected = [{"method": e.method, "ratio": e.ratio, "retention": e.retention()} for e in evaluations
                if e.retention() < min_retention]
    if not eligible:
        best = max(evaluations, key=lambda e: e.retention())
        return {"chosen": best.method, "reason": "no representation met the retention floor; kept the most faithful",
                "rejected": rejected}
    best = max(eligible, key=lambda e: (e.ratio, e.retention()))
    return {"chosen": best.method, "ratio": best.ratio, "retention": best.retention(),
            "reason": f"highest ratio with retention >= {min_retention}", "rejected": rejected}


def downstream_retention(x_original: np.ndarray, x_compressed: np.ndarray, target: np.ndarray, task: str,
                         seed: int = 0) -> dict[str, float] | None:
    """Fit the same simple model on original and on compressed features (5-fold CV) and compare scores.
    Regression uses ridge R^2; classification uses logistic-regression accuracy."""
    from sklearn.linear_model import LogisticRegression, Ridge
    from sklearn.model_selection import KFold, StratifiedKFold, cross_val_score
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    mask = np.all(np.isfinite(x_original), axis=1) & np.all(np.isfinite(x_compressed), axis=1)
    if task == "regression":
        mask &= np.isfinite(target.astype(float))
    x_o, x_c, y = x_original[mask], x_compressed[mask], target[mask]
    if len(y) < 30:
        return None
    if task == "classification":
        _, counts = np.unique(y, return_counts=True)
        if len(counts) < 2 or counts.min() < 5:
            return None
        cv = StratifiedKFold(5, shuffle=True, random_state=seed)
        model = make_pipeline(StandardScaler(), LogisticRegression(max_iter=500))
        scoring = "accuracy"
    else:
        if np.std(y.astype(float)) == 0:
            return None
        cv = KFold(5, shuffle=True, random_state=seed)
        model = make_pipeline(StandardScaler(), Ridge(alpha=1.0))
        scoring = "r2"
    original = float(np.mean(cross_val_score(model, x_o, y, cv=cv, scoring=scoring)))
    compressed = float(np.mean(cross_val_score(model, x_c, y, cv=cv, scoring=scoring)))
    if original <= 0:
        return {"original": original, "compressed": compressed, "retention": 1.0 if compressed >= original else 0.0}
    return {"original": original, "compressed": compressed, "retention": float(max(0.0, min(1.0, compressed / original)))}
