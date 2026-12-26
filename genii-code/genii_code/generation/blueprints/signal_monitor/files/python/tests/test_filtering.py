import numpy as np

from gridfreq.filtering import clean
from gridfreq.series import FrequencySeries


def test_spikes_are_removed_and_marked():
    t = np.arange(3000) / 10
    truth = @{nominal} + 0.05 * np.sin(2 * np.pi * 0.01 * t)
    measured = truth.copy()
    measured[[500, 1500]] += [0.7, -0.4]
    cleaned = clean(FrequencySeries(0, 10.0, measured))
    assert np.flatnonzero(cleaned.spikes).tolist() == [500, 1500]
    np.testing.assert_allclose(cleaned.despiked.values, truth, atol=0.004)


def test_a_real_step_is_not_mistaken_for_a_spike():
    values = np.r_[np.full(300, @{nominal}), np.full(300, @{nominal} - 0.3)]
    values += np.random.default_rng(0).normal(0, 0.001, len(values))
    cleaned = clean(FrequencySeries(0, 10.0, values))
    assert not cleaned.spikes[298:303].any()


def test_smoothing_removes_fast_variation_without_delay():
    t = np.arange(4000) / 10
    slow = @{nominal} + 0.1 * np.sin(2 * np.pi * 0.02 * t)
    cleaned = clean(FrequencySeries(0, 10.0, slow + 0.02 * np.sin(2 * np.pi * 2.5 * t)))
    np.testing.assert_allclose(cleaned.smooth.values[100:-100], slow[100:-100], atol=1e-3)


def test_gaps_stay_gaps():
    values = np.full(1000, @{nominal})
    values[400:500] = np.nan
    cleaned = clean(FrequencySeries(0, 10.0, values))
    assert np.isnan(cleaned.despiked.values[400:500]).all()
    assert np.isnan(cleaned.smooth.values[450])
