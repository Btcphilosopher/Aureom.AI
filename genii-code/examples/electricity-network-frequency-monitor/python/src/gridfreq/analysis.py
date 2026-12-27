"""One complete analysis: cleaning, statistics, spectrum and events."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

import numpy as np

from gridfreq import kernels
from gridfreq.anomaly import Event, detect
from gridfreq.filtering import Cleaned, clean
from gridfreq.series import FrequencySeries, iso
from gridfreq.settings import Thresholds
from gridfreq.spectrum import Spectrum, analyse_spectrum


@dataclass(frozen=True)
class Analysis:
    series: FrequencySeries
    cleaned: Cleaned
    spectrum: Spectrum
    events: list[Event]
    summary: dict


def analyse(series: FrequencySeries, thresholds: Thresholds | None = None) -> Analysis:
    limits = thresholds or Thresholds()
    cleaned = clean(series)
    spectrum = analyse_spectrum(cleaned.despiked, band=limits.oscillation_band)
    events = detect(series, cleaned, limits)
    values = cleaned.despiked.values[np.isfinite(cleaned.despiked.values)]
    deviation = values - limits.nominal
    summary = {
        "start": iso(series.start_ns), "end": iso(series.end_ns), "seconds": series.duration, "rate": series.rate,
        "samples": len(series), "missing_percent": round(100 * series.missing, 3),
        "mean": float(values.mean()), "standard_deviation": float(values.std()),
        "minimum": float(values.min()), "maximum": float(values.max()),
        "percentiles": {str(p): float(np.percentile(values, p)) for p in (1, 5, 50, 95, 99)},
        "outside_operational_percent": round(100 * float(np.mean(np.abs(deviation) > limits.operational)), 4),
        "outside_statutory_percent": round(100 * float(np.mean(np.abs(deviation) > limits.statutory)), 4),
        "events": dict(sorted(Counter(e.kind for e in events).items())), "backend": kernels.backend(),
    }  # fmt: skip
    return Analysis(series, cleaned, spectrum, events, summary)
