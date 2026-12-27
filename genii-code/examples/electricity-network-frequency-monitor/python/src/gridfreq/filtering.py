"""Cleaning of measured frequency: spikes are removed first, then fast variation."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from gridfreq import kernels
from gridfreq.series import FrequencySeries


@dataclass(frozen=True)
class Cleaned:
    #: Spikes replaced by the local median. Used for limits and rates.
    despiked: FrequencySeries
    #: Additionally low-pass filtered. Used for display and slow trends.
    smooth: FrequencySeries
    spikes: NDArray[np.bool_]


def clean(series: FrequencySeries, *, spike_window: float = 2.0, sigmas: float = 6.0, cutoff: float | None = None) -> Cleaned:
    """Remove single-sample spikes within `spike_window` seconds and smooth below `cutoff` Hz.

    The default cut-off is a tenth of the sampling rate, at most 0.5 Hz.
    """
    half = max(2, round(spike_window * series.rate / 2))
    despiked, spikes = kernels.hampel(series.values, half, sigmas)
    cutoff = cutoff or min(0.5, series.rate / 10)
    # 2.75 / length is the half-width of the transition band of a Blackman-windowed filter.
    half_length = max(4, round(2.75 * series.rate / cutoff / 2))
    smooth = kernels.lowpass(despiked, series.rate, cutoff, half_length)
    return Cleaned(series.replace(despiked), series.replace(smooth), spikes)
