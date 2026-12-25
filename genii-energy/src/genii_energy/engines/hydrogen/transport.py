"""Pipelines, compression, stores, refuelling and networks of hydrogen."""

from __future__ import annotations

import math
from typing import Literal

import numpy as np

from genii_energy.catalogue import H2_LHV_KWH_PER_KG
from genii_energy.engines import finance as fin
from genii_energy.engines.hydrogen import gas
from genii_energy.fields import P, Q
from genii_energy.model.components import Electrolyser, HydrogenNode, HydrogenPipeline, HydrogenStore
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
    study,
)

SIZES = [100, 150, 200, 250, 300, 350, 400, 450, 500, 600, 700, 750, 900, 1050, 1200, 1400]


def pipe_capex_m_per_km(diameter_mm: float) -> float:
    """Illustrative cost of a new onshore steel pipeline in £m/km, growing faster than its diameter."""
    d = diameter_mm / 1000
    return 0.35 + 1.1 * d + 1.6 * d * d


class PipelineInput(StudyInput):
    flow_t_per_day: float = Q(100.0, "t/day", "Hydrogen flow", gt=0, le=50000, primary=True)
    length_km: float = Q(100.0, "km", "Length", gt=0, le=5000, primary=True)
    diameter_mm: float | None = Q(
        None, "mm", "Inner diameter (chosen for the lowest cost when empty)", gt=50, le=2000, primary=True
    )
    p_in_bar: float = Q(70.0, "bar", "Inlet pressure", gt=5, le=250, hints=("inlet", "from", "operating"), primary=True)
    p_out_min_bar: float = Q(
        40.0, "bar", "Lowest pressure at the end", gt=2, le=250, hints=("outlet", "end", "deliver", "minimum")
    )
    p_source_bar: float = Q(
        30.0, "bar", "Pressure of the hydrogen before compression", gt=1, hints=("source", "electrolyser")
    )
    roughness_mm: float = Q(0.02, "mm", "Roughness", gt=0, advanced=True)
    temperature_c: float = Q(10.0, "degC", "Gas temperature", advanced=True)
    electricity_price: float = Q(75.0, "GBP/MWh", "Electricity price", ge=0, primary=True)
    load_factor: float = P(0.85, "Load factor", gt=0.05, le=1)
    discount_percent: float = Q(7.0, "%", "Discount rate", ge=0, le=30, hints=("discount",))
    life_years: int = P(40, "Life in years", ge=5, le=80)


def _pipeline(p: PipelineInput, d: float) -> dict | None:
    kg_s = p.flow_t_per_day * 1000 / 86400
    left, section, stations = p.length_km, 0.0, 0
    # Recompress to the inlet pressure each time the pressure reaches the lowest one.
    out = gas.outlet_pressure(p.p_in_bar, kg_s, left, d, p.roughness_mm, p.temperature_c)
    if out is None or out < p.p_out_min_bar:
        lo, hi = 0.0, left
        for _ in range(50):
            mid = (lo + hi) / 2
            x = gas.outlet_pressure(p.p_in_bar, kg_s, mid, d, p.roughness_mm, p.temperature_c)
            lo, hi = (mid, hi) if x is not None and x >= p.p_out_min_bar else (lo, mid)
        section = lo
        if section < 5:
            return None
        stations = math.ceil(left / section - 1e-9) - 1
        length = left / (stations + 1)
        out = gas.outlet_pressure(p.p_in_bar, kg_s, length, d, p.roughness_mm, p.temperature_c)
    head, _ = gas.compression_kwh_per_kg(p.p_source_bar, p.p_in_bar)
    boost, _ = gas.compression_kwh_per_kg(out, p.p_in_bar) if stations else (0.0, 0)
    kwh = head + stations * boost
    peak_kw = kwh * kg_s * 3600
    yearly = p.flow_t_per_day * 365 * p.load_factor * 1000
    pipe = pipe_capex_m_per_km(d) * p.length_km * 1e6
    comp = peak_kw * 1.3 * 1500 + (stations + (1 if head else 0)) * 2e6
    crf = fin.annuity(p.discount_percent / 100, p.life_years)
    cost = {
        "pipe": pipe * (crf + 0.015) / yearly,
        "compressors": comp * (fin.annuity(p.discount_percent / 100, 25) + 0.04) / yearly,
        "electricity": kwh * p.electricity_price / 1000,
    }
    return {
        "d": d,
        "out": out,
        "stations": stations,
        "kwh": kwh,
        "kw": peak_kw,
        "pipe": pipe,
        "comp": comp,
        "cost": cost,
        "total": sum(cost.values()),
        "kg_s": kg_s,
        "v": gas.velocity(kg_s, out, d, p.temperature_c),
        "yearly": yearly,
    }


@study("hydrogen.pipeline", "Hydrogen pipeline", agent="hydrogen", input=PipelineInput,
       patterns=(r"hydrogen .*pipeline", r"pipeline .*hydrogen", r"(transport|cost of transporting|move|moving) .*hydrogen", r"hydrogen transport"),
       examples=("Calculate the cost of transporting hydrogen through a 100 km pipeline", "Size a 60 km hydrogen pipeline for 200 t/day"))  # fmt: skip
def pipeline(ctx: Context, p: PipelineInput) -> StudyResult:
    """Pressure drop with real-gas properties and Colebrook-White friction, compression, velocity, diameter with the lowest cost and cost of transport."""
    if p.p_out_min_bar >= p.p_in_bar:
        raise StudyError("The pressure at the end must be below the inlet pressure")
    choices = [r for d in SIZES if (r := _pipeline(p, float(d)))]
    if p.diameter_mm:
        r = _pipeline(p, p.diameter_mm)
        if r is None:
            raise StudyError(
                f"A diameter of {p.diameter_mm:g} mm is too small for {fmt(p.flow_t_per_day)} t a day at {p.p_in_bar:g} bar"
            )
    else:
        fast = [c for c in choices if c["v"] <= 20]
        if not (fast or choices):
            raise StudyError("The flow is too large for a single pipe of the sizes listed")
        r = min(fast or choices, key=lambda c: c["total"])
    section = p.length_km / (r["stations"] + 1)
    x = np.linspace(0, 1, 41)
    # p² falls almost linearly along a section.
    inside = np.sqrt(np.maximum(p.p_in_bar**2 - (p.p_in_bar**2 - r["out"] ** 2) * x, 0))
    where = np.concatenate([(k + x) * section for k in range(r["stations"] + 1)])
    pressure = np.tile(inside, r["stations"] + 1)
    area = math.pi * (r["d"] / 1000) ** 2 / 4
    linepack = area * p.length_km * 1000 * gas.density((p.p_in_bar + r["out"]) / 2, p.temperature_c)
    checks = Checks()
    checks.limit("velocity", "Gas velocity", r["v"], 20.0, "m/s", warn=15.0)
    checks.add(
        "pressure",
        "Pressure at the end is enough",
        r["out"] >= p.p_out_min_bar - 1e-6,
        f"{r['out']:.1f} bar against {p.p_out_min_bar:g} bar",
    )
    again = (
        gas.pipe_coefficient(
            section,
            r["d"],
            p.roughness_mm,
            r["kg_s"],
            2 / 3 * (p.p_in_bar + r["out"] - p.p_in_bar * r["out"] / (p.p_in_bar + r["out"])),
            p.temperature_c,
        )
        * r["kg_s"] ** 2
    )
    checks.add(
        "flow",
        "Flow equation holds",
        abs(p.p_in_bar**2 - r["out"] ** 2 - again) < 1e-4 * p.p_in_bar**2,
        "Pressure drop put back into the flow equation",
    )
    names = {"pipe": "Pipe", "compressors": "Compressors", "electricity": "Electricity"}
    return StudyResult(
        engine=engine("genii-energy hydrogen", "Isothermal flow with Colebrook-White friction and CoolProp properties"),
        summary=f"{fmt(p.flow_t_per_day)} t of hydrogen a day over {fmt(p.length_km)} km costs £{r['total']:.2f}/kg in a pipe of {fmt(r['d'])} mm. The pressure falls from {fmt(p.p_in_bar)} to {fmt(r['out'])} bar" + (f" in each of {r['stations'] + 1} sections" if r["stations"] else "") + f" and compression takes {fmt(r['kwh'])} kWh/kg.",
        kpis=[Kpi(key="cost_per_kg", label="Cost of transport", value=r["total"], unit="GBP/kg"), Kpi(key="cost_per_kg_1000km", label="Cost for 1,000 km", value=r["total"] / p.length_km * 1000, unit="GBP/kg"), Kpi(key="diameter_mm", label="Inner diameter", value=r["d"], unit="mm"), Kpi(key="p_out_bar", label="Pressure at the end", value=r["out"], unit="bar"), Kpi(key="velocity_ms", label="Highest velocity", value=r["v"], unit="m/s"), Kpi(key="compression_mw", label="Compression power", value=r["kw"] / 1000, unit="MW"), Kpi(key="capex_m", label="Investment", value=(r["pipe"] + r["comp"]) / 1e6, unit="£m"), Kpi(key="energy_mw", label="Energy flow, lower heating value", value=r["kg_s"] * 3.6 * H2_LHV_KWH_PER_KG, unit="MW"), Kpi(key="linepack_t", label="Hydrogen in the pipe", value=linepack / 1000, unit="t")],
        tables=[Table(key="sizes", title="Diameters", columns=cols(("d", "Diameter", "mm"), ("total", "Cost", "GBP/kg"), ("out", "End pressure", "bar"), ("v", "Velocity", "m/s", 20), ("stations", "Stations on the way"), ("kwh", "Compression", "kWh/kg"), ("capex_m", "Investment", "£m")), rows=[{"d": c["d"], "total": c["total"], "out": c["out"], "v": c["v"], "stations": c["stations"], "kwh": c["kwh"], "capex_m": (c["pipe"] + c["comp"]) / 1e6} for c in choices])],
        charts=[Chart(key="pressure", title="Pressure along the pipeline", x_label="Distance", x_unit="km", x=where, y_label="Pressure", y_unit="bar", traces=[Trace(key="p", label="Pressure", values=pressure)], limits=[{"value": p.p_out_min_bar, "label": "Lowest permitted"}]),
                Chart(key="cost", title="Cost by diameter", x_label="Diameter", x_unit="mm", x=[c["d"] for c in choices], y_label="Cost", y_unit="GBP/kg", traces=[Trace(key=k, label=names[k], values=[c["cost"][k] for c in choices], style="bar", stack=True) for k in names])],
        checks=checks.items, assumptions=["New onshore steel pipe: £m/km = 0.35 + 1.1 D + 1.6 D² with D in metres. Illustrative", "Compressors: £1,500 for each kW with 30 % spare capacity"], limitations=["Isothermal steady flow over flat ground", "Hydrogen embrittlement and wall thickness are not checked"],
    )  # fmt: skip


class CompressionInput(StudyInput):
    p_in_bar: float = Q(30.0, "bar", "Inlet pressure", gt=0.5, le=900, hints=("from", "inlet"))
    p_out_bar: float = Q(350.0, "bar", "Outlet pressure", gt=1, le=1000, hints=("to", "outlet"), primary=True)
    flow_kg_per_h: float = Q(1000.0, "kg/h", "Flow", gt=0, primary=True)
    isentropic: float = P(0.78, "Isentropic efficiency", gt=0.3, le=0.95)
    stages: int | None = P(None, "Stages (ratio of at most 3 when empty)", ge=1, le=10)


@study("hydrogen.compression", "Hydrogen compression", agent="hydrogen", input=CompressionInput, patterns=(r"compress\w* .*hydrogen", r"hydrogen compress\w*"), examples=("Compress 500 kg/h of hydrogen from 30 bar to 700 bar",))  # fmt: skip
def compression(ctx: Context, p: CompressionInput) -> StudyResult:
    """Power for compression in stages with cooling, from real-gas properties."""
    if p.p_out_bar <= p.p_in_bar:
        raise StudyError("The outlet pressure must be above the inlet pressure")
    kwh, n = gas.compression_kwh_per_kg(p.p_in_bar, p.p_out_bar, stages=p.stages, isentropic=p.isentropic)
    ideal = gas.R * 298.15 / gas.M_H2 * math.log(p.p_out_bar / p.p_in_bar) / 3.6e6
    outs = [50, 100, 200, 350, 500, 700, 900]
    outs = [o for o in outs if o > p.p_in_bar]
    curve = [gas.compression_kwh_per_kg(p.p_in_bar, o, isentropic=p.isentropic)[0] for o in outs]
    checks = Checks()
    checks.add("ideal", "Work above the ideal isothermal work", kwh > ideal, f"{kwh:.2f} against {ideal:.2f} kWh/kg")
    checks.limit("ratio", "Pressure ratio of a stage", (p.p_out_bar / p.p_in_bar) ** (1 / n), 3.5, warn=3.05)
    return StudyResult(
        engine=engine("CoolProp", "Isentropic stages with cooling to 25 °C", "CoolProp"), summary=f"Compressing {fmt(p.flow_kg_per_h)} kg/h from {fmt(p.p_in_bar)} to {fmt(p.p_out_bar)} bar takes {kwh:.2f} kWh/kg in {n} stages, {fmt(kwh * p.flow_kg_per_h / 1000)} MW in all. That is {100 * kwh / H2_LHV_KWH_PER_KG:.1f} % of the energy in the hydrogen.",
        kpis=[Kpi(key="kwh_per_kg", label="Electricity", value=kwh, unit="kWh/kg"), Kpi(key="power_mw", label="Power", value=kwh * p.flow_kg_per_h / 1000, unit="MW"), Kpi(key="stages", label="Stages", value=n)],
        charts=[Chart(key="curve", title="Electricity by outlet pressure", x_label="Outlet pressure", x_unit="bar", x=outs, y_label="Electricity", y_unit="kWh/kg", traces=[Trace(key="kwh", label="Electricity", values=curve)])], checks=checks.items, assumptions=["Drive efficiency 95 %"],
    )  # fmt: skip


class StorageInput(StudyInput):
    mass_t: float = Q(100.0, "t", "Hydrogen to store", gt=0, primary=True)
    kind: Literal["tank", "salt_cavern", "linepack", "liquid"] = P("salt_cavern", "Store")
    p_max_bar: float | None = Q(None, "bar", "Highest pressure", gt=1, hints=("highest", "maximum", "at"), primary=True)
    p_min_bar: float | None = Q(None, "bar", "Lowest pressure", gt=0.5, hints=("lowest", "minimum", "cushion"))


@study("hydrogen.storage", "Hydrogen storage", agent="hydrogen", input=StorageInput,
       patterns=(r"(store|storage|storing) .*hydrogen", r"hydrogen (storage|store|tank|cavern)", r"salt cavern", r"liquid hydrogen"), examples=("Store 500 t of hydrogen in a salt cavern",))  # fmt: skip
def storage(ctx: Context, p: StorageInput) -> StudyResult:
    """Volume, cushion gas, energy and cost of a tank, salt cavern, pipe or liquid store, from real-gas density."""
    spec = {
        "tank": (350.0, 20.0, 25.0, 450.0, "Steel tube store"),
        "salt_cavern": (150.0, 60.0, 35.0, 18.0, "Salt cavern"),
        "linepack": (80.0, 40.0, 10.0, 420.0, "Buried pipe"),
        "liquid": (1.3, 1.0, -252.8, 60.0, "Liquid hydrogen tank"),
    }[p.kind]
    hi, lo, temp, cost_kg, label = p.p_max_bar or spec[0], p.p_min_bar or spec[1], spec[2], spec[3], spec[4]
    checks = Checks()
    if p.kind == "liquid":
        from CoolProp.CoolProp import PropsSI

        rho = PropsSI("D", "Q", 0, "P", hi * 1e5, "Hydrogen")
        volume, cushion, kwh = p.mass_t * 1000 / rho / 0.9, 0.05 * p.mass_t, 11.0
        rows = [
            {"item": "Density", "value": rho, "unit": "kg/m³"},
            {"item": "Boil-off in a day", "value": 0.002 * p.mass_t * 1000, "unit": "kg"},
        ]
    else:
        if lo >= hi:
            raise StudyError("The lowest pressure must be below the highest")
        a, b = gas.density(hi, temp), gas.density(lo, temp)
        volume = p.mass_t * 1000 / (a - b)
        cushion = volume * b / 1000
        kwh, _ = gas.compression_kwh_per_kg(30.0, hi)
        rows = [
            {"item": "Density when full", "value": a, "unit": "kg/m³"},
            {"item": "Density at the lowest pressure", "value": b, "unit": "kg/m³"},
            {"item": "Compressibility when full", "value": gas.compressibility(hi, temp), "unit": ""},
        ]
        ideal = hi * 1e5 * gas.M_H2 / gas.R / (temp + 273.15)
        checks.add(
            "real_gas", "Real gas is less dense than the ideal gas", a < ideal, f"{a:.2f} against {ideal:.2f} kg/m³"
        )
    if p.kind == "salt_cavern":
        rows.append({"item": "Caverns of 300,000 m³", "value": math.ceil(volume / 3e5), "unit": ""})
    if p.kind == "linepack":
        rows.append({"item": "Length of pipe with 1 m bore", "value": volume / (math.pi / 4) / 1000, "unit": "km"})
    capex = p.mass_t * 1000 * cost_kg / 1e6
    energy = p.mass_t * H2_LHV_KWH_PER_KG / 1000
    rows = [
        {"item": "Working volume", "value": volume, "unit": "m³"},
        {"item": "Cushion gas", "value": cushion, "unit": "t"},
        {"item": "Electricity to fill", "value": kwh * p.mass_t, "unit": "MWh"},
        *rows,
    ]
    return StudyResult(
        title=label, engine=engine("CoolProp", "Real-gas density between two pressures", "CoolProp"), summary=f"Storing {fmt(p.mass_t)} t of hydrogen ({fmt(energy)} GWh) in a {label.lower()} takes {fmt(volume)} m³ and {fmt(cushion)} t of cushion gas. Filling takes {fmt(kwh)} kWh/kg and the investment is about {gbp(capex)}m.",
        kpis=[Kpi(key="volume_m3", label="Volume", value=volume, unit="m³"), Kpi(key="energy_gwh", label="Energy stored", value=energy, unit="GWh"), Kpi(key="cushion_t", label="Cushion gas", value=cushion, unit="t"), Kpi(key="kwh_per_kg", label="Electricity to fill", value=kwh, unit="kWh/kg"), Kpi(key="capex_m", label="Investment", value=capex, unit="£m")],
        tables=[Table(key="values", title="Main values", columns=cols(("item", "Quantity"), ("value", "Value"), ("unit", "Unit")), rows=rows)], checks=checks.items, assumptions=[f"£{cost_kg:g} for each kg of working gas, illustrative", "Hydrogen arrives at 30 bar"],
    )  # fmt: skip


class RefuellingInput(StudyInput):
    vehicles_per_day: int = P(
        60, "Vehicles a day", ge=1, le=5000, hints=("vehicles", "lorries", "trucks", "buses", "cars")
    )
    kg_per_vehicle: float = Q(35.0, "kg", "Hydrogen for each vehicle", gt=0, le=200, primary=True)
    pressure_bar: float = Q(350.0, "bar", "Vehicle tank pressure", ge=200, le=900, primary=True)
    supply_bar: float = Q(30.0, "bar", "Supply pressure", gt=1, hints=("supply",))
    hydrogen_price: float = Q(5.0, "GBP/kg", "Hydrogen price at the gate", ge=0, primary=True)


@study("hydrogen.refuelling", "Hydrogen refuelling station", agent="hydrogen", input=RefuellingInput, patterns=(r"refuel+ing", r"hydrogen (station|vehicles|buses|trucks|lorries)"), examples=("Design a hydrogen refuelling station for 80 buses a day",))  # fmt: skip
def refuelling(ctx: Context, p: RefuellingInput) -> StudyResult:
    """Compression, cooling, dispensers, buffer and cost for a refuelling station."""
    daily = p.vehicles_per_day * p.kg_per_vehicle
    bank = p.pressure_bar * 1.3
    kwh, n = gas.compression_kwh_per_kg(p.supply_bar, bank)
    cooling = 0.35 if p.pressure_bar >= 600 else 0.15
    peak = 0.12 * daily
    dispensers = math.ceil(peak / (p.kg_per_vehicle * 3))
    buffer = 0.30 * daily
    kw = daily / 20 * kwh
    capex = kw * 2500 + dispensers * 220e3 + buffer * 700 + 6e5
    fixed = capex * (fin.annuity(0.08, 15) + 0.05) / (daily * 365)
    price = p.hydrogen_price + (kwh + cooling) * 0.09 + fixed
    return StudyResult(
        engine=engine("CoolProp", "Compression from real-gas properties", "CoolProp"), summary=f"{p.vehicles_per_day} vehicles a day take {fmt(daily)} kg. The station needs {fmt(kw)} kW of compression to {fmt(bank)} bar, {dispensers} dispensers and a buffer of {fmt(buffer)} kg, and must charge about £{price:.2f}/kg.",
        kpis=[Kpi(key="daily_kg", label="Hydrogen a day", value=daily, unit="kg"), Kpi(key="compressor_kw", label="Compressor power", value=kw, unit="kW"), Kpi(key="dispensers", label="Dispensers", value=dispensers), Kpi(key="price", label="Price at the pump", value=price, unit="GBP/kg"), Kpi(key="capex_m", label="Investment", value=capex / 1e6, unit="£m")],
        tables=[Table(key="cost", title="Price by part", columns=cols(("part", "Part"), ("gbp_per_kg", "Cost", "GBP/kg")), rows=[{"part": "Hydrogen", "gbp_per_kg": p.hydrogen_price}, {"part": "Electricity", "gbp_per_kg": (kwh + cooling) * 0.09}, {"part": "Station", "gbp_per_kg": fixed}])],
        assumptions=["The busiest hour takes 12 % of the day", f"{n} compressor stages running 20 hours a day", "Electricity at £90/MWh", "Illustrative costs"],
    )  # fmt: skip


# --- Networks --------------------------------------------------------------------------------------------------------


def solve_network(
    nodes: dict[str, float],
    pipes: list[tuple[str, str, str, float, float, float]],
    slack: str,
    p_slack_bar: float,
    t_c: float = 10.0,
) -> dict:
    """Steady flow in a network of pipes by Newton's method on squared pressures.

    `nodes` gives the injection in kg/s (demand negative); `pipes` are (id, from, to, km, mm, roughness mm).
    """
    names = list(nodes)
    at = {n: i for i, n in enumerate(names)}
    free = [i for i, n in enumerate(names) if n != slack]
    sq = np.full(len(names), p_slack_bar**2)
    sq[free] *= 0.98 - 0.001 * np.arange(len(free))
    inject = np.array([nodes[n] for n in names])
    k = np.array([gas.pipe_coefficient(L, d, e, 5.0, p_slack_bar, t_c) for _, _, _, L, d, e in pipes])
    a = np.array([at[f] for _, f, _, *_ in pipes])
    b = np.array([at[t] for _, _, t, *_ in pipes])
    worst, flow, message = math.inf, np.zeros(len(pipes)), ""
    for iteration in range(40):  # noqa: B007 - reported below
        for _ in range(60):
            drop = sq[a] - sq[b]
            root = np.sqrt((np.abs(drop) + 1e-8) / k)
            flow = np.sign(drop) * np.sqrt(np.abs(drop) / k)
            miss = inject.copy()
            np.subtract.at(miss, a, flow)
            np.add.at(miss, b, flow)
            worst = float(np.abs(miss[free]).max()) if free else 0.0
            if worst < 1e-10:
                break
            slope = root / (2 * (np.abs(drop) + 1e-8))
            j = np.zeros((len(names), len(names)))
            for x, y, s in zip(a, b, slope, strict=True):
                j[x, x] += s
                j[y, y] += s
                j[x, y] -= s
                j[y, x] -= s
            step = np.linalg.solve(j[np.ix_(free, free)], miss[free])
            factor = 1.0
            before = worst
            for _ in range(12):
                trial = sq.copy()
                trial[free] += factor * step
                dr = trial[a] - trial[b]
                fl = np.sign(dr) * np.sqrt(np.abs(dr) / k)
                m = inject.copy()
                np.subtract.at(m, a, fl)
                np.add.at(m, b, fl)
                if np.abs(m[free]).max() < before:
                    break
                factor /= 2
            sq = trial
        if sq.min() <= 1:
            return {"ok": False, "message": "The pressure falls to nothing: the pipes are too small for the flow"}
        pressure = np.sqrt(sq)
        new = np.array(
            [
                gas.pipe_coefficient(L, d, e, f, float((pressure[x] + pressure[y]) / 2), t_c)
                for (_, _, _, L, d, e), f, x, y in zip(pipes, flow, a, b, strict=True)
            ]
        )
        if np.abs(new / k - 1).max() < 1e-9:
            break
        k = new
    else:
        message = "Friction did not settle"
    if worst > 1e-6:
        return {"ok": False, "message": f"The flow equations did not converge (largest imbalance {worst:.1e} kg/s)"}
    slack_flow = float(-(inject.sum() - inject[at[slack]]))
    return {
        "ok": True,
        "message": message,
        "p_bar": dict(zip(names, pressure, strict=True)),
        "flow": {q[0]: float(f) for q, f in zip(pipes, flow, strict=True)},
        "imbalance": worst,
        "slack": slack_flow,
        "iterations": iteration + 1,
    }


class NetworkInput(StudyInput):
    p_supply_bar: float = Q(70.0, "bar", "Pressure held at the main source", gt=2, primary=True)
    electrolyser_percent: float = Q(
        100.0, "%", "Load of the electrolysers", ge=0, le=100, hints=("electrolyser", "load")
    )


@study("hydrogen.network", "Hydrogen network flow", agent="hydrogen", input=NetworkInput, needs_model=True, patterns=(r"hydrogen (network|grid|flow)", r"hydrogen pressures?"), examples=("Show the pressures in the hydrogen network",))  # fmt: skip
def network(ctx: Context, p: NetworkInput) -> StudyResult:
    """Pressures and flows in a network of hydrogen pipes in steady state, by Newton's method with real-gas properties."""
    system = ctx.model
    nodes, pipes = list(system.of(HydrogenNode)), list(system.of(HydrogenPipeline))
    if not nodes or not pipes:
        raise StudyError("The model needs hydrogen nodes and pipelines")
    inject = {n.id: -n.demand_kg_per_h / 3600 for n in nodes}
    made = {}
    for e in system.of(Electrolyser):
        if e.node in inject:
            made[e.id] = e.p_max_mw * p.electrolyser_percent / 100 * 1000 / e.kwh_per_kg / 3600
            inject[e.node] += made[e.id]
    stores = [s.node for s in system.of(HydrogenStore)]
    # The store closes the balance; without one, the node with the largest supply does.
    slack = stores[0] if stores else max(inject, key=lambda i: inject[i])
    linked, grown = {slack}, True
    while grown:
        grown = False
        for q in pipes:
            if (q.node_from in linked) != (q.node_to in linked):
                linked |= {q.node_from, q.node_to}
                grown = True
    cut = [i for i in inject if i not in linked]
    r = solve_network(
        {i: v for i, v in inject.items() if i in linked},
        [
            (q.id, q.node_from, q.node_to, q.length_km, q.diameter_mm, q.roughness_mm)
            for q in pipes
            if q.node_from in linked
        ],
        slack,
        p.p_supply_bar,
    )
    eng = engine(
        "genii-energy hydrogen", "Newton's method on squared pressures, Colebrook-White friction, CoolProp properties"
    )
    if not r["ok"]:
        return StudyResult(status="not_converged", engine=eng, summary=r["message"])
    checks = Checks()
    low = [n for n in nodes if n.id in linked and not n.p_min_bar <= r["p_bar"][n.id] <= n.p_max_bar]
    checks.add(
        "pressure",
        "Pressures within limits",
        not low,
        ", ".join(f"{n.name} {r['p_bar'][n.id]:.1f} bar" for n in low) or f"{len(linked)} nodes checked",
    )
    checks.add(
        "mass", "Mass is conserved at every node", r["imbalance"] < 1e-6, f"Largest imbalance {r['imbalance']:.1e} kg/s"
    )
    rows = []
    for q in pipes:
        if q.id not in r["flow"]:
            continue
        f = r["flow"][q.id]
        v = gas.velocity(abs(f), min(r["p_bar"][q.node_from], r["p_bar"][q.node_to]), q.diameter_mm)
        rows.append(
            {
                "id": q.id,
                "name": q.name,
                "from": system.get(q.node_from).name,
                "to": system.get(q.node_to).name,
                "kg_per_h": f * 3600,
                "mw": f * 3.6 * H2_LHV_KWH_PER_KG,
                "velocity_ms": v,
                "drop_bar": abs(r["p_bar"][q.node_from] - r["p_bar"][q.node_to]),
            }
        )
    fast = max((x["velocity_ms"] for x in rows), default=0.0)
    checks.limit("velocity", "Gas velocity", fast, 20.0, "m/s", warn=15.0)
    if cut:
        checks.add(
            "connected", "Every node is connected", False, ", ".join(system.get(i).name for i in cut), bad="warning"
        )
    demand = sum(n.demand_kg_per_h for n in nodes)
    supply = sum(made.values()) * 3600
    lowest = min(r["p_bar"], key=lambda i: r["p_bar"][i])
    order = sorted(r["p_bar"], key=lambda i: -r["p_bar"][i])
    return StudyResult(
        engine=eng, summary=f"Demand of {fmt(demand)} kg/h is met with {fmt(supply)} kg/h of production; {system.get(slack).name} {'takes' if r['slack'] < 0 else 'supplies'} {fmt(abs(r['slack'] * 3600))} kg/h to balance. The lowest pressure is {r['p_bar'][lowest]:.1f} bar at {system.get(lowest).name} and the highest velocity {fast:.1f} m/s.",
        kpis=[Kpi(key="demand_kg_h", label="Demand", value=demand, unit="kg/h"), Kpi(key="supply_kg_h", label="Production", value=supply, unit="kg/h"), Kpi(key="p_min_bar", label="Lowest pressure", value=r["p_bar"][lowest], unit="bar", note=system.get(lowest).name), Kpi(key="velocity_ms", label="Highest velocity", value=fast, unit="m/s")],
        tables=[Table(key="pipes", title="Pipelines", columns=cols(("name", "Pipeline"), ("from", "From"), ("to", "To"), ("kg_per_h", "Flow", "kg/h"), ("mw", "Energy flow", "MW"), ("velocity_ms", "Velocity", "m/s", 20), ("drop_bar", "Pressure drop", "bar")), rows=rows),
                Table(key="nodes", title="Nodes", columns=cols(("name", "Node"), ("p_bar", "Pressure", "bar"), ("inject", "Net supply", "kg/h")), rows=[{"id": i, "name": system.get(i).name, "p_bar": r["p_bar"][i], "inject": (inject[i] if i != slack else r["slack"]) * 3600} for i in order])],
        charts=[Chart(key="pressure", title="Pressure by node", x_label="Node", x=[system.get(i).name for i in order], y_label="Pressure", y_unit="bar", traces=[Trace(key="p", label="Pressure", values=[r["p_bar"][i] for i in order], style="points")])],
        checks=checks.items, assumptions=[f"{system.get(slack).name} holds {p.p_supply_bar:g} bar"], limitations=["Steady state without line pack changes"], data={"h2_nodes": {i: {"p_bar": v} for i, v in r["p_bar"].items()}, "h2_pipes": {x["id"]: {"kg_per_h": x["kg_per_h"], "velocity_ms": x["velocity_ms"]} for x in rows}},
    )  # fmt: skip


__all__ = ["solve_network"]
