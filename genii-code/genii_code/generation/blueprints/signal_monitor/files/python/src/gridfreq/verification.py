"""Independent checks of the numerical results, against answers known without this code.

    python -m gridfreq.verification

The unit tests ask whether the code does what its author meant. These checks ask whether the numbers are
right: analytic values for pure signals, NumPy's FFT for spectra, and disturbances placed at known times
for the detectors. The output is JSON, and the exit code is 1 when any check fails.
"""

from __future__ import annotations

import json
import sys

import numpy as np

from gridfreq import kernels
from gridfreq.analysis import analyse
from gridfreq.series import FrequencySeries
from gridfreq.settings import Thresholds
from gridfreq.spectrum import analyse_spectrum
from gridfreq.synthetic import generate

SEEDS = range(100, 112)


def _check(name: str, measured: float, limit: float, unit: str) -> dict:
    return {"name": name, "measured": float(f"{measured:.4g}"), "limit": limit, "unit": unit, "ok": bool(measured <= limit)}


def sine_amplitudes() -> dict:
    """The spectrum must return the amplitude and frequency of sines between bins, not only on them."""
    limits, worst = Thresholds(), 0.0
    t = np.arange(36_000) / 10.0
    for frequency, amplitude in ((0.2513, 0.02), (0.4807, 0.03), (1.1371, 0.015)):
        noise = np.random.default_rng(5).normal(0, 0.0005, len(t))
        series = FrequencySeries(0, 10.0, limits.nominal + amplitude * np.sin(2 * np.pi * frequency * t) + noise)
        peak = analyse_spectrum(series).peaks[0]
        worst = max(worst, abs(peak.amplitude / amplitude - 1), abs(peak.frequency / frequency - 1))
    return _check("amplitude and frequency of known sines", 100 * worst, 2.0, "% error")


def ramp_rate() -> dict:
    """The rate of change of a straight ramp is its slope."""
    slope = -0.37
    ramp = Thresholds().nominal + slope * np.arange(600) / 10.0
    rates = kernels.rocof(ramp, 10.0, 5)
    return _check("rate of change of a known ramp", float(np.nanmax(np.abs(rates - slope))), 1e-9, "Hz/s error")
#% if native


def kernels_agree() -> dict:
    """Rust against NumPy, two implementations that share no code, over a realistic day."""
    from gridfreq.kernels import native, reference

    signal = generate(86_400, 10.0, seed=3)[0].interpolated()
    worst = 0.0
    for a, b in (
        (native.welch(signal, 10.0, 4096), reference.welch(signal, 10.0, 4096)),
        (native.lowpass(signal, 10.0, 1.0, 20), reference.lowpass(signal, 10.0, 1.0, 20)),
        (native.hampel(signal, 10, 6.0, 0.001)[0], reference.hampel(signal, 10, 6.0, 0.001)[0]),
    ):
        worst = max(worst, float(np.nanmax(np.abs(a - b)) / np.nanmax(np.abs(b))))
    return _check("Rust kernel against NumPy on one day of data", worst, 1e-9, "relative difference")
#% endif


def detection() -> list[dict]:
    """Every injected disturbance must be found, and nothing else reported, for data not used in the tests."""
    missed = false = total = 0
    for seed in SEEDS:
        series, truth = generate(3600, 10.0, seed=seed)
        found = analyse(series).events
        start = series.start_ns / 1e9
        total += len(truth)
        for item in truth:
            missed += not any(e.kind == item.kind and e.start_ns / 1e9 - start < item.end + 5 and e.end_ns / 1e9 - start > item.start - 5 for e in found)
        for event in found:
            first, last = event.start_ns / 1e9 - start, event.end_ns / 1e9 - start
            false += not any(first < item.end + 90 and last > item.start - 5 for item in truth)
    return [
        _check(f"disturbances missed out of {total}", missed, 0, "events"),
        _check(f"false reports in {len(SEEDS)} hours of new data", false, 0, "events"),
    ]


def main() -> int:
    checks = [sine_amplitudes(), ramp_rate(), *detection()]
#% if native
    from gridfreq.kernels import native

    if native.available():
        checks.append(kernels_agree())
    else:
        checks.append({"name": "Rust kernel against NumPy", "measured": None, "limit": None, "unit": "not built", "ok": False})
#% endif
    print(json.dumps({"backend": kernels.backend(), "checks": checks}))
    return 0 if all(c["ok"] for c in checks) else 1


if __name__ == "__main__":
    sys.exit(main())
