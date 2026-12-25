"""Operation of a microgrid: least-cost schedule, behaviour after separation from the grid, and restart from black."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from genii_energy.engines.lp import Programme

SHED = 3000.0
SHED_CRITICAL = 20000.0


@dataclass(frozen=True)
class Unit:
    """A source that can be scheduled."""

    key: str
    label: str
    p_mw: float
    cost: float
    """GBP for each MWh of electricity, with fuel, carbon and wear, less the value of heat."""
    fuel_kg_or_mwh: float = 0.0
    emission_t: float = 0.0
    step_percent: float = 40.0
    """Largest block of load it accepts at once, share of rating."""
    start_min: float = 2.0
    inertia_s: float = 1.5
    synchronous: bool = True


@dataclass
class Plant:
    demand: np.ndarray
    """MW by hour, without the chargers."""
    critical: float
    """Share of demand that must stay on."""
    sun: np.ndarray
    wind: np.ndarray
    units: list[Unit]
    p_bat: float = 0.0
    e_bat: float = 0.0
    eta: float = 0.94
    soc_min: float = 0.08
    soc_max: float = 0.95
    wear: float = 9.0
    grid_in: float = 0.0
    grid_out: float = 0.0
    ev: np.ndarray | None = None
    """MW by hour that chargers would take without control. It can move within the day."""
    response: float = 0.0
    """Share of demand that can move by a few hours."""
    ids: dict[str, str] = field(default_factory=dict)


@dataclass
class Schedule:
    ok: bool
    message: str
    flows: dict[str, np.ndarray]
    cost: float = 0.0

    def __getitem__(self, key: str) -> np.ndarray:
        return self.flows[key]


def operate(p: Plant, buy: np.ndarray, sell: np.ndarray, *, first: int = 0, hours: int | None = None, soc0: float | None = None, keep_mwh: float = 0.0, island: np.ndarray | None = None) -> Schedule:
    """Cheapest hourly schedule. `island` marks hours without the grid. `keep_mwh` stays in the battery for a separation."""
    n = hours or len(p.demand)
    w = slice(first, first + n)
    load, sun, wind = p.demand[w], p.sun[w], p.wind[w]
    ev = p.ev[w] if p.ev is not None else np.zeros(n)
    on = np.ones(n) if island is None else 1.0 - island
    m = Programme()
    imp = m.var("import", n, hi=p.grid_in * on, cost=buy)
    exp = m.var("export", n, hi=p.grid_out * on, cost=-sell)
    pv = m.var("solar", n, hi=sun)
    wd = m.var("wind", n, hi=wind)
    gens = [m.var(u.key, n, hi=u.p_mw, cost=u.cost) for u in p.units]
    c = m.var("charge", n, hi=p.p_bat, cost=0.01)
    d = m.var("discharge", n, hi=p.p_bat, cost=p.wear)
    low = np.minimum(p.soc_min * p.e_bat + keep_mwh / p.eta * on, p.soc_max * p.e_bat)
    if soc0 is not None:
        low = np.minimum(low, soc0)
    s = m.var("soc", n, lo=low, hi=p.soc_max * p.e_bat)
    shed = m.var("shed", n, hi=(1 - p.critical) * load, cost=SHED)
    dark = m.var("shed_critical", n, hi=p.critical * load, cost=SHED_CRITICAL)
    down = m.var("response_down", n, hi=p.response * load, cost=2.0)
    up = m.var("response_up", n, hi=p.response * load)
    car = m.var("ev", n, hi=(ev.max() * 1.6 if ev.any() else 0.0))
    late = m.var("ev_missed", n, hi=ev, cost=SHED / 2)
    m.add([(imp, 1), (exp, -1), (pv, 1), (wd, 1), *[(g, 1) for g in gens], (d, 1), (c, -1), (shed, 1), (dark, 1), (down, 1), (up, -1), (car, -1)], load, load, "balance")
    if n > 1:
        m.add([(s[1:], 1), (s[:-1], -1), (c[1:], -p.eta), (d[1:], 1 / p.eta)], 0, 0)
    if soc0 is None:
        m.add([(s[:1], 1), (s[-1:], -1), (c[:1], -p.eta), (d[:1], 1 / p.eta)], 0, 0)
    else:
        m.add([(s[:1], 1), (c[:1], -p.eta), (d[:1], 1 / p.eta)], soc0, soc0)
    for a in range(0, n, 24):  # Moved demand and charging return within the day.
        day = np.arange(a, min(a + 24, n))
        m.add([(down[day][None, :], 1), (up[day][None, :], -1)], 0, 0)
        m.add([(car[day][None, :], 1), (late[day][None, :], 1)], ev[day].sum(), ev[day].sum())
    r = m.solve()
    if not r.ok:
        return Schedule(False, r.message, {})
    flows = {k: np.where(np.abs(r.x[v]) < 1e-9, 0.0, r.x[v]) for k, v in m.blocks.items()}
    flows["available"] = sun + wind
    flows["load"] = load
    flows["price"] = r.duals["balance"]
    return Schedule(True, r.message, flows, r.objective)


def balance_error(p: Plant, s: Schedule) -> float:
    f = s.flows
    supply = f["import"] - f["export"] + f["solar"] + f["wind"] + sum((f[u.key] for u in p.units), np.zeros(len(f["load"]))) + f["discharge"] - f["charge"]
    used = f["load"] - f["shed"] - f["shed_critical"] - f["response_down"] + f["response_up"] + f["ev"]
    return float(np.abs(supply - used).max())


def survival(p: Plant, stored_mwh: float, longest: int = 72) -> np.ndarray:
    """Hours that the critical load stays on after losing the grid at each hour, with `stored_mwh` deliverable at the start."""
    n = len(p.demand)
    firm = sum(u.p_mw for u in p.units)
    room = (p.soc_max - p.soc_min) * p.e_bat * p.eta
    e = np.full(n, min(stored_mwh, room))
    alive = np.ones(n, bool)
    hours = np.zeros(n)
    at = np.arange(n)
    for k in range(longest):
        j = (at + k) % n
        need = p.critical * p.demand[j] - p.sun[j] - p.wind[j]
        short = np.maximum(need - firm, 0)
        ok = (short <= p.p_bat + 1e-9) & (short <= e + 1e-9)
        alive &= ok
        hours[alive] += 1
        spare = np.maximum(-(need - firm), 0)
        e = np.where(short > 0, e - short, np.minimum(e + np.minimum(spare, p.p_bat) * p.eta**2, room))
    return hours


def black_start(p: Plant, hour: int, soc: float, blocks: int = 8, resync_min: int | None = 90) -> dict:
    """Restart minute by minute: the battery or an engine forms the voltage, then blocks of load, critical ones first.

    A block draws half as much again when it returns and falls back with a time constant of 15 minutes (cold load pick-up).
    """
    load = float(p.demand[hour])
    sizes = [("critical", p.critical * load / max(1, round(blocks * p.critical))) for _ in range(max(1, round(blocks * p.critical)))]
    rest = blocks - len(sizes)
    sizes += [("other", (1 - p.critical) * load / rest) for _ in range(max(rest, 0))]
    minutes = 180
    form = "battery" if p.p_bat > 0 else next((u.key for u in p.units if u.synchronous), None)
    log: list[dict] = []
    if form is None:
        return {"ok": False, "log": [{"minute": 0, "event": "No source can form the voltage: a battery with a grid-forming inverter or a synchronous engine is needed"}], "restored": np.zeros(minutes), "critical_min": None, "full_min": None, "soc": np.zeros(minutes), "supply": {}}
    log.append({"minute": 0, "event": f"The {'battery' if form == 'battery' else 'engine'} forms the voltage on the dead network"})
    e = soc
    restored = np.zeros(minutes)
    level = np.zeros(minutes)
    supply = {k: np.zeros(minutes) for k in ["battery", "sun_wind", "grid", *[u.key for u in p.units]]}
    connected: list[tuple[int, float, str]] = []
    running: dict[str, bool] = {}
    renewable_from = 8
    k = 0
    critical_min = full_min = None
    for t in range(minutes):
        for u in p.units:
            if u.key not in running and t >= u.start_min + (0 if u.key == form else 3):
                running[u.key] = True
                log.append({"minute": t, "event": f"{u.label} runs and synchronises"})
        grid = resync_min is not None and t >= resync_min
        if grid and t == resync_min:
            log.append({"minute": t, "event": "The grid is back: the microgrid synchronises and closes the connection"})
        if t == renewable_from and (p.sun[hour] + p.wind[hour]) > 0.01:
            log.append({"minute": t, "event": "Voltage has been steady for five minutes: solar and wind inverters connect"})
        res = float(p.sun[hour] + p.wind[hour]) if t >= renewable_from else 0.0
        firm = sum(u.p_mw for u in p.units if running.get(u.key))
        battery = p.p_bat if e > p.soc_min * p.e_bat + 1e-9 else 0.0
        grid_mw = p.grid_in if grid else 0.0
        now = sum(size * (1 + 0.5 * np.exp(-(t - at) / 15)) for at, size, _ in connected)
        if t >= 2 and k < len(sizes) and t % 3 == 0:
            kind, size = sizes[k]
            step = (0.8 * p.p_bat if battery else 0.0) + sum(u.step_percent / 100 * u.p_mw for u in p.units if running.get(u.key)) + grid_mw
            enough = firm + battery + grid_mw + 0.7 * res >= now + 1.5 * size
            # Energy for half an hour with the sources that run.
            held = max(e - p.soc_min * p.e_bat, 0) * p.eta >= max(now + size - firm - 0.7 * res - grid_mw, 0) * 0.5
            if 1.5 * size <= step + 1e-9 and enough and held:
                connected.append((t, size, kind))
                k += 1
                now += 1.5 * size
                log.append({"minute": t, "event": f"Block {k} of {len(sizes)} ({kind}, {size:.2f} MW) is connected"})
        used = min(res, now)
        left = now - used
        for u in p.units:
            if running.get(u.key):
                x = min(u.p_mw, left)
                supply[u.key][t] = x
                left -= x
        g = min(grid_mw, left)
        left -= g
        b = min(battery, left)
        left -= b
        if b == 0 and p.p_bat:  # Spare sun and wind go into the battery.
            b = -min(res - used, p.p_bat, max(p.soc_max * p.e_bat - e, 0) * 60)
        e += (-b / p.eta if b > 0 else -b * p.eta) / 60
        if left > 1e-6 and connected:  # Short: drop the last block again.
            _, size, kind = connected.pop()
            k -= 1
            log.append({"minute": t, "event": f"Too little supply: block of {size:.2f} MW is dropped"})
        supply["sun_wind"][t], supply["battery"][t], supply["grid"][t] = used, b, g
        restored[t], level[t] = sum(s for _, s, _ in connected), e
        if critical_min is None and sum(1 for *_, kind in connected if kind == "critical") == sum(1 for kind, _ in sizes if kind == "critical"):
            critical_min = t
            log.append({"minute": t, "event": "All critical load is on"})
        if full_min is None and k == len(sizes):
            full_min = t
            log.append({"minute": t, "event": "All load is on"})
    return {"ok": critical_min is not None, "log": log, "restored": restored, "critical_min": critical_min, "full_min": full_min, "soc": level, "supply": supply, "load": load}
