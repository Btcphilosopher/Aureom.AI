"""The R module is called for real, and its results are compared with NumPy where both can compute them."""

import numpy as np
import pytest
from fastapi.testclient import TestClient

from gridfreq import statistics_r
from gridfreq.api import create_app
from gridfreq.filtering import clean
from gridfreq.series import FrequencySeries
from gridfreq.store import HistoryStore
from gridfreq.synthetic import generate

pytestmark = pytest.mark.skipif(not statistics_r.available(), reason="Rscript is not installed")


def test_r_and_numpy_agree():
    series = clean(generate(3600, 10.0, seed=1)[0]).despiked
    result = statistics_r.run(series)
    values = series.values[np.isfinite(series.values)]
    deviation = values - @{nominal}
    assert result["distribution"]["n"] == len(values)
    assert result["distribution"]["mean"] == pytest.approx(deviation.mean(), abs=1e-12)
    assert result["distribution"]["standard_deviation"] == pytest.approx(values.std(), rel=1e-12)
    assert result["exceedance"]["operational"] == pytest.approx(np.mean(np.abs(deviation) > 0.2))
    assert result["computed_by"].startswith("R version")


def test_missing_readings_reach_r_as_missing():
    values = @{nominal} + np.random.default_rng(0).normal(0, 0.01, 2000)
    values[100:200] = np.nan
    assert statistics_r.run(FrequencySeries(0, 10.0, values))["distribution"]["n"] == 1900


def test_failures_in_r_are_reported():
    with pytest.raises(ValueError, match="at least 8 readings"):
        statistics_r.run(FrequencySeries(0, 10.0, np.full(5, @{nominal})))


def test_endpoint():
    store = HistoryStore()
    store.append(generate(3600, 10.0, seed=2)[0])
    with TestClient(create_app(store)) as client:
        body = client.get("/api/v1/statistics").json()
    assert body["persistence"]["lag_one"] > 0.9
