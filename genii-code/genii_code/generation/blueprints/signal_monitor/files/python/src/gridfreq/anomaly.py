"""Detection of events that matter to the operation of a power system."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import asdict, dataclass

import numpy as np
from numpy.typing import NDArray

from gridfreq import kernels
from gridfreq.filtering import Cleaned
from gridfreq.series import FrequencySeries, iso
from gridfreq.settings import Thresholds
from gridfreq.spectrum import analyse_spectrum

SEVERITIES = ("info", "warning", "critical")


@dataclass(frozen=True)
class Event:
    kind: str  # limit_excursion | rocof | oscillation | spike | gap
    severity: str
    start_ns: int
    end_ns: int
    #: Most extreme value: Hz for excursions and spikes, Hz/s for rates, amplitude in Hz for oscillations.
    peak: float
    description: str

    def as_dict(self) -> dict:
        return {**asdict(self), "start": iso(self.start_ns), "end": iso(self.end_ns), "seconds": (self.end_ns - self.start_ns) / 1e9}


def runs(mask: NDArray[np.bool_], join: int = 0) -> Iterator[tuple[int, int]]:
    """Half-open index ranges where `mask` holds, joining ranges separated by at most `join` samples."""
    edges = np.flatnonzero(np.diff(np.r_[False, mask, False].astype(np.int8)))
    start = end = None
    for a, b in edges.reshape(-1, 2):
        if end is not None and a - end <= join:
            end = b
            continue
        if end is not None:
            yield int(start), int(end)
        start, end = a, b
    if end is not None:
        yield int(start), int(end)


def detect(series: FrequencySeries, cleaned: Cleaned, thresholds: Thresholds) -> list[Event]:
    """All events, in order of time."""
    found = [*_excursions(cleaned.despiked, thresholds), *_rocof(cleaned.despiked, thresholds), *_spikes(series, cleaned),
             *_gaps(series), *_oscillations(cleaned.despiked, thresholds)]  # fmt: skip
    return sorted(found, key=lambda e: (e.start_ns, e.kind))


def _event(series: FrequencySeries, start: int, end: int, kind: str, severity: str, peak: float, description: str) -> Event:
    return Event(kind, severity, series.time_ns(start), series.time_ns(end), float(peak), description)


def _excursions(series: FrequencySeries, limits: Thresholds) -> Iterator[Event]:
    deviation = series.values - limits.nominal
    with np.errstate(invalid="ignore"):
        outside = np.abs(deviation) > limits.operational
    for start, end in runs(outside, join=round(2 * series.rate)):
        part = deviation[start:end]
        extreme = float(part[np.nanargmax(np.abs(part))])
        critical = abs(extreme) > limits.statutory
        limit = limits.statutory if critical else limits.operational
        side = "above" if extreme > 0 else "below"
        yield _event(series, start, end, "limit_excursion", "critical" if critical else "warning", limits.nominal + extreme,
                     f"{abs(extreme) * 1000:.0f} mHz {side} nominal, outside the {'statutory' if critical else 'operational'} limit of ±{limit:g} Hz")  # fmt: skip


def _rocof(series: FrequencySeries, limits: Thresholds) -> Iterator[Event]:
    window = max(2, round(limits.rocof_window * series.rate))
    slope = kernels.rocof(series.values, series.rate, window)
    with np.errstate(invalid="ignore"):
        fast = np.abs(slope) > limits.rocof_warning
    for start, end in runs(fast, join=window):
        # One sample above the threshold is noise; a real imbalance moves the frequency for longer.
        if end - start < max(2, window // 2):
            continue
        part = slope[start:end]
        extreme = float(part[np.nanargmax(np.abs(part))])
        critical = abs(extreme) > limits.rocof_critical
        yield _event(series, start, end, "rocof", "critical" if critical else "warning", extreme,
                     f"Rate of change {extreme:+.3f} Hz/s over {limits.rocof_window:g} s")  # fmt: skip


def _spikes(series: FrequencySeries, cleaned: Cleaned) -> Iterator[Event]:
    for index in np.flatnonzero(cleaned.spikes):
        jump = series.values[index] - cleaned.despiked.values[index]
        yield _event(series, int(index), int(index) + 1, "spike", "info", series.values[index], f"Isolated reading {jump * 1000:+.0f} mHz from its neighbours")


def _gaps(series: FrequencySeries) -> Iterator[Event]:
    for start, end in runs(np.isnan(series.values)):
        seconds = (end - start) / series.rate
        severity = "warning" if seconds >= 5 else "info"
        yield _event(series, start, end, "gap", severity, float("nan"), f"{end - start} samples missing ({seconds:.1f} s)")


def _oscillations(series: FrequencySeries, limits: Thresholds) -> Iterator[Event]:
    """Search consecutive minutes for a dominant oscillation and join the minutes that contain it."""
    block = round(60 * series.rate)
    hits: list[tuple[int, int, float, float]] = []
    for start in range(0, len(series) - block + 1, block):
        part = series.values[start : start + block]
        if np.mean(np.isnan(part)) > 0.1:
            continue
        spectrum = analyse_spectrum(series.replace(part), resolution=0.03, band=limits.oscillation_band)
        strong = [p for p in spectrum.peaks if p.amplitude >= limits.oscillation_amplitude]
        if strong:
            hits.append((start, start + block, strong[0].frequency, strong[0].amplitude))
    while hits:
        start, end, frequency, amplitude = hits.pop(0)
        frequencies = [frequency]
        while hits and hits[0][0] == end and abs(hits[0][2] - frequency) < 0.05:
            _, end, f, a = hits.pop(0)
            frequencies.append(f)
            amplitude = max(amplitude, a)
        mode = float(np.mean(frequencies))
        yield _event(series, start, end, "oscillation", "warning", amplitude, f"Oscillation at {mode:.2f} Hz with an amplitude of {amplitude * 1000:.0f} mHz")
