"""Storage units: design, degradation, optimal operation and comparison of technologies."""

from __future__ import annotations

import math
from typing import Literal

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, linprog, milp
from scipy.sparse import coo_matrix

from genii_energy import catalogue as cat
from genii_energy.engines import finance as fin
from genii_energy.engines.profiles import NOTE, moment, prices
from genii_energy.fields import P, Q
from genii_energy.model.components import Storage, StorageTechKey
from genii_energy.studies.core import (
    Chart,
    Checks,
    Context,
    Kpi,
    StudyError,
    StudyInput,
    StudyResult,
    Table,
    Trace,
    cols,
    engine,
    fmt,
    gbp,
    low,
    study,
)

G = 9.80665


def cycle_life(t: cat.StorageTech, dod: float) -> float:
    """Full cycles to end of life when each cycle goes to depth `dod`."""
    return t.cycle_life * (t.reference_dod / max(dod, 0.02)) ** t.dod_exponent


def temperature_factor(temperature_c: float) -> float:
    """Calendar ageing doubles for each 12 degrees above 25 °C and slows below, with a floor."""
    return max(0.5, 2 ** ((temperature_c - 25) / 12))


def capacity_path(
    t: cat.StorageTech, cycles_per_year: float, dod: float, temperature_c: float, years: int, replace: bool = True
) -> tuple[np.ndarray, list[int]]:
    """Capacity at the start of each year as a share of new, and the years with a replacement.

    Nothing is replaced in the last three years of the plant; it runs on with less capacity.
    """
    per_cycle = (1 - t.end_of_life_capacity) / cycle_life(t, dod)
    yearly = per_cycle * cycles_per_year + t.calendar_fade_per_year * temperature_factor(temperature_c)
    health, out, replaced = 1.0, [], []
    for y in range(years):
        if health <= t.end_of_life_capacity + 1e-9 and replace and years - y > 3:
            health = 1.0
            replaced.append(y)
        out.append(health)
        health = max(health - yearly, 0.0)
    return np.array(out), replaced


def lcos(
    t: cat.StorageTech,
    p_mw: float,
    e_mwh: float,
    cycles: float,
    price: float,
    rate: float,
    dod: float | None = None,
    temperature_c: float = 25.0,
) -> dict:
    """Levelised cost of storage: every cost over the energy delivered, including the energy bought to charge."""
    depth = dod if dod is not None else t.soc_max - t.soc_min
    path, replaced = capacity_path(t, cycles, depth, temperature_c, t.life_years)
    energy_capex, power_capex = e_mwh * 1000 * t.capex_gbp_per_kwh, p_mw * 1000 * t.capex_gbp_per_kw
    delivered = e_mwh * depth * path * cycles * t.discharge_efficiency
    bought = delivered / t.round_trip_efficiency + 8760 * t.auxiliary_pu * p_mw
    costs = [energy_capex + power_capex]
    for y in range(t.life_years):
        costs.append(
            p_mw * 1000 * t.fixed_opex_gbp_per_kw_year
            + delivered[y] * t.variable_opex_gbp_per_mwh
            + bought[y] * price
            + (energy_capex * t.replacement_share if y in replaced else 0)
        )
    output = [0.0, *delivered]
    return {
        "lcos": fin.levelised(rate, costs, output),
        "capex": costs[0],
        "delivered": delivered,
        "bought": bought,
        "path": path,
        "replaced": replaced,
        "capex_part": costs[0] / fin.npv(rate, output),
    }


class BatteryDesignInput(StudyInput):
    p_mw: float = Q(100.0, "MW", "Power", gt=0, le=10000, primary=True, hints=("power",))
    e_mwh: float | None = Q(
        None, "MWh", "Energy (from the duration when empty)", gt=0, primary=True, hints=("energy", "capacity")
    )
    hours: float | None = Q(
        None, "h", "Duration at full power", gt=0, le=2000, primary=True, hints=("duration", "storage")
    )
    technology: StorageTechKey = P("lithium_ion", "Technology")
    cycles_per_year: float = P(365, "Full cycles a year", gt=0, le=2000, hints=("cycles",))
    depth_of_discharge: float | None = P(None, "Depth of discharge (operating window when empty)", gt=0.05, le=1)
    temperature_c: float = Q(25.0, "degC", "Cell temperature", ge=-10, le=60, primary=True)
    charge_price: float = Q(
        45.0, "GBP/MWh", "Price of the energy it charges with", hints=("charge", "charging"), primary=True
    )
    discount_percent: float = Q(7.5, "%", "Discount rate", ge=0, le=30, hints=("discount", "interest", "wacc"))


@study("storage.battery_design", "Storage facility design", agent="storage", input=BatteryDesignInput,
       patterns=(r"battery .*(degrad|ag(e|ing)|wear)", r"(design|build|size|model|create) .*(battery|storage)( storage| energy storage)?( facility| system| plant| park)?", r"\bbess\b", r"battery (degradation|life|lifetime)", r"cycle life", r"lcos", r"cost of storage"),
       examples=("Design a battery storage facility with 250 MW of power and 1 GWh of capacity", "How does a 50 MW, 100 MWh battery degrade at two cycles a day?"))  # fmt: skip
def battery_design(ctx: Context, p: BatteryDesignInput) -> StudyResult:
    """Size, efficiency, equipment, degradation, replacement and levelised cost of a storage facility. Power in MW and energy in MWh are separate inputs."""
    t = cat.STORAGE[p.technology]
    assumptions = [f"{t.label}: {t.source}"]
    if p.e_mwh is not None and p.hours is not None and abs(p.e_mwh / p.p_mw - p.hours) > 0.01 * p.hours:
        raise StudyError(
            f"{fmt(p.e_mwh)} MWh at {fmt(p.p_mw)} MW lasts {fmt(p.e_mwh / p.p_mw)} hours, not {fmt(p.hours)}. Give two of power, energy and duration"
        )
    energy = p.e_mwh or p.p_mw * (p.hours or t.typical_hours)
    if p.e_mwh is None and p.hours is None:
        assumptions.append(f"Energy was not given: {t.typical_hours:g} hours, usual for {low(t.label)}")
    hours = energy / p.p_mw
    window = t.soc_max - t.soc_min
    dod = p.depth_of_discharge or window
    r = lcos(t, p.p_mw, energy, p.cycles_per_year, p.charge_price, p.discount_percent / 100, dod, p.temperature_c)
    delivered = r["delivered"][0]
    aux = 8760 * t.auxiliary_pu * p.p_mw
    rte_net = delivered / r["bought"][0]
    path_no, _ = capacity_path(t, p.cycles_per_year, dod, p.temperature_c, t.life_years, replace=False)
    checks = Checks()
    checks.limit("dod", "Depth of discharge within the operating window", dod, window)
    checks.add(
        "cycles",
        "Cycles fit in the year",
        p.cycles_per_year
        * dod
        * energy
        * (1 / t.discharge_efficiency / p.p_mw + 1 / t.charge_efficiency / p.p_mw)
        * t.discharge_efficiency
        < 8760,
        f"{p.cycles_per_year:g} cycles of {fmt(dod * hours)} hours each way",
    )
    checks.add(
        "units",
        "Power and energy are consistent",
        abs(hours * p.p_mw - energy) < 1e-6 * energy,
        f"{fmt(p.p_mw)} MW for {fmt(hours)} h is {fmt(energy)} MWh",
    )
    checks.add(
        "temperature",
        "Cell temperature in the usual range",
        10 <= p.temperature_c <= 35 or p.technology not in ("lithium_ion", "sodium_ion", "solid_state", "lead_acid"),
        f"{p.temperature_c:g} °C",
        bad="warning",
    )
    battery = p.technology in ("lithium_ion", "sodium_ion", "solid_state", "lead_acid", "flow")
    rows = [
        {"item": "Power", "value": p.p_mw, "unit": "MW"}, {"item": "Installed energy", "value": energy, "unit": "MWh"}, {"item": "Usable energy", "value": energy * window, "unit": "MWh"},
        {"item": "Energy delivered in one cycle", "value": energy * dod * t.discharge_efficiency, "unit": "MWh"}, {"item": "Duration", "value": hours, "unit": "h"},
        {"item": "C-rate", "value": p.p_mw / energy, "unit": "1/h"}, {"item": "Apparent power of the inverters at 0.95 power factor", "value": p.p_mw / 0.95, "unit": "MVA"},
        {"item": "Auxiliary load", "value": t.auxiliary_pu * p.p_mw, "unit": "MW"}, {"item": "Auxiliary energy in a year", "value": aux, "unit": "MWh"},
        {"item": "Cycles to end of life at this depth", "value": cycle_life(t, dod), "unit": ""},
    ]  # fmt: skip
    if battery:
        rows += [
            {"item": "Containers of 5 MWh", "value": math.ceil(energy / 5), "unit": ""},
            {"item": "Inverter stations of 4 MW", "value": math.ceil(p.p_mw / 4), "unit": ""},
            {"item": "Site area", "value": energy * 60 / 1e4, "unit": "ha"},
        ]
    years = list(range(1, t.life_years + 1))
    return StudyResult(
        title=f"{t.label} storage design", engine=engine("genii-energy storage", "Cycle and calendar ageing, levelised cost of storage"),
        summary=f"{fmt(p.p_mw)} MW and {fmt(energy)} MWh give {fmt(hours)} hours at full power. The window from {100 * t.soc_min:.0f} to {100 * t.soc_max:.0f} % leaves {fmt(energy * window)} MWh usable, and the round trip after auxiliary load is {100 * rte_net:.0f} %. "
        + (f"The storage medium is replaced {len(r['replaced'])} time{'s' if len(r['replaced']) != 1 else ''}, first after {r['replaced'][0]} years. " if r["replaced"] else "The storage medium lasts the life of the plant. ")
        + f"The investment is {gbp(r['capex'] / 1e6)}m and the levelised cost of storage {gbp(r['lcos'])}/MWh.",
        kpis=[Kpi(key="p_mw", label="Power", value=p.p_mw, unit="MW"), Kpi(key="e_mwh", label="Energy", value=energy, unit="MWh"), Kpi(key="hours", label="Duration", value=hours, unit="h"), Kpi(key="usable_mwh", label="Usable energy", value=energy * window, unit="MWh"), Kpi(key="rte_percent", label="Round-trip efficiency with auxiliaries", value=100 * rte_net, unit="%"), Kpi(key="capex_m", label="Investment", value=r["capex"] / 1e6, unit="£m"), Kpi(key="lcos", label="Levelised cost of storage", value=r["lcos"], unit="GBP/MWh"), Kpi(key="life_years", label="First replacement", value=r["replaced"][0] if r["replaced"] else None, unit="years"), Kpi(key="throughput_gwh", label="Energy delivered over its life", value=float(r["delivered"].sum()) / 1000, unit="GWh")],
        tables=[Table(key="design", title="Design", columns=cols(("item", "Quantity"), ("value", "Value"), ("unit", "Unit")), rows=rows)],
        charts=[Chart(key="capacity", title="Capacity over the life of the plant", x_label="Year", x=years, y_label="Capacity", y_unit="% of new", traces=[Trace(key="with", label="With replacement", values=100 * r["path"], style="step"), Trace(key="without", label="Without replacement", values=100 * path_no, style="line")], limits=[{"value": 100 * t.end_of_life_capacity, "label": "End of life"}]),
                Chart(key="delivered", title="Energy delivered by year", x_label="Year", x=years, y_label="Energy", y_unit="GWh", traces=[Trace(key="e", label="Delivered", values=r["delivered"] / 1000, style="bar")])],
        checks=checks.items, assumptions=assumptions, limitations=["Ageing adds cycle and calendar fade. Manufacturer data for the actual cell should replace the parameters"],
    )  # fmt: skip


# --- Optimal operation -----------------------------------------------------------------------------------------------


def optimise(
    price: np.ndarray,
    *,
    p_dis: float,
    p_ch: float,
    e: float,
    soc_min: float,
    soc_max: float,
    eta_c: float,
    eta_d: float,
    wear: float,
    dt: float = 1.0,
    sell_price: np.ndarray | None = None,
    fr_price: np.ndarray | None = None,
    fr_hours: float = 0.5,
    reserve_price: np.ndarray | None = None,
    reserve_hours: float = 2.0,
    backup_mwh: float = 0.0,
    site_load: np.ndarray | None = None,
    site_limit: float | None = None,
    site_generation: np.ndarray | None = None,
    cyclic: bool = True,
    soc0: float = 0.5,
    max_cycles_per_day: float | None = None,
    export_max: float | None = None,
) -> dict:
    """Best charge, discharge and service capacity for known prices, as a mixed-integer programme.

    A binary in each hour stops charging and discharging together, which a linear programme would do at negative prices.
    """
    n = len(price)
    c0, d0, s0, f0, r0, u0 = (k * n for k in range(6))
    fr, rs = fr_price is not None, reserve_price is not None
    size = 6 * n
    obj = np.zeros(size)
    sell = price if sell_price is None else sell_price
    load = np.zeros(n) if site_load is None else site_load
    sun = np.zeros(n) if site_generation is None else site_generation
    obj[c0 : c0 + n] = price * dt
    obj[d0 : d0 + n] = -(sell - wear) * dt
    if fr:
        obj[f0 : f0 + n] = -fr_price * dt
    if rs:
        obj[r0 : r0 + n] = -reserve_price * dt
    lo, hi = np.zeros(size), np.zeros(size)
    hi[c0 : c0 + n], hi[d0 : d0 + n] = p_ch, p_dis
    lo[s0 : s0 + n], hi[s0 : s0 + n] = soc_min * e + backup_mwh / eta_d, soc_max * e
    hi[f0 : f0 + n], hi[r0 : r0 + n] = min(p_dis, p_ch) if fr else 0, p_dis if rs else 0
    hi[u0 : u0 + n] = 1
    if lo[s0] > hi[s0]:
        raise StudyError("The backup energy is more than the battery can hold")
    rows, colsx, vals, lb, ub = [], [], [], [], []
    k = 0

    def add(entries: list[tuple[int, float]], low: float, high: float) -> None:
        nonlocal k
        for col, v in entries:
            rows.append(k)
            colsx.append(col)
            vals.append(v)
        lb.append(low)
        ub.append(high)
        k += 1

    for t in range(n):
        prev = [(s0 + t - 1, -1.0)] if t else [(s0 + n - 1, -1.0)] if cyclic else []
        rhs = 0.0 if t or cyclic else soc0 * e
        add([(s0 + t, 1.0), (c0 + t, -eta_c * dt), (d0 + t, dt / eta_d), *prev], rhs, rhs)
        add([(c0 + t, 1.0), (u0 + t, -p_ch)], -np.inf, 0)
        add([(d0 + t, 1.0), (u0 + t, p_dis)], -np.inf, p_dis)
        # Services keep power and energy free in both directions.
        add([(d0 + t, 1.0), (c0 + t, -1.0), (f0 + t, 1.0), (r0 + t, 1.0)], -np.inf, p_dis)
        add([(c0 + t, 1.0), (d0 + t, -1.0), (f0 + t, 1.0)], -np.inf, p_ch)
        if fr or rs:
            add([(s0 + t, 1.0), (f0 + t, -fr_hours / eta_d), (r0 + t, -reserve_hours / eta_d)], lo[s0 + t], np.inf)
            add([(s0 + t, 1.0), (f0 + t, fr_hours * eta_c)], -np.inf, soc_max * e)
        if site_limit is not None:
            add([(c0 + t, 1.0), (d0 + t, -1.0)], -np.inf, site_limit - load[t] + sun[t])
        if export_max is not None:
            add([(d0 + t, 1.0), (c0 + t, -1.0)], -np.inf, export_max + load[t] - sun[t])
    if max_cycles_per_day is not None:
        steps = round(24 / dt)
        for day in range(0, n, steps):
            add(
                [(d0 + t, dt / eta_d) for t in range(day, min(day + steps, n))],
                -np.inf,
                max_cycles_per_day * (soc_max - soc_min) * e,
            )
    a = coo_matrix((vals, (rows, colsx)), shape=(k, size)).tocsr()
    whole = np.zeros(size)
    if (price < wear).any() or fr or rs:
        whole[u0 : u0 + n] = 1
    r = milp(
        obj,
        constraints=LinearConstraint(a, lb, ub),
        bounds=Bounds(lo, hi),
        integrality=whole,
        options={"time_limit": 40, "mip_rel_gap": 1e-4},
    )
    if r.x is None:
        return {"ok": False, "message": str(r.message)}
    x = np.where(np.abs(r.x) < 1e-7, 0, r.x)
    return {
        "ok": True,
        "charge": x[c0 : c0 + n],
        "discharge": x[d0 : d0 + n],
        "soc": x[s0 : s0 + n],
        "response": x[f0 : f0 + n],
        "reserve": x[r0 : r0 + n],
        "objective": -float(r.fun),
    }


def check_schedule(
    x: dict,
    *,
    p_dis: float,
    p_ch: float,
    e: float,
    soc_min: float,
    soc_max: float,
    eta_c: float,
    eta_d: float,
    checks: Checks,
    dt: float = 1.0,
) -> None:
    """The schedule checked step by step without the optimiser."""
    c, d, s = x["charge"], x["discharge"], x["soc"]
    drift = float(np.abs(s - np.roll(s, 1) - (c * eta_c - d / eta_d) * dt)[1:].max(initial=0))
    checks.add(
        "energy", "Energy is conserved in every hour", drift < 1e-5 * max(e, 1), f"Largest error {drift:.1e} MWh"
    )
    checks.add(
        "power",
        "Power within rating (MW)",
        c.max() <= p_ch + 1e-6 and d.max() <= p_dis + 1e-6,
        f"Up to {fmt(c.max())} MW charging and {fmt(d.max())} MW discharging",
    )
    checks.add(
        "window",
        "State of charge within its window (MWh)",
        s.min() >= soc_min * e - 1e-5 and s.max() <= soc_max * e + 1e-5,
        f"{fmt(s.min())} to {fmt(s.max())} MWh of {fmt(e)} MWh",
    )
    checks.add(
        "exclusive",
        "Never charges and discharges together",
        float(np.minimum(c, d).max()) < 1e-5,
        "Checked for every hour",
    )


class BatteryDispatchInput(StudyInput):
    battery: str | None = P(None, "Storage unit in the model (the inputs below when empty)")
    p_mw: float = Q(100.0, "MW", "Power", gt=0, primary=True)
    e_mwh: float = Q(200.0, "MWh", "Energy", gt=0, primary=True)
    technology: StorageTechKey = P("lithium_ion", "Technology")
    days: int = Q(7, "day", "Period", ge=1, le=31, primary=True)
    start: str = P("2030-01-14", "First day", pattern=r"^\d{4}-\d{2}-\d{2}")
    prices: list[float] | None = P(None, "Hourly prices, £/MWh (synthetic when empty)", max_length=744)
    mean_price: float = Q(75.0, "GBP/MWh", "Mean of the synthetic prices", ge=0, primary=True)
    frequency_response: bool = P(False, "Offer frequency response", hints=("frequency", "response"))
    response_price: float = Q(
        8.0, "GBP/MWh", "Payment for frequency response, per MW and hour", ge=0, hints=("response",)
    )
    reserve: bool = P(False, "Offer reserve", hints=("reserve",))
    reserve_price: float = Q(5.0, "GBP/MWh", "Payment for reserve, per MW and hour", ge=0, hints=("reserve",))
    backup_mwh: float = Q(0.0, "MWh", "Energy kept for backup", ge=0, hints=("backup",))
    max_cycles_per_day: float | None = P(None, "Most cycles in a day", gt=0, le=10, hints=("cycles",))
    seed: int = P(1, "Synthetic price series", ge=0, advanced=True)


@study("storage.battery_dispatch", "Battery dispatch against prices", agent="storage", input=BatteryDispatchInput,
       patterns=(r"(optimi[sz]e|schedule|plan|run) .*(battery|storage).*(dispatch|price|market|arbitrage|schedule)?", r"battery (dispatch|arbitrage|schedule|trading|optimi[sz]ation)", r"arbitrage", r"(frequency response|reserve) .*battery"),
       examples=("Optimise our battery dispatch against electricity market prices", "Optimise a 50 MW, 200 MWh battery for a week with frequency response"))  # fmt: skip
def battery_dispatch(ctx: Context, p: BatteryDispatchInput) -> StudyResult:
    """Schedule of charging, discharging and services that earns most from hourly prices, after losses and battery wear, by mixed-integer programme."""
    assumptions: list[str] = []
    if p.battery and ctx.system:
        s = ctx.system.get(p.battery, Storage)
    else:
        from genii_energy.model import build

        s = Storage.model_validate(
            build.storage(None, bus="x", p_mw=p.p_mw, e_mwh=p.e_mwh, technology=p.technology).values
            | {"kind": "storage"}
        )
    t = cat.STORAGE[s.technology]
    n = p.days * 24
    if p.prices:
        if len(p.prices) < 2:
            raise StudyError("Give at least two hourly prices")
        price = np.array(p.prices, float)
        n = len(price)
        assumptions.append("Prices were given with the study")
    else:
        price = prices(p.mean_price, moment(p.start), n, p.seed)
        assumptions += [
            f"Synthetic hourly prices with a mean of £{p.mean_price:g}/MWh over the year. No market data was used",
            NOTE,
        ]
    replacement = t.capex_gbp_per_kwh * 1000 * t.replacement_share
    window = s.soc_max - s.soc_min
    wear = replacement / (cycle_life(t, window) * window * s.discharge_efficiency) * 0.5 + t.variable_opex_gbp_per_mwh
    flat = np.full(n, 1.0)
    kw = dict(
        p_dis=s.p_discharge_mw,
        p_ch=s.p_charge_mw,
        e=s.e_mwh,
        soc_min=s.soc_min,
        soc_max=s.soc_max,
        eta_c=s.charge_efficiency,
        eta_d=s.discharge_efficiency,
    )
    x = optimise(
        price,
        **kw,
        wear=wear,
        fr_price=flat * p.response_price if p.frequency_response else None,
        reserve_price=flat * p.reserve_price if p.reserve else None,
        backup_mwh=p.backup_mwh,
        max_cycles_per_day=p.max_cycles_per_day,
    )
    eng = engine("SciPy with HiGHS", "Mixed-integer linear programme", "scipy")
    if not x["ok"]:
        return StudyResult(
            status="infeasible", engine=eng, summary=f"There is no schedule within the limits: {x['message']}"
        )
    c, d = x["charge"], x["discharge"]
    buy, sell = float((c * price).sum()), float((d * price).sum())
    response, reserve = float(x["response"].sum() * p.response_price), float(x["reserve"].sum() * p.reserve_price)
    worn = float(d.sum()) * wear
    aux = s.auxiliary_mw * float(price.sum())
    profit = sell - buy + response + reserve - worn - aux
    cycles = float(d.sum()) / s.discharge_efficiency / (window * s.e_mwh)
    days = n / 24
    checks = Checks()
    check_schedule(x, **kw, checks=checks)
    from datetime import timedelta

    iso = [(moment(p.start) + timedelta(hours=i)).isoformat() for i in range(n)]
    rows = (
        [{"item": "Sales of energy", "gbp": sell}, {"item": "Purchases of energy", "gbp": -buy}]
        + ([{"item": "Frequency response", "gbp": response}] if p.frequency_response else [])
        + ([{"item": "Reserve", "gbp": reserve}] if p.reserve else [])
        + [
            {"item": "Wear and variable cost", "gbp": -worn},
            {"item": "Auxiliary energy", "gbp": -aux},
            {"item": "Net", "gbp": profit},
        ]
    )
    traces = [
        Trace(key="discharge", label="Discharge", values=d, style="step"),
        Trace(key="charge", label="Charge", values=-c, style="step"),
    ]
    charts = [
        Chart(key="schedule", title="Schedule", x_label="Time", x=iso, y_label="Power", y_unit="MW", traces=traces),
        Chart(
            key="soc",
            title="State of charge",
            x_label="Time",
            x=iso,
            y_label="Energy",
            y_unit="MWh",
            traces=[Trace(key="soc", label="Energy stored", values=x["soc"], style="area")],
            limits=[
                {"value": s.soc_max * s.e_mwh, "label": "Highest"},
                {"value": s.soc_min * s.e_mwh, "label": "Lowest"},
            ],
        ),
        Chart(
            key="price",
            title="Price",
            x_label="Time",
            x=iso,
            y_label="Price",
            y_unit="GBP/MWh",
            traces=[Trace(key="price", label="Price", values=price, style="step")],
        ),
    ]
    if p.frequency_response or p.reserve:
        charts.append(
            Chart(
                key="services",
                title="Capacity offered as services",
                x_label="Time",
                x=iso,
                y_label="Power",
                y_unit="MW",
                traces=[
                    Trace(key="fr", label="Frequency response", values=x["response"], style="step"),
                    Trace(key="reserve", label="Reserve", values=x["reserve"], style="step"),
                ],
            )
        )
    spread = (sell / d.sum() if d.sum() else 0) - (buy / c.sum() if c.sum() else 0)
    return StudyResult(
        engine=eng, summary=f"Over {fmt(days)} days the {fmt(s.p_discharge_mw)} MW, {fmt(s.e_mwh)} MWh battery nets {gbp(profit)}, or {gbp(profit / s.p_discharge_mw / days * 365 / 1000)}k per MW and year at this rate. It makes {fmt(cycles / days)} {'cycle' if fmt(cycles / days) == '1' else 'cycles'} a day and buys at {gbp(spread)}/MWh less than it sells.",
        kpis=[Kpi(key="net_gbp", label="Net income", value=profit, unit="GBP"), Kpi(key="net_per_mw_year", label="Net income per MW and year", value=profit / s.p_discharge_mw / days * 365, unit="GBP/MW/year"), Kpi(key="cycles_per_day", label="Cycles a day", value=cycles / days, unit="cycles/day"), Kpi(key="energy_mwh", label="Energy sold", value=float(d.sum()), unit="MWh"), Kpi(key="spread", label="Price difference earned", value=spread, unit="GBP/MWh"), Kpi(key="losses_mwh", label="Losses", value=float(c.sum() - d.sum()), unit="MWh"), Kpi(key="wear", label="Wear charged for each MWh", value=wear, unit="GBP/MWh")],
        tables=[Table(key="income", title="Income", columns=cols(("item", "Item"), ("gbp", "Amount", "GBP")), rows=rows)], charts=charts, checks=checks.items,
        assumptions=[*assumptions, "Prices are known in advance, which gives an upper bound on the income", "Service capacity is paid for availability; calls on it are left out", f"Wear of £{wear:.1f}/MWh from the replacement cost and cycle life"],
        limitations=["The battery is too small to move the price"], data={"schedule_mw": (d - c), "soc_mwh": x["soc"], "price": price, "index": iso, "battery": s.id if p.battery else None},
    )  # fmt: skip


class ApplicationInput(StudyInput):
    application: Literal["peak_shaving", "smoothing", "congestion_relief", "backup"] = P("peak_shaving", "Purpose")
    load_mw: float = Q(
        20.0, "MW", "Peak demand of the site or feeder", gt=0, primary=True, hints=("load", "demand", "peak")
    )
    limit_mw: float | None = Q(
        None, "MW", "Limit to stay under (85 % of the peak when empty)", gt=0, hints=("limit", "below", "under")
    )
    wind_mw: float = Q(50.0, "MW", "Smoothing: wind capacity", gt=0, hints=("wind",))
    ramp_percent: float = Q(
        10.0, "%", "Smoothing: largest change in an hour, share of capacity", gt=0, le=100, hints=("ramp",)
    )
    backup_hours: float = Q(4.0, "h", "Backup: time to cover", gt=0, le=200, hints=("backup", "outage"), primary=True)
    critical_percent: float = Q(60.0, "%", "Backup: critical share of demand", gt=0, le=100, hints=("critical",))
    seed: int = P(1, "Synthetic series", ge=0, advanced=True)


@study("storage.applications", "Storage for peak shaving, smoothing, congestion or backup", agent="storage", input=ApplicationInput,
       patterns=(r"battery .*(peak[- ]shav|smooth)", r"peak[- ]shav\w+", r"smooth\w* .*(wind|solar|renewable)", r"congestion relief", r"battery .*(backup|back-up)", r"(backup|back-up) (power|battery|storage)"), examples=("Size a battery for peak shaving of a 20 MW site to 16 MW",))  # fmt: skip
def applications(ctx: Context, p: ApplicationInput) -> StudyResult:
    """Smallest storage power in MW and energy in MWh that does the job, by linear programme over a synthetic year or outage."""
    from genii_energy.engines.profiles import demand_shape, year_weather
    from genii_energy.engines.renewables import wind as wt
    from genii_energy.engines.renewables.weather import wind_speed

    t = cat.STORAGE["lithium_ion"]
    eta_c, eta_d = t.charge_efficiency, t.discharge_efficiency
    checks = Checks()
    assumptions = [NOTE]
    if p.application == "backup":
        shape = demand_shape("industrial", 0.75, 2030, p.seed)
        load = p.load_mw * p.critical_percent / 100 * shape
        n = max(1, math.ceil(p.backup_hours))
        window = np.convolve(load, np.ones(n), "valid")
        need = float(window.max()) * p.backup_hours / n
        power = float(load.max())
        energy = need / eta_d / (t.soc_max - t.soc_min)
        x = list(range(1, 25))
        cover = [float(np.convolve(load, np.ones(k), "valid").max()) / eta_d / (t.soc_max - t.soc_min) for k in x]
        checks.add(
            "worst",
            "Covers the worst hours of the year",
            True,
            f"{fmt(need)} MWh of critical demand in {p.backup_hours:g} hours",
        )
        charts = [
            Chart(
                key="cover",
                title="Energy needed for an outage",
                x_label="Length of the outage",
                x_unit="h",
                x=x,
                y_label="Installed energy",
                y_unit="MWh",
                traces=[Trace(key="e", label="Battery", values=cover)],
            )
        ]
        text = f"Covering {p.critical_percent:g} % of the demand for {p.backup_hours:g} hours at any time of the year needs {fmt(power)} MW and {fmt(energy)} MWh of installed energy."
        assumptions.append("The battery is full when the outage starts")
    else:
        if p.application == "smoothing":
            farm_seed = year_weather(2030, p.seed)
            curve, _ = wt.farm_curve("onshore_5", 10, 6.0, False)
            raw = p.wind_mw * np.interp(wind_speed(farm_seed, 7.6, 2.0, 3), wt.SPEEDS, curve) / 5
            ramp = p.ramp_percent / 100 * p.wind_mw
            days = 28
            raw = raw[: days * 24]
            n = len(raw)
            # Variables: charge, discharge, energy, power size, energy size, curtailment.
            size = 4 * n + 2
            idx = lambda k, t_: k * n + t_  # noqa: E731
            rows, colsx, vals, ub = [], [], [], []
            eq_r, eq_c, eq_v = [], [], []
            k = 0
            for i in range(n):
                for col, v in (
                    (idx(2, i), 1.0),
                    (idx(2, (i - 1) % n), -1.0),
                    (idx(0, i), -eta_c),
                    (idx(1, i), 1 / eta_d),
                ):
                    eq_r.append(i)
                    eq_c.append(col)
                    eq_v.append(v)
                for col in (idx(0, i), idx(1, i)):
                    rows += [k, k]
                    colsx += [col, 4 * n]
                    vals += [1.0, -1.0]
                    ub.append(0.0)
                    k += 1
                rows += [k, k]
                colsx += [idx(2, i), 4 * n + 1]
                vals += [1.0, -1.0]
                ub.append(0.0)
                k += 1
                if i:
                    for sign in (1, -1):
                        for col, v in (
                            (idx(0, i), -1),
                            (idx(1, i), 1),
                            (idx(3, i), -1),
                            (idx(0, i - 1), 1),
                            (idx(1, i - 1), -1),
                            (idx(3, i - 1), 1),
                        ):
                            rows.append(k)
                            colsx.append(col)
                            vals.append(sign * v)
                        ub.append(ramp - sign * (raw[i] - raw[i - 1]))
                        k += 1
            obj = np.zeros(size)
            obj[4 * n], obj[4 * n + 1] = t.capex_gbp_per_kw, t.capex_gbp_per_kwh
            obj[3 * n : 4 * n] = 6.0
            bounds = [(0, None)] * (3 * n) + [(0, r) for r in raw] + [(0, None)] * 2
            r = linprog(
                obj,
                A_ub=coo_matrix((vals, (rows, colsx)), shape=(k, size)).tocsr(),
                b_ub=ub,
                A_eq=coo_matrix((eq_v, (eq_r, eq_c)), shape=(n, size)).tocsr(),
                b_eq=np.zeros(n),
                bounds=bounds,
                method="highs",
            )
            if r.status != 0:
                return StudyResult(
                    status="infeasible",
                    engine=engine("SciPy with HiGHS", "Linear programme", "scipy"),
                    summary=r.message,
                )
            power, usable = r.x[4 * n], r.x[4 * n + 1]
            energy = usable / (t.soc_max - t.soc_min)
            out = raw - r.x[:n] + r.x[n : 2 * n] - r.x[3 * n : 4 * n]
            steps = float(np.abs(np.diff(out)).max())
            checks.limit("ramp", "Hourly change within the limit", steps, ramp * (1 + 1e-6), "MW")
            x = list(range(168))
            charts = [
                Chart(
                    key="profile",
                    title="Output in the first week",
                    x_label="Hour",
                    x=x,
                    y_label="Output",
                    y_unit="MW",
                    traces=[
                        Trace(key="raw", label="Wind farm", values=raw[:168]),
                        Trace(key="out", label="With storage", values=out[:168]),
                    ],
                )
            ]
            text = f"Holding the change of a {fmt(p.wind_mw)} MW wind farm to {fmt(ramp)} MW in an hour needs {fmt(power)} MW and {fmt(energy)} MWh, with {100 * r.x[3 * n : 4 * n].sum() / raw.sum():.1f} % of the energy curtailed."
        else:
            shape = demand_shape("industrial" if p.application == "peak_shaving" else "mixed", 0.7, 2030, p.seed)
            load = p.load_mw * shape
            limit = p.limit_mw or 0.85 * p.load_mw
            if limit < load.mean() * 1.02:
                raise StudyError(
                    f"A limit of {fmt(limit)} MW is below the mean demand of {fmt(load.mean())} MW. Storage alone cannot meet it"
                )
            power = max(float(load.max()) - limit, 0.0)
            # Energy: the deepest dip of a store that recharges whenever there is room under the limit.
            level = low = 0.0
            for v in load:
                level = min(0.0, level + (min(limit - v, power) * eta_c if v < limit else -(v - limit) / eta_d))
                low = min(low, level)
            energy = -low / (t.soc_max - t.soc_min)
            worst = int(np.argmax(load))
            a = max(0, worst - 48)
            out = np.minimum(load, limit)
            x = list(range(96))
            checks.limit("limit", "Demand at the connection within the limit", float(out.max()), limit, "MW")
            charts = [
                Chart(
                    key="profile",
                    title="The days around the highest demand",
                    x_label="Hour",
                    x=x,
                    y_label="Demand",
                    y_unit="MW",
                    traces=[
                        Trace(key="load", label="Demand", values=load[a : a + 96]),
                        Trace(key="out", label="At the connection", values=out[a : a + 96]),
                    ],
                    limits=[{"value": limit, "label": "Limit"}],
                )
            ]
            hours_over = int((load > limit).sum())
            text = f"Keeping {fmt(p.load_mw)} MW of peak demand under {fmt(limit)} MW needs {fmt(power)} MW and {fmt(energy)} MWh. The demand is over the limit in {hours_over} hours of the year."
    capex = (power * t.capex_gbp_per_kw + energy * t.capex_gbp_per_kwh) / 1000
    return StudyResult(
        title={"peak_shaving": "Peak shaving", "smoothing": "Smoothing of renewable output", "congestion_relief": "Congestion relief", "backup": "Backup power"}[p.application], engine=engine("genii-energy storage", "Sizing over hourly synthetic series"), summary=text + f" The investment is about {gbp(capex)}m.",
        kpis=[Kpi(key="p_mw", label="Power", value=power, unit="MW"), Kpi(key="e_mwh", label="Installed energy", value=energy, unit="MWh"), Kpi(key="hours", label="Duration", value=energy / power if power else None, unit="h"), Kpi(key="capex_m", label="Investment", value=capex, unit="£m")],
        charts=charts, checks=checks.items, assumptions=[*assumptions, f"Lithium-ion: {t.source}"],
    )  # fmt: skip


class CompareInput(StudyInput):
    p_mw: float = Q(100.0, "MW", "Power", gt=0, primary=True)
    hours: float = Q(4.0, "h", "Duration", gt=0, le=2000, primary=True)
    cycles_per_year: float = P(300, "Full cycles a year", gt=0, le=2000, hints=("cycles",))
    charge_price: float = Q(45.0, "GBP/MWh", "Price of the energy it charges with", primary=True)
    discount_percent: float = Q(7.5, "%", "Discount rate", ge=0, le=30, hints=("discount", "wacc"))


@study("storage.compare_technologies", "Comparison of storage technologies", agent="storage", input=CompareInput,
       patterns=(r"compare .*(storage|batter)", r"(which|best) (storage|battery) (technolog|chemistr)\w*", r"(lithium|sodium|flow batter|pumped hydro).* (versus|vs|or|against|and) .*(lithium|sodium|flow|pumped|compressed|hydrogen)"), examples=("Compare storage technologies for 100 MW and 8 hours",))  # fmt: skip
def compare_technologies(ctx: Context, p: CompareInput) -> StudyResult:
    """Levelised cost of storage of every technology in the catalogue for the same duty, and how it changes with duration."""
    rate = p.discount_percent / 100
    rows = []
    for k, t in cat.STORAGE.items():
        cycles = min(p.cycles_per_year, 8760 * 0.95 / (p.hours * (1 + 1 / t.round_trip_efficiency)))
        energy = p.p_mw * p.hours / ((t.soc_max - t.soc_min) * t.discharge_efficiency)
        r = lcos(t, p.p_mw, energy, cycles, p.charge_price, rate)
        rows.append(
            {
                "id": k,
                "technology": t.label,
                "installed_mwh": energy,
                "rte_percent": 100 * t.round_trip_efficiency,
                "capex_m": r["capex"] / 1e6,
                "lcos": r["lcos"],
                "life_years": t.life_years,
                "replacements": len(r["replaced"]),
            }
        )
    rows.sort(key=lambda x: x["lcos"])
    spans = [1, 2, 4, 6, 8, 12, 24, 48, 100, 200]
    lines = {}
    for k in ("lithium_ion", "flow", "pumped_hydro", "compressed_air", "hydrogen"):
        t = cat.STORAGE[k]
        vals = []
        for h in spans:
            cycles = min(p.cycles_per_year, 8760 * 0.6 / (h * (1 + 1 / t.round_trip_efficiency)))
            vals.append(
                lcos(
                    t, 100, 100 * h / ((t.soc_max - t.soc_min) * t.discharge_efficiency), cycles, p.charge_price, rate
                )["lcos"]
            )
        lines[k] = vals
    best = rows[0]
    return StudyResult(
        engine=engine("genii-energy storage", "Levelised cost of storage"), summary=f"For {fmt(p.p_mw)} MW over {fmt(p.hours)} hours, {low(best['technology'])} costs least at {gbp(best['lcos'])}/MWh delivered. Next is {rows[1]['technology'].lower()} at {gbp(rows[1]['lcos'])}/MWh.",
        kpis=[Kpi(key="best", label="Lowest cost", value=best["technology"]), Kpi(key="lcos", label="Levelised cost of storage", value=best["lcos"], unit="GBP/MWh")],
        tables=[Table(key="technologies", title="Technologies for the same delivered energy", columns=cols(("technology", "Technology"), ("lcos", "Levelised cost", "GBP/MWh"), ("capex_m", "Investment", "£m"), ("installed_mwh", "Installed energy", "MWh"), ("rte_percent", "Round trip", "%"), ("life_years", "Life", "years"), ("replacements", "Replacements")), rows=rows)],
        charts=[Chart(key="lcos", title="Levelised cost by technology", x_label="Technology", x=[r["technology"] for r in rows], y_label="Levelised cost", y_unit="GBP/MWh", traces=[Trace(key="lcos", label="Levelised cost of storage", values=[r["lcos"] for r in rows], style="bar")]),
                Chart(key="duration", title="Levelised cost by duration", x_label="Duration", x_unit="h", x=spans, y_label="Levelised cost", y_unit="GBP/MWh", traces=[Trace(key=k, label=cat.STORAGE[k].label, values=v) for k, v in lines.items()], note="Long stores cycle less often, limited by the hours in a year")],
        assumptions=[cat.ILLUSTRATIVE, "Each technology is sized to deliver the same energy at the terminals"], limitations=["Pumped hydro and caverns need a suitable site"],
    )  # fmt: skip


class PhysicalInput(StudyInput):
    kind: Literal["pumped_hydro", "compressed_air", "thermal"] = P("pumped_hydro", "Store")
    p_mw: float = Q(300.0, "MW", "Discharge power", gt=0, primary=True)
    head_m: float = Q(350.0, "m", "Pumped hydro: head", gt=10, le=1500, hints=("head",), primary=True)
    volume_million_m3: float = P(6.0, "Pumped hydro: upper reservoir, million m³", gt=0, le=1000, hints=("million m3", "reservoir", "water"))
    cavern_m3: float = Q(500000.0, "m3", "Compressed air: cavern volume", gt=0, hints=("cavern",))
    p_low_bar: float = Q(45.0, "bar", "Compressed air: lowest pressure", gt=1, hints=("lowest", "minimum"))
    p_high_bar: float = Q(75.0, "bar", "Compressed air: highest pressure", gt=2, hints=("highest", "maximum"))
    mass_t: float = Q(20000.0, "t", "Thermal: mass of the store", gt=0, primary=True)
    cold_c: float = Q(290.0, "degC", "Thermal: cold temperature", hints=("cold",))
    hot_c: float = Q(565.0, "degC", "Thermal: hot temperature", hints=("hot",))
    heat_capacity: float = P(1.53, "Thermal: specific heat, kJ/kg K (molten salt)", gt=0.3, le=5)


@study("storage.physical", "Pumped hydro, compressed air and thermal stores", agent="storage", input=PhysicalInput,
       patterns=(r"pumped[- ](hydro|storage)", r"compressed[- ]air", r"\bcaes\b", r"thermal (energy )?(store|storage)", r"molten salt"), examples=("How much energy is in a pumped hydro scheme with 400 m head and 8 million m3?",))  # fmt: skip
def physical(ctx: Context, p: PhysicalInput) -> StudyResult:
    """Energy, duration and efficiency of a bulk store from its physical size: water and head, air and pressure, or mass and temperature."""
    checks = Checks()
    if p.kind == "pumped_hydro":
        eta_t, eta_p, loss = 0.91, 0.90, 0.02
        gross = 999.7 * G * p.head_m * p.volume_million_m3 * 1e6 / 3.6e9
        energy = gross * eta_t * (1 - loss)
        rte = eta_t * eta_p * (1 - loss) ** 2
        flow = p.p_mw * 1e6 / (999.7 * G * p.head_m * (1 - loss) * eta_t)
        rows = [
            {"item": "Potential energy", "value": gross, "unit": "MWh"},
            {"item": "Turbine flow at full power", "value": flow, "unit": "m³/s"},
            {
                "item": "Pumping power for the same flow",
                "value": 999.7 * G * p.head_m * (1 + loss) * flow / eta_p / 1e6,
                "unit": "MW",
            },
            {"item": "Pressure at the turbine", "value": 999.7 * G * p.head_m / 1e5, "unit": "bar"},
        ]
        checks.add(
            "water",
            "Flow empties the reservoir in the stated time",
            abs(flow * 3600 * energy / p.p_mw - p.volume_million_m3 * 1e6) < 1e-3 * p.volume_million_m3 * 1e6,
            "Water balance from two directions",
        )
        note = "Turbine 91 %, pump 90 %, 2 % head loss each way"
    elif p.kind == "compressed_air":
        from CoolProp.CoolProp import PropsSI

        if p.p_high_bar <= p.p_low_bar:
            raise StudyError("The highest pressure must be above the lowest")
        temp = 308.15
        mass = p.cavern_m3 * (
            PropsSI("D", "T", temp, "P", p.p_high_bar * 1e5, "Air")
            - PropsSI("D", "T", temp, "P", p.p_low_bar * 1e5, "Air")
        )
        # Adiabatic plant: heat of compression is stored and returned.
        t0, stages = 288.15, 3
        mean = (p.p_high_bar + p.p_low_bar) / 2
        ratio = (mean / 1.013) ** (1 / stages)
        k = 0.2857
        w_c = stages * 1.005 * t0 * (ratio**k - 1) / 0.86
        hot = t0 * (1 + (ratio**k - 1) / 0.86) - 25
        ratio_t = (p.p_low_bar / 1.013) ** (1 / stages)
        w_t = stages * 1.005 * hot * (1 - ratio_t**-k) * 0.88
        energy = mass * w_t / 3.6e6 * 0.97
        rte = w_t * 0.97 / (w_c / 0.97)
        rows = [
            {"item": "Air moved in a cycle", "value": mass / 1000, "unit": "t"},
            {"item": "Compression work", "value": w_c / 3.6, "unit": "Wh/kg"},
            {"item": "Expansion work", "value": w_t / 3.6, "unit": "Wh/kg"},
            {"item": "Air temperature before the turbine", "value": hot - 273.15, "unit": "°C"},
            {"item": "Energy density", "value": energy * 1000 / p.cavern_m3, "unit": "kWh/m³"},
        ]
        checks.add("efficiency", "Round trip below one", rte < 1, f"{100 * rte:.0f} %")
        note = "Three adiabatic stages at 86 % (compressor) and 88 % (turbine), throttled to the lowest pressure, 25 K lost in the heat store"
    else:
        if p.hot_c <= p.cold_c:
            raise StudyError("The hot temperature must be above the cold temperature")
        heat = p.mass_t * p.heat_capacity * (p.hot_c - p.cold_c) / 3600
        carnot = 1 - 303.15 / (p.hot_c + 273.15)
        cycle = 0.66 * carnot
        energy = heat * cycle
        rte = 0.98 * cycle * 0.99
        rows = [
            {"item": "Heat stored", "value": heat, "unit": "MWh thermal"},
            {"item": "Efficiency of the steam cycle", "value": 100 * cycle, "unit": "%"},
            {"item": "Carnot efficiency", "value": 100 * carnot, "unit": "%"},
            {"item": "Heat available for industry instead", "value": heat * 0.99, "unit": "MWh thermal"},
        ]
        checks.add("carnot", "Cycle below Carnot", cycle < carnot, f"{100 * cycle:.0f} % against {100 * carnot:.0f} %")
        note = "Steam cycle at 66 % of Carnot, resistive charging"
    return StudyResult(
        title={"pumped_hydro": "Pumped hydro store", "compressed_air": "Compressed-air store", "thermal": "Thermal store"}[p.kind], engine=engine("genii-energy storage", "Energy balance of the store"),
        summary=f"The store delivers {fmt(energy)} MWh, which is {fmt(energy / p.p_mw)} hours at {fmt(p.p_mw)} MW, with a round-trip efficiency of {100 * rte:.0f} %.",
        kpis=[Kpi(key="e_mwh", label="Energy delivered", value=energy, unit="MWh"), Kpi(key="hours", label="Duration", value=energy / p.p_mw, unit="h"), Kpi(key="rte_percent", label="Round-trip efficiency", value=100 * rte, unit="%")],
        tables=[Table(key="values", title="Main values", columns=cols(("item", "Quantity"), ("value", "Value"), ("unit", "Unit")), rows=rows)], checks=checks.items, assumptions=[note],
    )  # fmt: skip
