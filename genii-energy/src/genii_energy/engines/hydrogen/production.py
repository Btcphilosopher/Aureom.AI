"""Electrolysis and reforming: capacity, consumption, operation and cost."""

from __future__ import annotations

from typing import Literal

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import coo_matrix

from genii_energy import catalogue as cat
from genii_energy.catalogue import H2_HHV_KWH_PER_KG, H2_LHV_KWH_PER_KG
from genii_energy.engines import finance as fin
from genii_energy.engines.hydrogen.gas import compression_kwh_per_kg
from genii_energy.engines.profiles import NOTE, moment, pick, prices, year_weather
from genii_energy.fields import P, Q
from genii_energy.studies.core import (
    Chart,
    Checks,
    Context,
    Kpi,
    StudyInput,
    StudyResult,
    Table,
    Trace,
    cols,
    engine,
    fmt,
    gbp,
    study,
)

Electrolysis = Literal["pem", "alkaline", "soec"]
WATER_STOICHIOMETRIC = 8.937
OXYGEN_PER_KG = 7.937


def consumption(t: cat.ElectrolyserTech, load: np.ndarray | float) -> np.ndarray | float:
    """System consumption in kWh/kg at a share of rated load: overvoltage rises with load, fixed auxiliaries weigh on low load."""
    x = np.maximum(load, 1e-3)
    fixed = 0.02 * t.system_kwh_per_kg
    top = t.system_kwh_per_kg - fixed
    # Linear overvoltage; the sum equals the rated value at full load.
    return top * (1 - t.part_load_gain * 1.5 * (1 - x)) + fixed / x


def lcoh_parts(
    t: cat.ElectrolyserTech,
    p_mw: float,
    full_load_hours: float,
    power_price: float,
    rate: float,
    years: int = 25,
    water_price: float = 2.0,
    extra_capex: float = 0.0,
    extra_kwh_per_kg: float = 0.0,
    heat_price: float = 35.0,
) -> dict[str, float]:
    """Levelised cost of hydrogen in GBP/kg by part, with efficiency loss and stack replacement."""
    capex = p_mw * 1000 * t.capex_gbp_per_kw + extra_capex
    stack = p_mw * 1000 * t.capex_gbp_per_kw * t.stack_share
    age, mass, energy, stacks = 0.0, [0.0], [0.0], [0.0]
    for _ in range(years):
        swap = age + full_load_hours / 2 > t.stack_life_h
        if swap:
            age = 0.0
        kwh = t.system_kwh_per_kg * (1 + t.degradation_per_1000h * (age + full_load_hours / 2) / 1000)
        mass.append(p_mw * 1000 * full_load_hours / kwh)
        energy.append(p_mw * full_load_hours)
        stacks.append(stack if swap else 0.0)
        age += full_load_hours
    pv_mass = fin.npv(rate, mass)
    flows = lambda x: fin.npv(rate, [0.0] + [x] * years) / pv_mass  # noqa: E731
    return {
        "capital": capex / pv_mass, "stack": fin.npv(rate, stacks) / pv_mass, "operation": flows(p_mw * 1000 * t.capex_gbp_per_kw * t.fixed_opex_share + extra_capex * 0.03),
        "electricity": fin.npv(rate, energy) * power_price / pv_mass + extra_kwh_per_kg * power_price / 1000, "heat": t.heat_kwh_per_kg * heat_price / 1000, "water": t.water_l_per_kg / 1000 * water_price,
    }  # fmt: skip


class ElectrolyserInput(StudyInput):
    production_t_per_day: float | None = Q(None, "t/day", "Hydrogen to produce (sets the capacity)", gt=0, primary=True)
    p_max_mw: float | None = Q(None, "MW", "Electrical input (when no production is given)", gt=0, primary=True)
    technology: Electrolysis = P("pem", "Technology")
    kwh_per_kg: float | None = Q(
        None, "kWh/kg", "System consumption (catalogue when empty)", gt=20, lt=120, primary=True
    )
    full_load_hours: float = P(8000, "Full-load hours a year", gt=0, le=8760)
    electricity_price: float = Q(60.0, "GBP/MWh", "Electricity price", ge=0, primary=True)
    outlet_bar: float = Q(30.0, "bar", "Delivery pressure", ge=1, le=1000, primary=True)
    discount_percent: float = Q(8.0, "%", "Discount rate", ge=0, le=30, hints=("discount", "wacc", "interest"))


@study("hydrogen.electrolyser", "Electrolyser sizing and performance", agent="hydrogen", input=ElectrolyserInput,
       patterns=(r"electroly[sz]er (capacity|size|sizing|efficiency|performance)", r"(size|capacity|calculate|design) .*electroly[sz]\w+", r"(produce|make|produc\w+) .*(tonnes?|kg|t) .*hydrogen", r"\b(pem|alkaline|soec|solid oxide) (electroly|hydrogen)\w*", r"tonnes of hydrogen"),
       examples=("Calculate the electrolyser capacity required to produce 100 tonnes of hydrogen per day", "How much hydrogen does a 20 MW alkaline electrolyser make?"))  # fmt: skip
def electrolyser(ctx: Context, p: ElectrolyserInput) -> StudyResult:
    """Capacity for a daily production, or production of a capacity, with electricity, water, oxygen, heat, compression, stack life, part load and levelised cost."""
    t = cat.ELECTROLYSERS[p.technology]
    kwh = p.kwh_per_kg or t.system_kwh_per_kg
    assumptions = [f"{t.label}: {t.source}"]
    share = p.full_load_hours / 8760
    if p.production_t_per_day is not None:
        # Average production over the year at the given hours.
        size = p.production_t_per_day * kwh / 24 / share
        sized = True
    else:
        if p.p_max_mw is None:
            assumptions.append("No size was given: 20 MW is used as an example")
        size, sized = p.p_max_mw or 20.0, False
    kg_h = size * 1000 / kwh
    daily = kg_h * 24 * share / 1000
    comp, stages = compression_kwh_per_kg(t.pressure_bar, p.outlet_bar)
    comp_mw = comp * kg_h / 1000
    lhv, hhv = H2_LHV_KWH_PER_KG / (kwh + t.heat_kwh_per_kg), H2_HHV_KWH_PER_KG / (kwh + t.heat_kwh_per_kg)
    use = cat.ElectrolyserTech(**{**t.__dict__, "system_kwh_per_kg": kwh})
    parts = lcoh_parts(
        use,
        size,
        p.full_load_hours,
        p.electricity_price,
        p.discount_percent / 100,
        extra_capex=comp_mw * 1000 * 1200,
        extra_kwh_per_kg=comp,
    )
    lcoh = sum(parts.values())
    load = np.linspace(t.min_load, 1, 25)
    curve = consumption(use, load)
    checks = Checks()
    checks.add(
        "thermo",
        "Energy input above the thermodynamic minimum",
        kwh + t.heat_kwh_per_kg > H2_HHV_KWH_PER_KG,
        f"{kwh + t.heat_kwh_per_kg:g} kWh/kg of electricity and heat against {H2_HHV_KWH_PER_KG} kWh/kg (higher heating value)",
    )
    checks.add(
        "water",
        "Water above the stoichiometric need",
        t.water_l_per_kg > WATER_STOICHIOMETRIC,
        f"{t.water_l_per_kg:g} against {WATER_STOICHIOMETRIC:g} litres per kg",
    )
    checks.add(
        "mass",
        "Mass balance of water, hydrogen and oxygen",
        abs(1 + OXYGEN_PER_KG - WATER_STOICHIOMETRIC) < 1e-6,
        "1 kg of hydrogen and 7.94 kg of oxygen from 8.94 kg of water",
    )
    checks.add(
        "hours",
        "Hours within availability",
        share <= t.availability,
        f"{p.full_load_hours:g} h against {8760 * t.availability:.0f} h",
        bad="warning",
    )
    checks.add(
        "energy",
        "Daily energy is consistent",
        abs(size * 24 * share - daily * kwh) < 1e-6 * size * 24,
        f"{fmt(size * 24 * share)} MWh a day",
    )
    rows = [
        {"item": "Electrical input", "value": size, "unit": "MW"}, {"item": "Production at full load", "value": kg_h, "unit": "kg/h"}, {"item": "Production at full load", "value": kg_h / 0.0898765, "unit": "Nm³/h"}, {"item": "Average production", "value": daily, "unit": "t/day"},
        {"item": "Electricity in a year", "value": size * p.full_load_hours / 1000, "unit": "GWh"}, {"item": "Water in a day", "value": daily * t.water_l_per_kg, "unit": "m³"}, {"item": "Oxygen in a day", "value": daily * OXYGEN_PER_KG, "unit": "t"},
        {"item": "Heat to remove at full load", "value": max(0.0, size + t.heat_kwh_per_kg * kg_h / 1000 - H2_HHV_KWH_PER_KG * kg_h / 1000), "unit": "MW"}, {"item": f"Compression to {p.outlet_bar:g} bar in {stages} stages", "value": comp_mw, "unit": "MW"},
        {"item": "Stack life at these hours", "value": t.stack_life_h / p.full_load_hours, "unit": "years"}, {"item": "Consumption at the end of stack life", "value": kwh * (1 + t.degradation_per_1000h * t.stack_life_h / 1000), "unit": "kWh/kg"},
    ]  # fmt: skip
    if t.heat_kwh_per_kg:
        rows.append({"item": "Steam heat needed", "value": t.heat_kwh_per_kg * kg_h / 1000, "unit": "MW"})
    text = (
        f"Producing {fmt(p.production_t_per_day)} t of hydrogen a day needs {fmt(size)} MW of {t.label} electrolysis at {fmt(kwh)} kWh/kg"
        if sized
        else f"{fmt(size)} MW of {t.label} electrolysis makes {fmt(kg_h)} kg/h at full load. That is {fmt(daily)} t a day on average"
    )
    names = {
        "capital": "Capital",
        "stack": "Stack replacement",
        "operation": "Fixed operation",
        "electricity": "Electricity",
        "heat": "Heat",
        "water": "Water",
    }
    return StudyResult(
        engine=engine("genii-energy hydrogen", "Mass and energy balance; compression with CoolProp"), summary=f"{text} with {fmt(p.full_load_hours)} full-load hours a year." + (f" Running without a pause, {fmt(p.production_t_per_day * kwh / 24)} MW would be enough." if sized else "") + f" The efficiency is {100 * lhv:.0f} % on the lower heating value. At {gbp(p.electricity_price)}/MWh the hydrogen costs £{lcoh:.2f}/kg, of which electricity is £{parts['electricity']:.2f}.",
        kpis=[Kpi(key="p_mw", label="Electrolyser capacity", value=size, unit="MW"), Kpi(key="production_t_per_day", label="Hydrogen", value=daily, unit="t/day"), Kpi(key="kg_per_h", label="Production at full load", value=kg_h, unit="kg/h"), Kpi(key="efficiency_lhv", label="Efficiency, lower heating value", value=100 * lhv, unit="%"), Kpi(key="efficiency_hhv", label="Efficiency, higher heating value", value=100 * hhv, unit="%"), Kpi(key="energy_gwh", label="Electricity in a year", value=size * p.full_load_hours / 1000, unit="GWh"), Kpi(key="water_m3_day", label="Water", value=daily * t.water_l_per_kg, unit="m³/day"), Kpi(key="lcoh", label="Levelised cost of hydrogen", value=lcoh, unit="GBP/kg")],
        tables=[Table(key="design", title="Main values", columns=cols(("item", "Quantity"), ("value", "Value"), ("unit", "Unit")), rows=rows), Table(key="lcoh", title="Levelised cost by part", columns=cols(("part", "Part"), ("gbp_per_kg", "Cost", "GBP/kg")), rows=[{"part": names[k], "gbp_per_kg": v} for k, v in parts.items() if v])],
        charts=[Chart(key="part_load", title="Consumption at part load", x_label="Load", x_unit="%", x=100 * load, y_label="Consumption", y_unit="kWh/kg", traces=[Trace(key="kwh", label="System consumption", values=curve)]),
                Chart(key="lcoh", title="Levelised cost of hydrogen", x_label="Part", x=[names[k] for k, v in parts.items() if v], y_label="Cost", y_unit="GBP/kg", traces=[Trace(key="cost", label="Cost", values=[v for v in parts.values() if v], style="bar")])],
        checks=checks.items, assumptions=[*assumptions, "Compressor: £1,200 for each kW, isentropic efficiency 78 %", "25 years, real discount rate"], limitations=["Performance of a class of equipment, not of a product"],
    )  # fmt: skip


class OperationInput(StudyInput):
    p_max_mw: float = Q(
        100.0,
        "MW",
        "Electrolyser capacity",
        gt=0,
        primary=True,
        hints=("electrolyser", "hydrogen", "pem", "production", "facility"),
    )
    technology: Electrolysis = P("pem", "Technology")
    supply: Literal["wind_and_grid", "wind_only", "grid", "surplus"] = P("wind_and_grid", "Electricity supply")
    wind_mw: float | None = Q(
        None, "MW", "Wind farm capacity (1.6 times the electrolyser when empty)", ge=0, hints=("wind",)
    )
    offshore: bool = P(True, "Offshore wind", hints=("offshore",))
    mean_price: float = Q(
        75.0, "GBP/MWh", "Mean of the synthetic electricity prices", ge=0, hints=("electricity", "price"), primary=True
    )
    hydrogen_price: float = Q(5.0, "GBP/kg", "Hydrogen price", ge=0, primary=True)
    demand_kg_per_h: float = Q(0.0, "kg/h", "Steady demand that must be met from the store", ge=0, primary=True)
    storage_kg: float = Q(0.0, "kg", "Hydrogen store", ge=0, primary=True)
    days: int = Q(14, "day", "Period", ge=1, le=60, primary=True)
    start: str = P("2030-03-01", "First day", pattern=r"^\d{4}-\d{2}-\d{2}")
    grid_margin: float = Q(12.0, "GBP/MWh", "Network and other charges on grid electricity", ge=0, advanced=True)
    discount_percent: float = Q(8.0, "%", "Discount rate", ge=0, le=30, hints=("discount",))
    seed: int = P(1, "Synthetic weather series", ge=0, advanced=True)


@study("hydrogen.operation", "Hydrogen plant operation on renewable electricity", agent="hydrogen", input=OperationInput,
       patterns=(r"hydrogen (production )?(plant|facility|production).*(wind|renewable|surplus|solar)", r"surplus (renewable|wind|electricity)", r"(wind|renewable|solar)[- ]powered (hydrogen|electroly)", r"electroly[sz]er .*(wind|price|dispatch|operation|surplus)", r"green hydrogen"),
       examples=("Model a hydrogen production plant using surplus renewable electricity", "Design a 500 MW PEM hydrogen production facility connected to an offshore wind farm"))  # fmt: skip
def operation(ctx: Context, p: OperationInput) -> StudyResult:
    """Hourly operation of an electrolyser on wind and grid electricity with minimum load, part-load efficiency, a hydrogen store and a steady demand. A mixed-integer programme decides when it runs."""
    from genii_energy.engines.renewables import wind as wt
    from genii_energy.engines.renewables.weather import wind_speed

    t = cat.ELECTROLYSERS[p.technology]
    n = p.days * 24
    t0 = moment(p.start)
    first = (t0.dayofyear - 1) * 24
    assumptions = [NOTE, f"{t.label}: {t.source}"]
    price = prices(p.mean_price, t0, n, p.seed)
    wind_mw = 0.0 if p.supply == "grid" else p.wind_mw if p.wind_mw is not None else 1.6 * p.p_max_mw
    if p.supply != "grid" and p.wind_mw is None:
        assumptions.append(f"Wind capacity was not given: {fmt(wind_mw)} MW, 1.6 times the electrolyser")
    turbine = "offshore_15" if p.offshore else "onshore_5"
    curve, _ = wt.farm_curve(
        turbine,
        max(1, min(150, round(wind_mw / cat.TURBINES[turbine].rated_mw))),
        8.0 if p.offshore else 6.0,
        p.offshore,
    )
    year = (
        np.interp(wind_speed(year_weather(t0.year, p.seed), 9.8 if p.offshore else 7.6, 2.2, 1), wt.SPEEDS, curve)
        / cat.TURBINES[turbine].rated_mw
        * 0.92
    )
    wind = wind_mw * pick(year, first, n)
    if p.supply == "surplus":
        # Surplus: wind above what a grid connection of half the wind capacity can take.
        surplus = np.maximum(wind - 0.5 * wind_mw, 0)
        assumptions.append(f"Surplus is the wind output above a grid connection of {fmt(0.5 * wind_mw)} MW")
    grid_ok = p.supply in ("wind_and_grid", "grid")
    size, low = p.p_max_mw * t.availability, t.min_load * p.p_max_mw
    # Two straight pieces for production against load: from minimum to 60 %, then to full load.
    pts = np.array([t.min_load, max(0.6, t.min_load + 0.05), 1.0])
    kg = pts * p.p_max_mw * 1000 / consumption(t, pts)
    seg = np.diff(pts) * p.p_max_mw
    slope = np.diff(kg) / seg
    # Variables: on, seg1, seg2, wind used, grid bought, start, store, sold, short.
    on, s1, s2, w, g, st, lv, so, sh = (k * n for k in range(9))
    size_x = 9 * n
    obj = np.zeros(size_x)
    sell = np.maximum(price, 0) if p.supply != "surplus" else np.zeros(n)
    obj[w : w + n] = sell if p.supply != "wind_only" else 0.0
    obj[g : g + n] = price + p.grid_margin
    obj[so : so + n] = -p.hydrogen_price
    obj[sh : sh + n] = 20 + p.hydrogen_price
    obj[st : st + n] = 0.4 * p.p_max_mw
    lo, hi = np.zeros(size_x), np.full(size_x, np.inf)
    hi[on : on + n], hi[st : st + n] = 1, 1
    hi[s1 : s1 + n], hi[s2 : s2 + n] = seg[0], max(seg[1] - (p.p_max_mw - size), 0)
    hi[w : w + n] = surplus if p.supply == "surplus" else wind
    hi[g : g + n] = np.inf if grid_ok else 0
    hi[lv : lv + n] = p.storage_kg
    hi[sh : sh + n] = p.demand_kg_per_h
    rows, colsx, vals, lb, ub = [], [], [], [], []

    def add(entries: list[tuple[int, float]], a: float, b: float) -> None:
        for c, v in entries:
            rows.append(len(lb))
            colsx.append(c)
            vals.append(v)
        lb.append(a)
        ub.append(b)

    for h in range(n):
        add([(on + h, low), (s1 + h, 1.0), (s2 + h, 1.0), (w + h, -1.0), (g + h, -1.0)], 0, 0)
        add([(s1 + h, 1.0), (on + h, -seg[0])], -np.inf, 0)
        add([(s2 + h, 1.0), (on + h, -seg[1])], -np.inf, 0)
        add([(st + h, 1.0), (on + h, -1.0), *([(on + h - 1, 1.0)] if h else [])], 0 if h else -1, np.inf)
        add(
            [
                (lv + h, 1.0),
                (lv + (h - 1) % n, -1.0),
                (on + h, -kg[0]),
                (s1 + h, -slope[0]),
                (s2 + h, -slope[1]),
                (so + h, 1.0),
                (sh + h, -1.0),
            ],
            -p.demand_kg_per_h,
            -p.demand_kg_per_h,
        )
    whole = np.zeros(size_x)
    whole[on : on + n] = 1
    r = milp(
        obj,
        constraints=LinearConstraint(coo_matrix((vals, (rows, colsx)), shape=(len(lb), size_x)).tocsr(), lb, ub),
        bounds=Bounds(lo, hi),
        integrality=whole,
        options={"time_limit": 40, "mip_rel_gap": 1e-3},
    )
    eng = engine("SciPy with HiGHS", "Mixed-integer linear programme with piecewise efficiency", "scipy")
    if r.x is None:
        return StudyResult(status="infeasible", engine=eng, summary=f"No operation meets the limits: {r.message}")
    x = np.where(np.abs(r.x) < 1e-6, 0, r.x)
    v = lambda a: x[a : a + n]  # noqa: E731
    load = v(on).round() * low + v(s1) + v(s2)
    made = v(on).round() * kg[0] + v(s1) * slope[0] + v(s2) * slope[1]
    grid = v(g)
    used = v(w)
    total = float(made.sum())
    exact = np.where(load > 0, load * 1000 / consumption(t, load / p.p_max_mw), 0).sum()
    hours_year = float(load.sum()) / p.p_max_mw / p.days * 365
    wind_cost = 55.0 if p.offshore else 42.0
    spent = float(
        (
            used
            * (np.maximum(price, 0) if p.supply == "wind_and_grid" else wind_cost if p.supply == "wind_only" else 5.0)
        ).sum()
        + (grid * (price + p.grid_margin)).sum()
    )
    power_price = spent / float(load.sum()) if load.sum() else 0.0
    parts = (
        lcoh_parts(
            t, p.p_max_mw, max(hours_year, 1), power_price, p.discount_percent / 100, extra_capex=p.storage_kg * 450
        )
        if total
        else {}
    )
    lcoh = sum(parts.values()) if parts else None
    checks = Checks()
    level = v(lv)
    drift = float(np.abs(level - np.roll(level, 1) - made + v(so) + p.demand_kg_per_h - v(sh)).max())
    checks.add(
        "mass",
        "Hydrogen is conserved in every hour",
        drift < 1e-3 * max(1, p.p_max_mw),
        f"Largest error {drift:.1e} kg",
    )
    checks.add(
        "energy",
        "Electricity in equals wind and grid",
        float(np.abs(load - used - grid).max()) < 1e-4 * max(1, p.p_max_mw),
        "Checked for every hour",
    )
    checks.add(
        "min_load",
        "Never below minimum load",
        bool(((load == 0) | (load >= low - 1e-6)).all()),
        f"Minimum {fmt(low)} MW",
    )
    checks.add(
        "curve",
        "Straight pieces follow the efficiency curve",
        total == 0 or abs(exact / total - 1) < 0.02,
        f"{100 * abs(exact / max(total, 1e-9) - 1):.2f} % difference in mass",
    )
    if p.demand_kg_per_h:
        short = float(v(sh).sum())
        checks.add(
            "demand",
            "Steady demand is met",
            short < 1e-3 * p.demand_kg_per_h * n,
            f"{fmt(short)} kg not supplied" if short > 1 else "In every hour",
        )
    from datetime import timedelta

    iso = [(t0 + timedelta(hours=i)).isoformat() for i in range(n)]
    share_wind = 100 * float(used.sum() / load.sum()) if load.sum() else 0.0
    carbon = float(grid.sum()) * cat.EMISSION_FACTORS["grid_gb_2026"].value * 1000 / total if total else None
    charts = [
        Chart(
            key="power",
            title="Electricity use",
            x_label="Time",
            x=iso,
            y_label="Power",
            y_unit="MW",
            traces=[
                Trace(key="wind", label="Wind to electrolyser", values=used, style="area", stack=True),
                Trace(key="grid", label="Grid to electrolyser", values=grid, style="area", stack=True),
                *(
                    [Trace(key="available", label="Wind available", values=surplus if p.supply == "surplus" else wind)]
                    if p.supply != "grid"
                    else []
                ),
            ],
        ),
        Chart(
            key="hydrogen",
            title="Hydrogen production",
            x_label="Time",
            x=iso,
            y_label="Production",
            y_unit="kg/h",
            traces=[Trace(key="made", label="Produced", values=made, style="step")],
        ),
        Chart(
            key="price",
            title="Electricity price",
            x_label="Time",
            x=iso,
            y_label="Price",
            y_unit="GBP/MWh",
            traces=[Trace(key="price", label="Price", values=price, style="step")],
        ),
    ]
    if p.storage_kg:
        charts.insert(
            2,
            Chart(
                key="store",
                title="Hydrogen in the store",
                x_label="Time",
                x=iso,
                y_label="Hydrogen",
                y_unit="t",
                traces=[Trace(key="level", label="Stored", values=level / 1000, style="area")],
                limits=[{"value": p.storage_kg / 1000, "label": "Full"}],
            ),
        )
    names = {
        "capital": "Capital",
        "stack": "Stack replacement",
        "operation": "Fixed operation",
        "electricity": "Electricity",
        "heat": "Heat",
        "water": "Water",
    }
    return StudyResult(
        engine=eng, summary=f"In {p.days} days the {fmt(p.p_max_mw)} MW {t.label} plant makes {fmt(total / 1000)} t of hydrogen, {fmt(total / 1000 / p.days)} t a day, running at {100 * hours_year / 8760:.0f} % of its capacity. Wind supplies {share_wind:.0f} % of its electricity." + (f" At this rate over a year the hydrogen costs £{lcoh:.2f}/kg." if lcoh else " It does not pay to run at these prices."),
        kpis=[Kpi(key="hydrogen_t", label="Hydrogen produced", value=total / 1000, unit="t"), Kpi(key="production_t_per_day", label="Average production", value=total / 1000 / p.days, unit="t/day"), Kpi(key="load_factor", label="Load factor", value=100 * hours_year / 8760, unit="%"), Kpi(key="wind_share", label="Electricity from wind", value=share_wind, unit="%"), Kpi(key="kwh_per_kg", label="Mean consumption", value=float(load.sum()) * 1000 / total if total else None, unit="kWh/kg"), Kpi(key="power_price", label="Mean electricity cost", value=power_price, unit="GBP/MWh"), Kpi(key="lcoh", label="Levelised cost of hydrogen", value=lcoh, unit="GBP/kg"), Kpi(key="starts", label="Starts", value=round(float(v(st).sum()))), Kpi(key="carbon_kg_per_kg", label="Emissions of the grid electricity", value=carbon, unit="kgCO2e/kg")],
        tables=[Table(key="lcoh", title="Levelised cost by part", columns=cols(("part", "Part"), ("gbp_per_kg", "Cost", "GBP/kg")), rows=[{"part": names[k], "gbp_per_kg": c} for k, c in parts.items() if c])] if parts else [], charts=charts, checks=checks.items,
        assumptions=[*assumptions, f"Synthetic prices with a mean of £{p.mean_price:g}/MWh", "The value of wind used is its sale price" if p.supply == "wind_and_grid" else f"Wind electricity costs £{wind_cost:g}/MWh" if p.supply == "wind_only" else "Surplus wind costs £5/MWh" if p.supply == "surplus" else "All electricity comes from the grid", "Store: £450 for each kg"],
        limitations=["Prices and wind are known in advance", f"The period of {p.days} days stands for the whole year in the levelised cost"], data={"index": iso, "load_mw": load, "wind_mw": used, "grid_mw": grid, "kg": made, "store_kg": level},
    )  # fmt: skip


class ReformingInput(StudyInput):
    route: Literal["smr", "smr_ccs", "atr_ccs"] = P("atr_ccs", "Route")
    production_t_per_day: float = Q(200.0, "t/day", "Hydrogen", gt=0, primary=True)
    gas_price: float = Q(33.0, "GBP/MWh", "Natural gas price", ge=0, primary=True, hints=("gas",))
    electricity_price: float = Q(75.0, "GBP/MWh", "Electricity price", ge=0, hints=("electricity", "power"))
    carbon_price: float = Q(60.0, "GBP/tCO2e", "Carbon price", ge=0, primary=True)
    transport_storage_gbp_per_t: float = Q(30.0, "GBP/t", "Transport and storage of captured CO2", ge=0, primary=True)
    load_factor: float = P(0.90, "Load factor", gt=0.1, le=1)
    discount_percent: float = Q(8.0, "%", "Discount rate", ge=0, le=30, hints=("discount",))


@study("hydrogen.reforming", "Hydrogen from natural gas, with and without capture", agent="hydrogen", input=ReformingInput,
       patterns=(r"\bsmr\b|\batr\b", r"steam methane|autothermal|reform(ing|er)", r"blue hydrogen|grey hydrogen", r"hydrogen .*(ccs|carbon capture)"), examples=("Model autothermal reforming with carbon capture for 200 t/day",))  # fmt: skip
def reforming(ctx: Context, p: ReformingInput) -> StudyResult:
    """Gas use, CO2 emitted and captured, energy balance and levelised cost of steam methane or autothermal reforming, compared with the other routes."""
    rate = fin.annuity(p.discount_percent / 100, 25)
    ef = cat.EMISSION_FACTORS["natural_gas"].value
    upstream = cat.EMISSION_FACTORS["gas_upstream"].value
    rows = []
    for k, t in cat.REFORMERS.items():
        kg = p.production_t_per_day * 1000
        gas = H2_LHV_KWH_PER_KG / t.efficiency_lhv
        co2 = gas * ef
        captured = co2 * t.capture_rate
        capex = kg / 24 / p.load_factor * H2_LHV_KWH_PER_KG * t.capex_gbp_per_kw_h2
        fixed = capex * (rate + t.fixed_opex_share) / (kg * 365)
        cost = {
            "gas": gas * p.gas_price / 1000,
            "electricity": t.power_kwh_per_kg * p.electricity_price / 1000,
            "carbon": (co2 - captured) * p.carbon_price / 1000,
            "storage": captured * p.transport_storage_gbp_per_t / 1000,
            "capital": fixed,
        }
        rows.append(
            {
                "id": k,
                "route": t.label,
                "gas_kwh_per_kg": gas,
                "direct_kg_per_kg": co2 - captured,
                "captured_kg_per_kg": captured,
                "lifecycle_kg_per_kg": co2
                - captured
                + gas * upstream
                + t.power_kwh_per_kg * cat.EMISSION_FACTORS["grid_gb_2026"].value,
                "capex_m": capex / 1e6,
                "lcoh": sum(cost.values()),
                "cost": cost,
            }
        )
    r = next(x for x in rows if x["id"] == p.route)
    t = cat.REFORMERS[p.route]
    kg = p.production_t_per_day * 1000
    checks = Checks()
    checks.add(
        "carbon",
        "Carbon balance closes",
        abs(r["gas_kwh_per_kg"] * ef - r["direct_kg_per_kg"] - r["captured_kg_per_kg"]) < 1e-9,
        "Carbon in the gas equals emitted and captured carbon",
    )
    checks.add(
        "efficiency",
        "Efficiency below one",
        t.efficiency_lhv < 1,
        f"{100 * t.efficiency_lhv:.0f} % on the lower heating value",
    )
    checks.add(
        "low_carbon",
        "Below 2.4 kgCO2e/kg, the limit of the UK Low Carbon Hydrogen Standard",
        r["lifecycle_kg_per_kg"] <= 2.4,
        f"{r['lifecycle_kg_per_kg']:.2f} kgCO2e/kg including gas supply and electricity",
        bad="warning",
        value=r["lifecycle_kg_per_kg"],
    )
    names = {
        "gas": "Natural gas",
        "electricity": "Electricity",
        "carbon": "Carbon price",
        "storage": "CO2 transport and storage",
        "capital": "Capital and fixed operation",
    }
    return StudyResult(
        title=t.label, engine=engine("genii-energy hydrogen", "Carbon and energy balance"),
        summary=f"{t.label} for {fmt(p.production_t_per_day)} t a day burns {fmt(r['gas_kwh_per_kg'] * kg / 24 / 1000)} MW of gas, emits {fmt(r['direct_kg_per_kg'] * kg * 365 / 1e6)} kt of CO2 a year and captures {fmt(r['captured_kg_per_kg'] * kg * 365 / 1e6)} kt. The hydrogen costs £{r['lcoh']:.2f}/kg.",
        kpis=[Kpi(key="gas_mw", label="Gas input", value=r["gas_kwh_per_kg"] * kg / 24 / 1000, unit="MW"), Kpi(key="lcoh", label="Levelised cost of hydrogen", value=r["lcoh"], unit="GBP/kg"), Kpi(key="direct", label="Direct emissions", value=r["direct_kg_per_kg"], unit="kgCO2/kg"), Kpi(key="captured_kt", label="CO2 captured in a year", value=r["captured_kg_per_kg"] * kg * 365 / 1e6, unit="kt"), Kpi(key="lifecycle", label="Emissions with gas supply and electricity", value=r["lifecycle_kg_per_kg"], unit="kgCO2e/kg"), Kpi(key="capex_m", label="Investment", value=r["capex_m"], unit="£m")],
        tables=[Table(key="routes", title="Routes", columns=cols(("route", "Route"), ("lcoh", "Cost", "GBP/kg"), ("gas_kwh_per_kg", "Gas", "kWh/kg"), ("direct_kg_per_kg", "Direct emissions", "kgCO2/kg"), ("captured_kg_per_kg", "Captured", "kgCO2/kg"), ("lifecycle_kg_per_kg", "With supply chain", "kgCO2e/kg"), ("capex_m", "Investment", "£m")), rows=[{k: v for k, v in x.items() if k != "cost"} for x in rows])],
        charts=[Chart(key="cost", title="Levelised cost by part", x_label="Route", x=[x["route"] for x in rows], y_label="Cost", y_unit="GBP/kg", traces=[Trace(key=k, label=names[k], values=[x["cost"][k] for x in rows], style="bar", stack=True) for k in names])],
        checks=checks.items, assumptions=[f"{t.label}: {t.source}", "Gas supply emissions of 30 gCO2e/kWh, illustrative", "Electricity at the UK grid factor for 2026"], limitations=["All carbon in the gas ends as CO2"],
    )  # fmt: skip


class PowerInput(StudyInput):
    p_max_mw: float = Q(100.0, "MW", "Electrical output", gt=0, primary=True)
    technology: Literal["hydrogen_turbine", "fuel_cell"] = P("hydrogen_turbine", "Technology")
    hours: float = P(500, "Full-load hours a year", gt=0, le=8760)
    hydrogen_price: float = Q(4.0, "GBP/kg", "Hydrogen price", ge=0, primary=True)
    discount_percent: float = Q(8.0, "%", "Discount rate", ge=0, le=30, hints=("discount",))


@study("hydrogen.power", "Electricity from hydrogen", agent="hydrogen", input=PowerInput,
       patterns=(r"hydrogen (turbine|power|to power|fired|fuelled)", r"fuel cell", r"(electricity|power) from hydrogen"), examples=("How much hydrogen does a 100 MW hydrogen turbine burn?",))  # fmt: skip
def power(ctx: Context, p: PowerInput) -> StudyResult:
    """Hydrogen use, storage need and cost of electricity from a hydrogen turbine or fuel cell."""
    t = cat.GENERATION[p.technology]
    kg_h = p.p_max_mw * 1000 / (t.efficiency * H2_LHV_KWH_PER_KG)
    fuel = p.hydrogen_price / (t.efficiency * H2_LHV_KWH_PER_KG) * 1000
    capex = p.p_max_mw * 1000 * t.capex_gbp_per_kw
    fixed = (
        capex * fin.annuity(p.discount_percent / 100, t.life_years) + p.p_max_mw * 1000 * t.fixed_opex_gbp_per_kw_year
    ) / (p.p_max_mw * p.hours)
    cost = fuel + fixed + t.variable_opex_gbp_per_mwh
    h2 = cat.ELECTROLYSERS["pem"]
    chain = t.efficiency * H2_LHV_KWH_PER_KG / h2.system_kwh_per_kg
    return StudyResult(
        title=t.label, engine=engine("genii-energy hydrogen", "Heat balance on the lower heating value"), summary=f"{fmt(p.p_max_mw)} MW from hydrogen needs {fmt(kg_h)} kg/h, or {fmt(kg_h * p.hours / 1e6)} kt a year. The electricity costs {gbp(cost)}/MWh, of which hydrogen is {gbp(fuel)}. From electricity through hydrogen and back, {100 * chain:.0f} % remains.",
        kpis=[Kpi(key="kg_per_h", label="Hydrogen at full output", value=kg_h, unit="kg/h"), Kpi(key="cost", label="Cost of electricity", value=cost, unit="GBP/MWh"), Kpi(key="day_storage_t", label="Hydrogen for a day", value=kg_h * 24 / 1000, unit="t"), Kpi(key="chain_percent", label="Efficiency from power to power", value=100 * chain, unit="%")],
        tables=[Table(key="cost", title="Cost of electricity", columns=cols(("part", "Part"), ("gbp_per_mwh", "Cost", "GBP/MWh")), rows=[{"part": "Hydrogen", "gbp_per_mwh": fuel}, {"part": "Capital and fixed operation", "gbp_per_mwh": fixed}, {"part": "Variable operation", "gbp_per_mwh": t.variable_opex_gbp_per_mwh}])],
        assumptions=[f"{t.label}: {t.source}", f"Lower heating value of {H2_LHV_KWH_PER_KG} kWh/kg"], limitations=["Nitrogen oxide control is not modelled"],
    )  # fmt: skip
