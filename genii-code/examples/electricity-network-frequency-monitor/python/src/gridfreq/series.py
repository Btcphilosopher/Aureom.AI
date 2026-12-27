"""Uniformly sampled frequency series with explicit gaps."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

import numpy as np
from numpy.typing import NDArray

NS = 1_000_000_000


@dataclass(frozen=True)
class FrequencySeries:
    """Samples at a constant rate. A missing sample is NaN, never an invented value."""

    start_ns: int
    rate: float
    values: NDArray[np.float64]

    def __post_init__(self) -> None:
        if not self.rate > 0:
            raise ValueError("The sampling rate must be positive.")
        object.__setattr__(self, "values", np.ascontiguousarray(self.values, dtype=np.float64))

    def __len__(self) -> int:
        return len(self.values)

    @property
    def duration(self) -> float:
        return len(self) / self.rate

    @property
    def end_ns(self) -> int:
        """Time just after the last sample."""
        return self.time_ns(len(self))

    @property
    def missing(self) -> float:
        """Fraction of samples that are missing."""
        return float(np.mean(np.isnan(self.values))) if len(self) else 0.0

    def time_ns(self, index: int) -> int:
        return self.start_ns + round(index * NS / self.rate)

    def index_at(self, time_ns: int) -> int:
        return round((time_ns - self.start_ns) * self.rate / NS)

    def replace(self, values: NDArray[np.float64]) -> FrequencySeries:
        return FrequencySeries(self.start_ns, self.rate, values)

    def between(self, start_ns: int | None, end_ns: int | None) -> FrequencySeries:
        first = 0 if start_ns is None else min(max(self.index_at(start_ns), 0), len(self))
        last = len(self) if end_ns is None else min(max(self.index_at(end_ns), first), len(self))
        return FrequencySeries(self.time_ns(first), self.rate, self.values[first:last])

    def interpolated(self) -> NDArray[np.float64]:
        """Values with gaps bridged by straight lines, for transforms that need complete data."""
        known = np.isfinite(self.values)
        if known.all():
            return self.values
        if not known.any():
            raise ValueError("The series contains no valid sample.")
        positions = np.arange(len(self))
        return np.interp(positions, positions[known], self.values[known])

    @classmethod
    def from_samples(cls, times_ns: NDArray[np.int64], values: NDArray[np.float64], rate: float | None = None) -> FrequencySeries:
        """Place time-stamped samples on a uniform grid.

        The rate is inferred from the median spacing unless given. Samples that fall on the same grid
        point are averaged; grid points without a sample are missing.
        """
        if len(times_ns) == 0:
            raise ValueError("No samples.")
        order = np.argsort(times_ns, kind="stable")
        times, values = np.asarray(times_ns, dtype=np.int64)[order], np.asarray(values, dtype=np.float64)[order]
        if rate is None:
            steps = np.diff(times)
            steps = steps[steps > 0]
            if len(steps) == 0:
                raise ValueError("At least two different timestamps are needed to infer the sampling rate.")
            rate = _tidy_rate(NS / float(np.median(steps)))
        start = int(times[0])
        index = np.rint((times - start) * (rate / NS)).astype(np.int64)
        length = int(index[-1]) + 1
        if length > 50 * len(times) + 1000:
            raise ValueError("The timestamps are too sparse for the sampling rate; check the time column or pass the rate.")
        valid = np.isfinite(values)
        total = np.bincount(index[valid], weights=values[valid], minlength=length)
        count = np.bincount(index[valid], minlength=length)
        with np.errstate(invalid="ignore", divide="ignore"):
            grid = np.where(count > 0, total / count, np.nan)
        return cls(start, rate, grid)


def _tidy_rate(rate: float) -> float:
    """Undo rounding in the source: 10.0000003 Hz means 10 Hz, and 0.99997 Hz means 1 Hz."""
    for candidate in (round(rate), 1 / round(1 / rate) if rate < 1 else 0):
        if candidate and abs(rate / candidate - 1) < 5e-3:
            return float(candidate)
    return rate


def iso(time_ns: int) -> str:
    seconds, rest = divmod(time_ns, NS)
    return datetime.fromtimestamp(seconds, UTC).strftime("%Y-%m-%dT%H:%M:%S") + f".{rest // 1_000_000:03d}Z"
