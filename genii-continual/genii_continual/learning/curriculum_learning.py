"""Curriculum learning: present easier examples first and widen to the full set according to a pacing function
(Bengio et al., 2009; Hacohen & Weinshall, 2019).

Difficulty is the current model's loss on the example (a self-paced, model-aware measure), optionally blended with
a length prior. The pacing function g(t) gives the fraction of the difficulty-sorted pool available at training
progress t ∈ [0, 1]:

* ``linear`` : g(t) = s + (1 − s)·t
* ``root``   : g(t) = sqrt(s² + (1 − s²)·t)          (fast early widening)
* ``step``   : g(t) = s, then 1 after half of training
"""

from __future__ import annotations

import math
import random
from typing import Any

import numpy as np

from .tasks import Example


def pacing(kind: str, start: float, progress: float) -> float:
    progress = min(1.0, max(0.0, progress))
    if kind == "linear":
        return start + (1 - start) * progress
    if kind == "step":
        return start if progress < 0.5 else 1.0
    return math.sqrt(start ** 2 + (1 - start ** 2) * progress)


def difficulty(adapter: Any, examples: list[Example], length_weight: float = 0.1,
               batch_size: int = 64) -> np.ndarray:
    if not examples:
        return np.zeros(0)
    loss = -adapter.score([e.prompt for e in examples], [e.completion for e in examples], batch_size)
    lengths = np.array([len(e.completion) for e in examples], dtype=np.float64)
    length_term = (lengths - lengths.mean()) / (lengths.std() + 1e-9)
    return loss + length_weight * length_term


class Curriculum:
    def __init__(self, examples: list[Example], scores: np.ndarray, kind: str = "root", start: float = 0.3,
                 seed: int = 0) -> None:
        order = np.argsort(scores)
        self.sorted = [examples[i] for i in order]
        self.scores = scores[order]
        self.kind = kind
        self.start = start
        self.rng = random.Random(seed)

    def available(self, progress: float) -> list[Example]:
        n = max(1, int(round(pacing(self.kind, self.start, progress) * len(self.sorted))))
        return self.sorted[:n]

    def sample(self, n: int, progress: float) -> list[Example]:
        pool = self.available(progress)
        return [pool[self.rng.randrange(len(pool))] for _ in range(n)]

    def summary(self) -> dict[str, Any]:
        return {"kind": self.kind, "start": self.start, "n": len(self.sorted),
                "difficulty_min": float(self.scores.min()) if len(self.scores) else None,
                "difficulty_max": float(self.scores.max()) if len(self.scores) else None}
