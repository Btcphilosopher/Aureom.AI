import numpy as np
import pytest

from gridfreq.series import FrequencySeries
from gridfreq.store import HistoryStore


def test_history_survives_and_repeated_imports_do_not_duplicate(tmp_path):
    series = FrequencySeries(1_000, 10.0, np.linspace(@{nominal}, @{nominal} + 0.1, 100))
    store = HistoryStore(tmp_path / "h.db")
    store.append(series)
    store.append(series)
    store.close()
    again = HistoryStore(tmp_path / "h.db")
    assert again.extent() == (1_000, series.time_ns(99), 100)
    np.testing.assert_allclose(again.load().values, series.values)


def test_a_period_is_half_open():
    store = HistoryStore()
    store.append(FrequencySeries(0, 1.0, np.full(10, @{nominal})))
    assert len(store.load(2 * 10**9, 5 * 10**9)) == 3


def test_missing_readings_are_not_stored():
    values = np.full(10, @{nominal})
    values[4] = np.nan
    store = HistoryStore()
    assert store.append(FrequencySeries(0, 1.0, values)) == 9
    assert np.isnan(store.load().values[4])


def test_an_empty_period_is_an_error():
    with pytest.raises(LookupError):
        HistoryStore().load()
