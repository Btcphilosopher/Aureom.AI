"""Reference implementation of the kernels in NumPy."""

from __future__ import annotations

import warnings

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from numpy.typing import NDArray

NAME = "numpy"
Array = NDArray[np.float64]


def welch(signal: Array, rate: float, segment: int) -> Array:
    """One-sided power spectral density: Hann window, 50 % overlap, mean removed from every segment."""
    signal = np.asarray(signal, dtype=np.float64)
    if segment < 2 or segment & (segment - 1) or len(signal) < segment or not rate > 0:
        raise ValueError("The segment must be a power of two no longer than the signal, and the rate positive.")
    window = 0.5 - 0.5 * np.cos(2 * np.pi * np.arange(segment) / segment)
    parts = sliding_window_view(signal, segment)[:: segment // 2]
    total = np.zeros(segment // 2 + 1)
    for block in np.array_split(parts, max(1, len(parts) // 256)):
        shaped = (block - block.mean(axis=1, keepdims=True)) * window
        total += (np.abs(np.fft.rfft(shaped, axis=1)) ** 2).sum(axis=0)
    density = total / (rate * (window**2).sum() * len(parts))
    density[1:-1] *= 2
    return density


def hampel(signal: Array, half_window: int, sigmas: float, floor: float) -> tuple[Array, NDArray[np.bool_]]:
    """Replace isolated outliers by the median of their window; missing samples stay missing."""
    signal = np.asarray(signal, dtype=np.float64)
    padded = np.pad(signal, half_window, constant_values=np.nan)
    windows = sliding_window_view(padded, 2 * half_window + 1)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)  # windows without data
        median = np.nanmedian(windows, axis=1)
        deviation = np.nanmedian(np.abs(windows - median[:, None]), axis=1)
    enough = np.isfinite(windows).sum(axis=1) >= 3
    sigma = np.maximum(1.482602218505602 * deviation, floor)
    with np.errstate(invalid="ignore"):
        replaced = enough & np.isfinite(signal) & (np.abs(signal - median) > sigmas * sigma)
    return np.where(replaced, median, signal), replaced


def lowpass_taps(rate: float, cutoff: float, half_length: int) -> Array:
    offsets = np.arange(-half_length, half_length + 1)
    ratio = 2 * cutoff / rate
    phase = 2 * np.pi * np.arange(2 * half_length + 1) / (2 * half_length)
    taps = ratio * np.sinc(ratio * offsets) * (0.42 - 0.5 * np.cos(phase) + 0.08 * np.cos(2 * phase))
    return taps / taps.sum()


def lowpass(signal: Array, rate: float, cutoff: float, half_length: int) -> Array:
    """Zero-phase low-pass filter that renormalises its weights around gaps and at the ends."""
    signal = np.asarray(signal, dtype=np.float64)
    if not rate > 0 or not 0 < cutoff < rate / 2 or half_length < 1:
        raise ValueError("The cut-off must lie between 0 and half the sampling rate.")
    taps = lowpass_taps(rate, cutoff, half_length)
    known = np.isfinite(signal)
    total = np.convolve(np.where(known, signal, 0.0), taps)[half_length : half_length + len(signal)]
    weight = np.convolve(known.astype(float), taps)[half_length : half_length + len(signal)]
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(weight >= 0.5, total / weight, np.nan)


def rocof(signal: Array, rate: float, window: int) -> Array:
    """Least-squares slope over a centred window, in Hz/s."""
    signal = np.asarray(signal, dtype=np.float64)
    if window < 2 or not rate > 0:
        raise ValueError("The window must cover at least two samples.")
    out = np.full(len(signal), np.nan)
    if len(signal) < window:
        return out
    offsets = np.arange(window) - (window - 1) / 2
    slopes = sliding_window_view(signal, window) @ offsets * (rate / (offsets**2).sum())
    first = (window - 1) // 2
    out[first : first + len(slopes)] = slopes
    return out


def envelope(signal: Array, buckets: int) -> tuple[Array, Array, Array]:
    """Minimum, maximum and mean of equal parts of the signal; NaN where a part holds no data."""
    signal = np.asarray(signal, dtype=np.float64)
    low, high, mean = (np.full(buckets, np.nan) for _ in range(3))
    for b in range(buckets):
        part = signal[b * len(signal) // buckets : (b + 1) * len(signal) // buckets]
        part = part[np.isfinite(part)]
        if len(part):
            low[b], high[b], mean[b] = part.min(), part.max(), part.mean()
    return low, high, mean
