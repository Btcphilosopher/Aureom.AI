"""Synthetic network frequency with a known set of disturbances.

Used by the tests, which compare what the detectors find with what was put in, and for demonstrations.
The shapes are simple models, not measurements.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from gridfreq.series import FrequencySeries
from gridfreq.settings import Thresholds

#: 2025-01-15T12:00:00Z
DEFAULT_START = 1_736_942_400_000_000_000


@dataclass(frozen=True)
class Injected:
    kind: str
    start: float
    end: float
    peak: float


def generate(seconds: float = 3600, rate: float = 10.0, *, seed: int = 1, events: bool = True, start_ns: int = DEFAULT_START,
             thresholds: Thresholds | None = None) -> tuple[FrequencySeries, list[Injected]]:  # fmt: skip
    """Return a series and the disturbances injected into it."""
    limits = thresholds or Thresholds()
    rng = np.random.default_rng(seed)
    n = round(seconds * rate)
    t = np.arange(n) / rate
    # Load noise: a first-order process with a time constant of 90 s, far inside the operational limits.
    pull = np.exp(-1 / (rate * 90))
    shocks = rng.normal(0, 0.018 * np.sqrt(1 - pull**2), n)
    wander = np.empty(n)
    level = 0.0
    for i, shock in enumerate(shocks):
        level = level * pull + shock
        wander[i] = level
    values = limits.nominal + wander + rng.normal(0, 0.0008, n)
    truth: list[Injected] = []
    if events:
        if seconds < 1800:
            raise ValueError("At least 1800 seconds are needed to place all disturbances.")
        # Loss of a large generator: a fast fall followed by recovery through reserves.
        at, depth = 0.3 * seconds, limits.statutory * 1.3
        since = np.clip(t - at, 0, None)
        shape = np.exp(-since / 45) - np.exp(-since / 2.5)
        values -= depth * shape / shape.max()
        truth.append(Injected("limit_excursion", at, at + 60, limits.nominal - depth))
        truth.append(Injected("rocof", at, at + 4, -depth / 2.5))
        # Poorly damped oscillation between areas, four minutes at constant amplitude with soft edges.
        first, last = 60 * round(0.6 * seconds / 60), 60 * round(0.6 * seconds / 60) + 240
        inside = (t >= first) & (t < last)
        edge = np.clip(np.minimum(t - first, last - t) / 10, 0, 1)
        values[inside] += (0.03 * edge * np.sin(2 * np.pi * 0.48 * (t - first)))[inside]
        truth.append(Injected("oscillation", first, last, 0.03))
        # Measurement faults: single wrong readings and a communication failure.
        for fraction, jump in ((0.1, 0.35), (0.5, -0.28), (0.85, 0.42)):
            index = round(fraction * n)
            values[index] += jump
            truth.append(Injected("spike", index / rate, (index + 1) / rate, float(values[index])))
        first_missing, count = round(0.75 * n), round(12 * rate)
        values[first_missing : first_missing + count] = np.nan
        truth.append(Injected("gap", first_missing / rate, (first_missing + count) / rate, float("nan")))
    return FrequencySeries(start_ns, rate, np.round(values, 4)), truth
