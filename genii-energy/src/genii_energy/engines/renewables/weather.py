"""Synthetic weather with realistic statistics. It is never presented as observed weather."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pandas as pd
from scipy import stats

HOURS_PER_YEAR = 8760


@dataclass
class Weather:
    index: pd.DatetimeIndex
    temperature_c: np.ndarray
    clearness: np.ndarray
    """Cloud factor on clear-sky irradiance, 0 to 1."""
    wind_driver: np.ndarray
    """Standard normal process shared by all sites, for correlated wind."""
    seed: int

    def __len__(self) -> int:
        return len(self.index)


def _ar1(rng: np.random.Generator, n: int, rho: float) -> np.ndarray:
    """First-order autoregressive process with unit variance."""
    from scipy.signal import lfilter

    e = rng.standard_normal(n) * math.sqrt(1 - rho**2)
    e[0] = rng.standard_normal()
    return lfilter([1.0], [1.0, -rho], e)


def synthetic(
    start: str = "2030-01-01",
    hours: int = HOURS_PER_YEAR,
    seed: int = 1,
    latitude: float = 53.0,
    mean_temperature_c: float = 10.0,
) -> Weather:
    """Hourly weather for a temperate maritime climate such as Britain's."""
    rng = np.random.default_rng(seed)
    index = pd.date_range(start, periods=hours, freq="h", tz="UTC")
    day = index.dayofyear.to_numpy() + index.hour.to_numpy() / 24
    hour = index.hour.to_numpy()
    season = -np.cos(2 * np.pi * (day - 20) / 365.25)
    slow = _ar1(rng, hours, 0.992)
    temperature = (
        mean_temperature_c + 6.3 * season + 2.8 * np.cos(2 * np.pi * (hour - 15) / 24) * (1 + 0.4 * season) + 3.0 * slow
    )
    # Cloud: Beta-distributed clearness that changes over hours.
    u = stats.norm.cdf(_ar1(rng, hours, 0.90))
    mean = 0.56 + 0.10 * season
    clearness = stats.beta.ppf(np.clip(u, 1e-4, 1 - 1e-4), 2.4 * mean / 0.56, 1.9 * (1 - mean) / 0.44)
    return Weather(index, temperature, clearness, _ar1(rng, hours, 0.975), seed)


def wind_speed(
    weather: Weather, mean_ms: float, k: float, site_seed: int = 0, correlation: float = 0.8, seasonal: float = 0.14
) -> np.ndarray:
    """Hourly wind at a site: Weibull with the given mean, stormier in winter, correlated with the other sites."""
    rng = np.random.default_rng([weather.seed, site_seed, 7])
    own = _ar1(rng, len(weather), 0.96)
    z = correlation * weather.wind_driver + math.sqrt(1 - correlation**2) * own
    day = weather.index.dayofyear.to_numpy()
    scale = mean_ms / math.gamma(1 + 1 / k)
    base = scale * (-np.log(np.clip(1 - stats.norm.cdf(z), 1e-9, 1))) ** (1 / k)
    return base * (1 + seasonal * np.cos(2 * np.pi * (day - 15) / 365.25))


def lull(speeds: np.ndarray, first_hour: int, hours: int, level: float = 0.35) -> np.ndarray:
    """The same weather with a calm spell, blended in and out over 12 hours."""
    n = len(speeds)
    t = np.arange(n)
    ramp = np.clip(np.minimum((t - first_hour) / 12 + 1, (first_hour + hours - t) / 12 + 1), 0, 1)
    return speeds * (1 - (1 - level) * ramp)
