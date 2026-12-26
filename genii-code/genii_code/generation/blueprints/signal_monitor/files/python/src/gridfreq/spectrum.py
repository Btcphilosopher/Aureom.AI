"""Spectral analysis of frequency deviations."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from gridfreq import kernels
from gridfreq.series import FrequencySeries


@dataclass(frozen=True)
class Peak:
    frequency: float
    #: Amplitude of the equivalent sine, in Hz.
    amplitude: float
    #: Power relative to the surrounding noise floor.
    prominence: float


@dataclass(frozen=True)
class Spectrum:
    frequencies: NDArray[np.float64]
    density: NDArray[np.float64]
    resolution: float
    segment: int
    peaks: list[Peak]


def choose_segment(length: int, rate: float, resolution: float) -> int:
    """Largest power of two that reaches `resolution` Hz and still leaves several segments to average."""
    wanted = 2 ** round(np.log2(rate / resolution))
    longest = 2 ** int(np.log2(max(length // 2, 2)))
    return int(max(2, min(wanted, longest)))


def analyse_spectrum(series: FrequencySeries, *, resolution: float = 0.005, band: tuple[float, float] = (0.1, 2.0), prominence: float = 8.0) -> Spectrum:
    """Power spectral density and the oscillation peaks within `band`."""
    if len(series) < 16:
        raise ValueError("At least 16 samples are needed for a spectrum.")
    segment = choose_segment(len(series), series.rate, resolution)
    density = kernels.welch(series.interpolated(), series.rate, segment)
    frequencies = np.arange(segment // 2 + 1) * series.rate / segment
    peaks = find_peaks(frequencies, density, band, prominence)
    return Spectrum(frequencies, density, series.rate / segment, segment, peaks)


def find_peaks(frequencies: NDArray[np.float64], density: NDArray[np.float64], band: tuple[float, float], prominence: float) -> list[Peak]:
    """Local maxima that rise `prominence` times above the median of their neighbourhood."""
    step = frequencies[1] - frequencies[0]
    first, last = np.searchsorted(frequencies, [band[0], min(band[1], frequencies[-2])])
    reach = max(6, round(0.1 / step))
    peaks: list[Peak] = []
    for k in range(max(int(first), 2), int(last)):
        if density[k] < density[k - 1 : k + 2].max():
            continue
        # The main lobe of the window covers two bins on each side and is left out of the background.
        around = np.r_[density[max(1, k - reach) : k - 2], density[k + 3 : k + 3 + reach]]
        floor = float(np.median(around)) if len(around) else 0.0
        if floor <= 0 or density[k] < prominence * floor:
            continue
        lobe = slice(k - 2, k + 3)
        power = float((density[lobe] - floor).clip(min=0).sum() * step)
        centre = float((frequencies[lobe] * density[lobe]).sum() / density[lobe].sum())
        peaks.append(Peak(centre, float(np.sqrt(2 * power)), float(density[k] / floor)))
    return sorted(peaks, key=lambda p: -p.amplitude)
