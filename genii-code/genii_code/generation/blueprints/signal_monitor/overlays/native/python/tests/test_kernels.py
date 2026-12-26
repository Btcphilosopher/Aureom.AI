"""The Rust kernel and the NumPy reference must agree on every input."""

import numpy as np
import pytest

from gridfreq.kernels import native, reference

pytestmark = pytest.mark.skipif(not native.available(), reason="the Rust kernel is not built")


def signals():
    rng = np.random.default_rng(11)
    walk = @{nominal} + np.cumsum(rng.normal(0, 0.002, 5000))
    gaps = walk.copy()
    gaps[rng.integers(0, 5000, 200)] = np.nan
    gaps[1000:1100] = np.nan
    spiky = walk.copy()
    spiky[rng.integers(0, 5000, 50)] += rng.normal(0, 1, 50)
    return {"walk": walk, "gaps": gaps, "spiky": spiky, "constant": np.full(300, @{nominal}), "short": walk[:40]}


@pytest.mark.parametrize("name", signals())
def test_filters_agree(name):
    signal = signals()[name]
    for half in (1, 2, 10):
        (a, mask_a), (b, mask_b) = native.hampel(signal, half, 5.0, 0.001), reference.hampel(signal, half, 5.0, 0.001)
        np.testing.assert_array_equal(mask_a, mask_b)
        np.testing.assert_allclose(a, b, rtol=0, atol=1e-12)
    for cutoff, half in ((0.5, 9), (2.0, 30)):
        np.testing.assert_allclose(native.lowpass(signal, 10.0, cutoff, half), reference.lowpass(signal, 10.0, cutoff, half), rtol=0, atol=1e-9)
    for window in (2, 5, 10):
        np.testing.assert_allclose(native.rocof(signal, 10.0, window), reference.rocof(signal, 10.0, window), rtol=0, atol=1e-10)
    for buckets in (1, 7, 40):
        for a, b in zip(native.envelope(signal, buckets), reference.envelope(signal, buckets), strict=True):
            np.testing.assert_allclose(a, b, rtol=0, atol=1e-12)


@pytest.mark.parametrize("segment", [2, 4, 16, 256, 4096])
def test_spectra_agree_with_numpy_fft(segment):
    signal = signals()["walk"]
    ours, theirs = native.welch(signal, 10.0, segment), reference.welch(signal, 10.0, segment)
    np.testing.assert_allclose(ours, theirs, rtol=1e-9, atol=1e-18)


@pytest.mark.parametrize("backend", [native, reference], ids=["rust", "numpy"])
def test_both_refuse_the_same_requests(backend):
    signal = np.full(100, @{nominal})
    for call in (lambda: backend.welch(signal, 10.0, 100), lambda: backend.welch(signal, 10.0, 128), lambda: backend.lowpass(signal, 10.0, 6.0, 5), lambda: backend.rocof(signal, 10.0, 1)):
        with pytest.raises(ValueError):
            call()
