"""Hourly prices of a whole year from the merit order of a national fleet. Synthetic, of British size."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from genii_energy import catalogue as cat
from genii_energy.engines.profiles import demand_shape, year_weather
from genii_energy.engines.renewables import wind as wt
from genii_energy.engines.renewables.weather import wind_speed

YEAR = 8760


@dataclass(frozen=True)
class Fleet:
    """Installed capacity in MW. Round figures of British size for 2030, not a forecast."""

    peak_demand: float = 50000
    nuclear: float = 4500
    wind_offshore: float = 28000
    wind_onshore: float = 18000
    solar: float = 28000
    biomass: float = 3200
    hydro: float = 1900
    ccgt: float = 27000
    ocgt: float = 4000
    interconnector: float = 9800
    pumped_mw: float = 2800
    pumped_mwh: float = 24000
    battery_mw: float = 12000
    battery_mwh: float = 24000
    gas_price: float = 33.0
    carbon_price: float = 60.0
    import_price: float = 78.0
    seed: int = 1
    year: int = 2030


@dataclass
class Market:
    price: np.ndarray
    demand: np.ndarray
    wind: np.ndarray
    solar: np.ndarray
    gas: np.ndarray
    storage: np.ndarray
    interconnector: np.ndarray
    curtailed: np.ndarray
    short: np.ndarray
    emissions_t: float
    marginal: np.ndarray
    """Index of the source that sets the price."""
    index: object

    def capture(self, output: np.ndarray) -> float:
        total = output.sum()
        return float((self.price * output).sum() / total) if total > 0 else float("nan")


def shift(residual: np.ndarray, power: float, energy: float, efficiency: float) -> np.ndarray:
    """Storage output that flattens the residual demand day by day: charge the valley, serve the peak."""
    if power <= 0 or energy <= 0:
        return np.zeros_like(residual)
    r = residual.reshape(-1, 24)

    def discharge(level: np.ndarray) -> np.ndarray:
        return np.clip(r - level[:, None], 0, power)

    def charge(level: np.ndarray) -> np.ndarray:
        return np.clip(level[:, None] - r, 0, power)

    lo, hi = r.min(axis=1), r.max(axis=1)
    a, b = lo.copy(), hi.copy()  # Level above which it discharges
    for _ in range(40):
        mid = (a + b) / 2
        big = discharge(mid).sum(axis=1) > energy
        a, b = np.where(big, mid, a), np.where(big, b, mid)
    top = b
    c, d = lo.copy(), top.copy()  # Level below which it charges
    need = discharge(top).sum(axis=1) / efficiency
    for _ in range(40):
        mid = (c + d) / 2
        small = charge(mid).sum(axis=1) < need
        c, d = np.where(small, mid, c), np.where(small, d, mid)
    bottom = np.minimum(d, top * efficiency + (1 - efficiency) * lo)
    got = charge(bottom).sum(axis=1)
    give = discharge(top)
    factor = np.minimum(1.0, got * efficiency / np.maximum(give.sum(axis=1), 1e-9))
    return (give * factor[:, None] - charge(bottom)).reshape(-1)


def simulate(f: Fleet) -> Market:
    weather = year_weather(f.year, f.seed)
    demand = f.peak_demand * demand_shape("mixed", 0.62, f.year, f.seed)
    cap = {}
    for key, mean, offshore, turbine, size, n in (("off", 9.0, True, "offshore_10", 60, 1), ("on", 6.4, False, "onshore_3", 10, 2)):
        curve, _ = wt.farm_curve(turbine, size, 8.0 if offshore else 6.0, offshore)
        # Several regions smooth the national output. Mean winds are set so that the yield is close to the British fleet's.
        cap[key] = np.mean([np.interp(wind_speed(weather, mean, 2.1, 10 * n + k, correlation=0.75), wt.SPEEDS, curve) for k in range(4)], axis=0) / cat.TURBINES[turbine].rated_mw * 0.90
    from genii_energy.engines.renewables import solar as pv
    from genii_energy.model.components import SolarFarm

    sun = pv.output_per_unit(SolarFarm(id="s", name="s", bus="b", p_ac_mw=1, p_dc_mw=1.2), weather, 52.3, -1.0)["ac"]
    wind, solar = f.wind_offshore * cap["off"] + f.wind_onshore * cap["on"], f.solar * sun
    season = 1 + 0.35 * np.cos(2 * np.pi * (weather.index.dayofyear.to_numpy() - 15) / 365)
    must = f.nuclear * 0.88 + f.hydro * 0.38 * season
    gas = cat.EMISSION_FACTORS["natural_gas"].value
    cost_gas = lambda eff, var: (f.gas_price + f.carbon_price * gas) / eff + var  # noqa: E731
    # Interconnectors follow the price of the neighbours, which share part of the weather.
    neighbour = f.import_price * (1 + 0.28 * (demand / demand.mean() - 1) * 1.6 - 0.22 * (cap["off"] - cap["off"].mean()) / cap["off"].std() * 0.5 - 0.25 * sun / max(sun.max(), 1e-9))
    residual = demand - wind - solar - must
    store = shift(residual, f.pumped_mw, f.pumped_mwh, 0.76)
    store = store + shift(residual - store, f.battery_mw, f.battery_mwh, 0.87)
    net = residual - store
    export = np.full(YEAR, f.interconnector * 0.75)
    blocks: list[tuple[str, np.ndarray, np.ndarray]] = []
    flat = np.ones(YEAR)
    blocks.append(("biomass", flat * f.biomass * 0.85, flat * (cat.FUELS["biomass"].price_gbp_per_mwh / 0.36 + 8 - 30)))
    for k, eff in enumerate((0.58, 0.55, 0.52, 0.49, 0.45)):
        blocks.append((f"ccgt{k}", flat * f.ccgt * 0.9 / 5, flat * cost_gas(eff, 3 + 1.2 * k)))
    for k, eff in enumerate((0.39, 0.35)):
        blocks.append((f"ocgt{k}", flat * f.ocgt * 0.92 / 2, flat * cost_gas(eff, 12 + 10 * k)))
    for part in (0.93, 1.0, 1.1):
        blocks.append((f"import{part}", flat * f.interconnector * 0.9 / 3, neighbour * part))
    names = [b[0] for b in blocks]
    size, cost = np.array([b[1] for b in blocks]), np.array([b[2] for b in blocks])
    # Exports add demand whenever the domestic price is below the neighbours' price.
    order = np.argsort(cost, axis=0)
    cum = np.cumsum(np.take_along_axis(size, order, 0), axis=0)
    sorted_cost = np.take_along_axis(cost, order, 0)
    hours = np.arange(YEAR)

    def price_at(need: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        pos = (cum < need[None, :]).sum(axis=0)
        full = pos >= len(blocks)
        pos_ok = np.minimum(pos, len(blocks) - 1)
        p = sorted_cost[pos_ok, hours]
        before = np.where(pos_ok > 0, cum[np.maximum(pos_ok - 1, 0), hours], 0.0)
        # Within a tranche the cost rises towards the next one.
        nxt = np.where(pos_ok + 1 < len(blocks), sorted_cost[np.minimum(pos_ok + 1, len(blocks) - 1), hours], p * 1.3)
        share = np.clip((need - before) / np.maximum(cum[pos_ok, hours] - before, 1e-9), 0, 1)
        p = p + 0.6 * share * (nxt - p)
        # Scarcity: the price climbs as the last capacity is used.
        used = need / np.maximum(cum[-1], 1)
        p = p + 1500 * np.maximum(used - 0.93, 0) ** 2 * 30
        p = np.where(full, 6000.0, np.minimum(p, 6000.0))
        return np.where(need <= 0, np.maximum(-60.0, 8 + need / max(f.peak_demand, 1) * 260), p), pos_ok

    p0, _ = price_at(net)
    sell = np.where(p0 < 0.93 * neighbour, np.minimum(export, np.where(net < 0, -net + 0.3 * export, 0.6 * export)), 0.0)
    need = net + sell
    price, pos = price_at(need)
    used = np.clip(need[None, :] - (cum - np.take_along_axis(size, order, 0)), 0, np.take_along_axis(size, order, 0))
    by = np.zeros((len(blocks), YEAR))
    np.put_along_axis(by, order, used, axis=0)
    gas_out = sum(by[i] for i, n in enumerate(names) if n.startswith(("ccgt", "ocgt")))
    effs = {**{f"ccgt{k}": e for k, e in enumerate((0.58, 0.55, 0.52, 0.49, 0.45))}, **{f"ocgt{k}": e for k, e in enumerate((0.39, 0.35))}}
    emissions = sum(float(by[i].sum()) / effs[n] * gas for i, n in enumerate(names) if n in effs)
    imports = sum(by[i] for i, n in enumerate(names) if n.startswith("import")) - sell
    curtailed = np.maximum(-need, 0)
    short = np.maximum(need - cum[-1], 0)
    return Market(price, demand, wind, solar, gas_out, store, imports, curtailed, short, emissions, order[pos, hours], weather.index)
