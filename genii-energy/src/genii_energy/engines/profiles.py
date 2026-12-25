"""Hourly demand, wind, solar and prices for a system. All series are synthetic and labelled so."""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache

import numpy as np
import pandas as pd

from genii_energy.engines.renewables import solar as pv
from genii_energy.engines.renewables import wind as wt
from genii_energy.engines.renewables.weather import Weather, synthetic, wind_speed
from genii_energy.model.components import DistributionNetwork, ExternalGrid, HvdcLink, Load, SolarFarm, WindFarm
from genii_energy.model.system import EnergySystem

YEAR = 8760
NOTE = "Hourly demand, weather and prices are synthetic, from statistical models of a British climate and demand"

# Share of the daily peak by hour, on working days and at weekends.
_WORK = {
    "residential": [35, 30, 28, 27, 28, 34, 50, 66, 64, 55, 50, 49, 50, 48, 47, 52, 66, 88, 100, 98, 90, 78, 62, 45],
    "commercial": [32, 30, 30, 30, 32, 40, 58, 78, 92, 98, 100, 100, 98, 99, 98, 95, 88, 74, 60, 50, 44, 40, 36, 33],
    "industrial": [78, 76, 76, 76, 78, 84, 92, 97, 100, 100, 100, 99, 97, 99, 99, 98, 95, 91, 88, 86, 85, 83, 81, 79],
    "data_centre": [95, 95, 94, 94, 94, 95, 96, 97, 98, 99, 100, 100, 100, 100, 100, 100, 99, 99, 98, 98, 97, 97, 96, 95],
    "ev_charging": [48, 34, 22, 16, 12, 12, 16, 22, 26, 26, 26, 28, 30, 30, 32, 38, 54, 78, 95, 100, 96, 86, 74, 60],
    "heating": [40, 38, 38, 42, 52, 74, 96, 100, 88, 74, 66, 60, 57, 56, 58, 66, 78, 88, 90, 86, 78, 66, 54, 46],
    "hydrogen": [100] * 24,
    "railway": [18, 10, 8, 10, 28, 62, 90, 100, 96, 78, 72, 72, 72, 74, 78, 86, 96, 100, 90, 72, 60, 50, 40, 28],
    "mixed": [56, 53, 51, 50, 51, 56, 68, 80, 85, 86, 87, 87, 87, 86, 85, 87, 93, 100, 99, 94, 88, 80, 70, 61],
}  # fmt: skip
_WEEKEND = {
    "residential": 1.03,
    "commercial": 0.55,
    "industrial": 0.80,
    "data_centre": 0.99,
    "ev_charging": 0.9,
    "heating": 1.0,
    "hydrogen": 1.0,
    "railway": 0.7,
    "mixed": 0.87,
}
_SEASON = {
    "residential": 0.16,
    "commercial": 0.07,
    "industrial": 0.02,
    "data_centre": -0.03,
    "ev_charging": 0.08,
    "heating": 0.55,
    "hydrogen": 0.0,
    "railway": 0.03,
    "mixed": 0.13,
}
_PER_DEGREE = {
    "residential": -0.008,
    "commercial": -0.004,
    "industrial": 0.0,
    "data_centre": 0.002,
    "ev_charging": -0.004,
    "heating": -0.045,
    "hydrogen": 0.0,
    "railway": -0.002,
    "mixed": -0.006,
}


@lru_cache(maxsize=16)
def year_weather(year: int, seed: int) -> Weather:
    return synthetic(f"{year}-01-01", YEAR, seed)


@lru_cache(maxsize=256)
def demand_shape(sector: str, load_factor: float, year: int, seed: int, noise: float = 0.015) -> np.ndarray:
    """A year of demand as a share of its peak, with the load factor given."""
    from genii_energy.engines.renewables.weather import _ar1

    w = year_weather(year, seed)
    hour, weekday, day = w.index.hour.to_numpy(), w.index.dayofweek.to_numpy(), w.index.dayofyear.to_numpy()
    s = np.array(_WORK[sector], float)[hour] / 100
    s = np.where(weekday >= 5, s * _WEEKEND[sector], s)
    s *= 1 + _SEASON[sector] * np.cos(2 * np.pi * (day - 18) / 365)
    usual = 10 - 6.3 * np.cos(2 * np.pi * (day - 20) / 365.25)
    s *= np.maximum(1 + _PER_DEGREE[sector] * (w.temperature_c - usual), 0.1)
    rng = np.random.default_rng([seed, sum(map(ord, sector)), 11])
    s *= 1 + noise * _ar1(rng, YEAR, 0.85)
    s = s / s.max()
    if s.mean() < 0.999:
        # Stretch or squeeze below the peak so that the mean meets the load factor.
        lo, hi = 0.05, 30.0
        for _ in range(50):
            mid = (lo * hi) ** 0.5
            lo, hi = (mid, hi) if (s**mid).mean() > load_factor else (lo, mid)
        s = s ** ((lo * hi) ** 0.5)
    return s


@dataclass
class Series:
    index: pd.DatetimeIndex
    demand: dict[str, np.ndarray] = field(default_factory=dict)
    """MW by load or distribution network."""
    wind: dict[str, np.ndarray] = field(default_factory=dict)
    """Available output as a share of capacity, by wind farm."""
    solar: dict[str, np.ndarray] = field(default_factory=dict)
    price: dict[str, np.ndarray] = field(default_factory=dict)
    """GBP/MWh at each interconnection."""
    temperature_c: np.ndarray = field(default_factory=lambda: np.zeros(0))
    notes: list[str] = field(default_factory=lambda: [NOTE])

    @property
    def total_demand(self) -> np.ndarray:
        return sum(self.demand.values(), np.zeros(len(self.index)))

    def iso(self) -> list[str]:
        return [t.isoformat() for t in self.index]


def pick(year_series: np.ndarray, first: int, hours: int) -> np.ndarray:
    return np.take(year_series, np.arange(first, first + hours), mode="wrap")


def price_shape(year: int, seed: int) -> np.ndarray:
    """Wholesale price over a year relative to its mean: two daily peaks, cheaper when windy or sunny, sometimes negative."""
    from genii_energy.engines.renewables.weather import _ar1
    from genii_energy.model.components import SolarFarm as SF

    w = year_weather(year, seed)
    demand = demand_shape("mixed", 0.62, year, seed)
    speeds = wind_speed(w, 9.0, 2.1, 99, correlation=1.0)
    wind = np.interp(speeds, wt.SPEEDS, wt.power_curve("offshore_15")) / 15
    sun = pv.output_per_unit(SF(id="p", name="p", bus="b", p_ac_mw=1, p_dc_mw=1.2), w, 52.5, -1.5)["ac"]
    residual = demand * 1.0 - 0.42 * wind - 0.30 * sun
    z = (residual - residual.mean()) / residual.std()
    noise = _ar1(np.random.default_rng([seed, 5]), YEAR, 0.7)
    p = 1 + 0.27 * z + 0.05 * np.maximum(z - 1.2, 0) ** 2 * 3 - 0.32 * np.maximum(-z - 1.3, 0) + 0.06 * noise
    return p / p.mean()


_price_cache: dict[tuple[int, int], np.ndarray] = {}


def prices(mean: float, start: pd.Timestamp, hours: int, seed: int) -> np.ndarray:
    key = (start.year, seed)
    if key not in _price_cache:
        _price_cache[key] = price_shape(*key)
    return mean * pick(_price_cache[key], hour_of_year(start), hours)


def hour_of_year(t: pd.Timestamp) -> int:
    return (t.dayofyear - 1) * 24 + t.hour


def moment(start: str) -> pd.Timestamp:
    t = pd.Timestamp(start)
    return t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")


def series(
    system: EnergySystem,
    start: str = "2030-01-14",
    hours: int = 24,
    seed: int = 1,
    *,
    load: float = 1.0,
    wind: float | None = None,
    solar: float | None = None,
    calm_from: int | None = None,
    calm_hours: int = 0,
) -> Series:
    """Series for every component from `start`. Constant `wind` or `solar` shares replace the weather when given."""
    t0 = moment(start)
    year, first = t0.year, hour_of_year(t0)
    weather = year_weather(year, seed)
    out = Series(pd.date_range(t0, periods=hours, freq="h"), temperature_c=pick(weather.temperature_c, first, hours))
    for ld in system.of(Load):
        out.demand[ld.id] = (
            load * ld.p_mw * pick(demand_shape(ld.sector, round(ld.load_factor, 3), year, seed), first, hours)
        )
    suns: dict[tuple[float, float], tuple[pd.DataFrame, pd.DataFrame]] = {}

    def sunshine(lat: float, lon: float) -> tuple[pd.DataFrame, pd.DataFrame]:
        key = (round(lat, 1), round(lon, 1))
        if key not in suns:
            suns[key] = pv.irradiance(weather, *key)
        return suns[key]

    for d in system.of(DistributionNetwork):
        p = load * d.p_peak_mw * pick(demand_shape("mixed", round(d.load_factor, 3), year, seed), first, hours)
        if d.pv_mw:
            lat, lon = (d.location.lat, d.location.lon) if d.location else (52.5, -1.5)
            pos, irr = sunshine(lat, lon)
            roof = SolarFarm(id="r", name="Roofs", bus=d.bus, p_ac_mw=1, p_dc_mw=1.1)
            y = pv.output_per_unit(roof, weather, lat, lon, pos=pos, irr=irr, gcr=0.01, wind_ms=1.2)["ac"]
            p = p - d.pv_mw * (pick(y, first, hours) if solar is None else np.full(hours, solar))
        out.demand[d.id] = p
    for number, w in enumerate(system.of(WindFarm)):
        if wind is not None:
            pu = np.full(hours, wind)
        else:
            v = pick(wind_speed(weather, w.mean_wind_ms, w.weibull_k, number + 1), first, hours)
            if calm_from is not None:
                v = wt.lull(v, calm_from, calm_hours)
            pu = wt.output_per_unit(w, v)
        out.wind[w.id] = np.minimum(pu, (w.export_limit_mw or w.p_max_mw) / w.p_max_mw)
    for f in system.of(SolarFarm):
        if solar is not None:
            pu = np.full(hours, solar)
        else:
            lat, lon = (f.location.lat, f.location.lon) if f.location else (52.5, -1.5)
            pos, irr = sunshine(lat, lon)
            pu = pick(pv.output_per_unit(f, weather, lat, lon, pos=pos, irr=irr)["ac"], first, hours)
        out.solar[f.id] = np.minimum(pu, (f.export_limit_mw or f.p_ac_mw) / f.p_ac_mw)
    for x in system.of(ExternalGrid):
        out.price[x.id] = prices(x.price_gbp_per_mwh, t0, hours, seed)
    for n, h in enumerate(system.of(HvdcLink)):
        if h.bus_to is None:
            out.price[h.id] = prices(h.market_price_gbp_per_mwh, t0, hours, seed + 40 + n)
    return out
