import numpy as np
import pytest

from gridfreq.series import FrequencySeries
from gridfreq.spectrum import analyse_spectrum, choose_segment


def signal(*tones: tuple[float, float], seconds: int = 1800, rate: float = 10.0, noise: float = 0.002) -> FrequencySeries:
    t = np.arange(int(seconds * rate)) / rate
    values = @{nominal} + np.random.default_rng(5).normal(0, noise, len(t))
    for frequency, amplitude in tones:
        values = values + amplitude * np.sin(2 * np.pi * frequency * t)
    return FrequencySeries(0, rate, values)


def test_finds_each_oscillation_with_its_amplitude():
    peaks = analyse_spectrum(signal((0.48, 0.03), (1.21, 0.012))).peaks
    assert [round(p.frequency, 2) for p in peaks[:2]] == [0.48, 1.21]
    assert peaks[0].amplitude == pytest.approx(0.03, rel=0.03)
    assert peaks[1].amplitude == pytest.approx(0.012, rel=0.05)


def test_noise_alone_has_no_peaks():
    assert analyse_spectrum(signal()).peaks == []


def test_density_integrates_to_the_variance():
    series = signal((0.48, 0.03), noise=0.01)
    result = analyse_spectrum(series)
    assert result.density.sum() * result.resolution == pytest.approx(series.values.var(), rel=0.02)


def test_gaps_are_bridged():
    series = signal((0.48, 0.03))
    series.values[3000:3050] = np.nan
    assert analyse_spectrum(series).peaks[0].frequency == pytest.approx(0.48, abs=0.005)


@pytest.mark.parametrize(("length", "expected"), [(100_000, 2048), (3000, 1024), (40, 16)])
def test_segment_is_a_power_of_two_that_fits(length, expected):
    assert choose_segment(length, 10.0, 0.005) == expected


def test_too_little_data_is_refused():
    with pytest.raises(ValueError, match="16 samples"):
        analyse_spectrum(FrequencySeries(0, 10.0, np.full(10, @{nominal})))
