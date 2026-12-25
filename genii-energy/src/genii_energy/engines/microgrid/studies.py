"""Microgrid studies: operation with a separation from the grid, sizing and restart."""

from __future__ import annotations

from dataclasses import replace
from itertools import pairwise
from typing import Literal

import numpy as np

from genii_energy import catalogue as cat
from genii_energy.engines import finance as fin
from genii_energy.engines.balance.frequency import simulate as frequency
from genii_energy.engines.lp import Programme
from genii_energy.engines.microgrid.plant import Plant, Unit, balance_error, black_start, operate, survival
from genii_energy.engines.profiles import NOTE, demand_shape, pick, year_weather
from genii_energy.engines.renewables import solar as pvsolar
from genii_energy.engines.renewables import wind as wt
from genii_energy.engines.renewables.weather import wind_speed
from genii_energy.fields import P, Q
from genii_energy.model.components import (
    DistributionNetwork,
    ExternalGrid,
    Generator,
    Load,
    SolarFarm,
    Storage,
    WindFarm,
)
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

YEAR = 2030


class MicrogridInput(StudyInput):
    load_mw: float = Q(20.0, "MW", "Peak demand of the site", gt=0, le=2000, primary=True, hints=("load", "demand", "microgrid", "site"))
    sector: Literal["industrial", "commercial", "residential", "mixed", "data_centre"] = P("industrial", "Kind of demand")
    critical_percent: float = Q(40.0, "%", "Share of demand that must stay on", ge=0, le=100, hints=("critical", "essential"))
    solar_mw: float = Q(15.0, "MW", "Solar", ge=0, hints=("solar", "pv"))
    wind_mw: float = Q(0.0, "MW", "Wind", ge=0, hints=("wind",))
    battery_mw: float = Q(5.0, "MW", "Battery power", ge=0, hints=("battery", "storage"))
    battery_mwh: float | None = Q(None, "MWh", "Battery energy (four hours when empty)", ge=0, hints=("battery", "storage"))
    chp_mw: float = Q(0.0, "MW", "Combined heat and power, electrical", ge=0, hints=("chp", "combined heat", "cogeneration"))
    engine_mw: float = Q(0.0, "MW", "Diesel or gas engines", ge=0, hints=("diesel", "engine", "generator", "genset"))
    fuel_cell_mw: float = Q(0.0, "MW", "Hydrogen fuel cell", ge=0, hints=("fuel cell", "hydrogen"))
    ev_chargers: int = P(0, "Vehicle chargers of 7.4 kW", ge=0, le=50000, hints=("chargers",))
    grid_mw: float | None = Q(None, "MW", "Grid connection (a little above the peak when empty, 0 for off-grid)", ge=0, hints=("grid", "connection", "import"))
    response_percent: float = Q(5.0, "%", "Demand that can move within the day", ge=0, le=60, hints=("demand response", "flexible"))
    import_price: float = Q(110.0, "GBP/MWh", "Mean price of imported electricity", ge=0, primary=True)
    export_share: float = P(0.55, "Export price as a share of the import price", ge=0, le=1, advanced=True)


class SimulateInput(MicrogridInput):
    start: str = P("2030-01-14", "First day", pattern=r"^\d{4}-\d{2}-\d{2}$")
    hours: int = Q(168, "h", "Length", ge=24, le=744, hints=("simulate", "period", "over"))
    island_hours: int = Q(4, "h", "Separation from the grid", ge=0, le=168, primary=True, hints=("island", "outage", "blackout", "separation", "islanded"))
    island_start: int | None = P(None, "Hour of the separation (the hour with the highest demand when empty)", ge=0, le=743)
    seed: int = P(1, "Synthetic series", ge=0, advanced=True)


def _from_model(system, p: MicrogridInput) -> tuple[dict, dict[str, str]]:
    """Sizes and component ids of a model that is itself a microgrid."""
    loads, nets = list(system.of(Load)), list(system.of(DistributionNetwork))
    gens = [g for g in system.of(Generator) if not g.condenser]
    kind = lambda g: "chp" if g.technology == "chp" else "fuel_cell" if g.technology in ("fuel_cell", "hydrogen_turbine") else "engine"  # noqa: E731
    grid = list(system.of(ExternalGrid))
    size = {"load_mw": sum(x.p_mw for x in loads) + sum(d.p_peak_mw for d in nets), "solar_mw": sum(x.p_ac_mw for x in system.of(SolarFarm)), "wind_mw": sum(x.p_max_mw for x in system.of(WindFarm)), "battery_mw": sum(x.p_discharge_mw for x in system.of(Storage)), "battery_mwh": sum(x.e_mwh for x in system.of(Storage)), "grid_mw": sum(x.import_max_mw or 1e4 for x in grid)}
    for k in ("chp", "engine", "fuel_cell"):
        size[f"{k}_mw"] = sum(g.p_max_mw for g in gens if kind(g) == k)
    first = lambda items: next((x.id for x in items), "")  # noqa: E731
    ids = {"load": first(loads) or first(nets), "solar": first(system.of(SolarFarm)), "wind": first(system.of(WindFarm)), "battery": first(system.of(Storage)), "grid": first(grid)} | {k: first(g for g in gens if kind(g) == k) for k in ("chp", "engine", "fuel_cell")}
    if not size["load_mw"]:
        raise StudyError("The model has no demand")
    return size, {k: v for k, v in ids.items() if v}


SIZES = {"load_mw", "solar_mw", "wind_mw", "battery_mw", "battery_mwh", "chp_mw", "engine_mw", "fuel_cell_mw", "grid_mw"}


def resolve(ctx: Context, p: MicrogridInput) -> tuple[MicrogridInput, dict[str, str], list[str]]:
    """The inputs, with the sizes of the open model where none was given, when the model is of the size of a microgrid.

    A site demand that differs from the model's describes another site. The model then plays no part.
    """
    notes = []
    ids: dict[str, str] = {}
    s = ctx.open_model
    given = p.model_fields_set & SIZES
    site = sum(x.p_mw for x in s.of(Load)) + sum(d.p_peak_mw for d in s.of(DistributionNetwork)) if s else 0.0
    if s is not None and 0 < site <= 200 and ("load_mw" not in given or abs(p.load_mw - site) <= 0.01 * site):
        size, ids = _from_model(s, p)
        other = sorted(k for k in given if abs((getattr(p, k) or 0.0) - (size.get(k) or 0.0)) > 0.01 * max(size.get(k) or 0.0, 1e-6))
        if "battery_mw" in other and "battery_mwh" not in given and size["battery_mw"]:
            size["battery_mwh"] *= p.battery_mw / size["battery_mw"]  # The battery keeps its hours.
        elif "battery_mw" in other and "battery_mwh" not in given:
            del size["battery_mwh"]
        ctx.uses(s)
        p = p.model_copy(update={k: v for k, v in size.items() if k not in other})
        names = {k: str(MicrogridInput.model_fields[k].title or k).lower() for k in other}
        notes.append(f"Sizes are from the open model “{s.name}”" + (f", except for {', '.join(names.values())}" if other else ""))
    if p.battery_mwh is None:
        p = p.model_copy(update={"battery_mwh": 4 * p.battery_mw})
        if p.battery_mw:
            notes.append(f"Battery energy of {fmt(p.battery_mwh)} MWh: four hours, assumed")
    if p.grid_mw is None:
        p = p.model_copy(update={"grid_mw": 1.1 * p.load_mw})
        notes.append(f"Grid connection of {fmt(p.grid_mw)} MW: 10 % above the peak demand, assumed")
    return p, ids, notes


def units_of(p: MicrogridInput) -> list[Unit]:
    gas = cat.EMISSION_FACTORS["natural_gas"].value
    oil = cat.EMISSION_FACTORS["diesel"].value
    out = []
    if p.chp_mw:
        # 40 % to electricity and 42 % to heat that replaces a boiler of 90 %.
        fuel = (33 + 60 * gas) / 0.40
        out.append(Unit("chp", "Combined heat and power", p.chp_mw, fuel + 9 - 0.42 / 0.40 / 0.90 * (33 + 60 * gas) * 0.8, 1 / 0.40, gas / 0.40 - 0.8 * 0.42 / 0.40 / 0.90 * gas, 30, 4, 1.5))
    if p.fuel_cell_mw:
        out.append(Unit("fuel_cell", "Fuel cell", p.fuel_cell_mw, 6.0 * 1000 / (33.33 * 0.52) / 1 * 1.0 + 8, 1000 / (33.33 * 0.52), 0.0, 25, 5, 0.0, False))
    if p.engine_mw:
        out.append(Unit("engine", "Engine", p.engine_mw, (75 + 60 * oil) / 0.42 + 14, 1 / 0.42, oil / 0.42, 45, 1, 1.2))
    return out


def plant_of(p: MicrogridInput, ids: dict[str, str], seed: int = 1) -> tuple[Plant, np.ndarray]:
    """Hourly year of the site: demand, sun, wind and the import price."""
    from genii_energy.engines.profiles import price_shape

    weather = year_weather(YEAR, seed)
    factor = {"industrial": 0.68, "commercial": 0.45, "residential": 0.42, "mixed": 0.55, "data_centre": 0.85}[p.sector]
    demand = p.load_mw * demand_shape("data_centre" if p.sector == "data_centre" else p.sector, factor, YEAR, seed)
    demand = demand / demand.max() * p.load_mw
    sun = np.zeros(8760)
    if p.solar_mw:
        farm = SolarFarm(id="s", name="s", bus="b", p_ac_mw=p.solar_mw, p_dc_mw=1.2 * p.solar_mw)
        out = pvsolar.output_per_unit(farm, weather, 52.3, -1.0)["ac"]
        sun = p.solar_mw * np.asarray(out)
    wind = np.zeros(8760)
    if p.wind_mw:
        curve, _ = wt.farm_curve("onshore_3", max(1, round(p.wind_mw / 3)), 5.0, False)
        wind = p.wind_mw * np.interp(wind_speed(weather, 6.8, 2.0, 3), wt.SPEEDS, curve) / cat.TURBINES["onshore_3"].rated_mw
    ev = None
    if p.ev_chargers:
        hour = np.arange(8760) % 24
        ev = p.ev_chargers * 0.0074 * 0.35 * (np.exp(-((hour - 9) ** 2) / 6) + 0.8 * np.exp(-((hour - 18) ** 2) / 8))
    price = p.import_price * price_shape(YEAR, seed) * 0.6 + 0.4 * p.import_price
    return Plant(demand, p.critical_percent / 100, sun, wind, units_of(p), p.battery_mw, p.battery_mwh or 0.0, grid_in=p.grid_mw or 0.0, grid_out=p.grid_mw or 0.0, ev=ev, response=p.response_percent / 100, ids=ids), np.maximum(price, 0)


def _join(a: dict[str, np.ndarray], b: dict[str, np.ndarray], c: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
    return {k: np.concatenate([a[k], b[k], c[k]]) if a else np.concatenate([b[k], c[k]]) for k in b}


def run_with_island(plant: Plant, buy: np.ndarray, sell: np.ndarray, first: int, hours: int, start: int, length: int, keep: float) -> dict | None:
    """Plan without knowing of the separation, then operate the island from the charge left at that moment, then return."""
    normal = operate(plant, buy, sell, first=first, hours=hours, keep_mwh=keep)
    if not normal.ok:
        return None
    if length <= 0:
        return {"flows": normal.flows, "normal": normal, "island": None, "soc0": None}
    full = {k: v[:start] for k, v in normal.flows.items()}
    soc = float(normal["soc"][start - 1]) if start else float(normal["soc"][-1])
    w = slice(start, start + length)
    isl = operate(plant, buy[w], sell[w], first=first + start, hours=length, soc0=soc, island=np.ones(length))
    if not isl.ok:
        return None
    rest = hours - start - length
    parts = [full, isl.flows]
    if rest > 0:
        w = slice(start + length, hours)
        after = operate(plant, buy[w], sell[w], first=first + start + length, hours=rest, soc0=float(isl["soc"][-1]))
        if not after.ok:
            return None
        parts.append(after.flows)
    flows = {k: np.concatenate([q[k] for q in parts]) for k in isl.flows}
    return {"flows": flows, "normal": normal, "island": isl, "soc0": soc}


@study("microgrid.simulate", "Microgrid operation and islanding", agent="microgrid", input=SimulateInput,
       patterns=(r"(design|simulate|model|run|operate|build|create) .*micro-?grid", r"micro-?grid", r"island(ed|ing)?( mode| operation)?", r"off[- ]grid", r"resilience", r"digital twin of .*(site|microgrid|campus)"),
       examples=("Design a 20 MW industrial microgrid with 15 MW solar, 5 MW battery storage and a grid connection", "Simulate a 6 hour islanding of our microgrid"))  # fmt: skip
def simulate(ctx: Context, p: SimulateInput) -> StudyResult:
    """Least-cost operation of a site with its own sources, an unplanned separation from the grid, the frequency at that moment, unserved demand, and how long critical load survives from any hour of the year."""
    from datetime import date

    p, ids, notes = resolve(ctx, p)
    plant, price = plant_of(p, ids, p.seed)
    day = date.fromisoformat(p.start)
    first = (date(YEAR, day.month, min(day.day, 28)) - date(YEAR, 1, 1)).days * 24
    take = lambda v: pick(v, first, p.hours)  # noqa: E731
    local = replace(plant, demand=take(plant.demand), sun=take(plant.sun), wind=take(plant.wind), ev=None if plant.ev is None else take(plant.ev))
    buy, sell = take(price), take(price) * p.export_share
    off_grid = plant.grid_in <= 0
    length = p.hours if off_grid else min(p.island_hours, p.hours - 1)
    start = 0 if off_grid else p.island_start if p.island_start is not None else int(np.argmax(local.demand[: p.hours - length] if length else local.demand))
    start = min(start, p.hours - length)
    # Energy held back for a separation: critical demand for its length beyond what the units give, as far as the battery allows.
    firm = sum(u.p_mw for u in plant.units)
    room = (plant.soc_max - plant.soc_min) * plant.e_bat * plant.eta
    keep = 0.0 if off_grid else min(0.6 * room, max(0.0, p.critical_percent / 100 * float(local.demand.mean()) - firm) * length)
    if off_grid:
        s = operate(local, buy, sell, island=np.ones(p.hours))
        got = {"flows": s.flows, "normal": s, "island": s, "soc0": None} if s.ok else None
    else:
        got = run_with_island(local, buy, sell, 0, p.hours, start, length, keep)
    eng = engine("SciPy with HiGHS", "Linear programme by hour; the separation is not known beforehand", "scipy")
    if got is None:
        return StudyResult(status="failed", engine=eng, summary="The schedule could not be found")
    f = got["flows"]
    err = balance_error(local, type(got["normal"])(True, "", f))
    unserved, dark = float((f["shed"] + f["shed_critical"]).sum()), float(f["shed_critical"].sum())
    checks = Checks()
    checks.add("balance", "Supply equals use in every hour", err < 1e-6, f"Largest difference {err:.1e} MW")
    step = np.diff(np.concatenate([[got["soc0"] if off_grid and got["soc0"] else f["soc"][0]], f["soc"]]))[1:]
    tie = np.abs(step - (plant.eta * f["charge"] - f["discharge"] / plant.eta)[1:]).max() if p.hours > 1 else 0.0
    checks.add("storage", "Battery energy adds up", tie < 1e-6 * max(1, plant.e_bat), f"Largest difference {tie:.1e} MWh")
    checks.add("critical", "Critical demand stays on", dark < 1e-6, f"{fmt(dark)} MWh of critical demand lost" if dark > 1e-6 else "No critical demand is lost")
    if length:
        checks.add("other", "Other demand stays on", unserved - dark < 1e-6, f"{fmt(unserved - dark)} MWh of other demand is switched off", bad="warning")
    transient = None
    if length and not off_grid:
        imp = float(got["normal"]["import"][start] - got["normal"]["export"][start])
        online = [u for u in plant.units if got["normal"][u.key][start] > 1e-3 and u.synchronous]
        load_now = float(local.demand[start])
        shed_fast = float(f["shed"][start])  # Non-critical load that relays open at once.
        # A grid-forming inverter behaves like two seconds of inertia.
        energy = sum(u.inertia_s * u.p_mw * 1.1 for u in online) + 2.0 * plant.p_bat
        if energy <= 0:
            checks.add("form", "A source can hold voltage and frequency", False, "No battery or running engine: the site goes dark at the separation until it restarts")
        elif imp > 0:
            r = frequency(demand_mw=load_now - shed_fast, loss_mw=max(imp - shed_fast, 0.0), energy_mws=energy, governors=[{"p_mw": 0.0, "room_mw": u.p_mw - float(got["normal"][u.key][start]), "size_mw": u.p_mw, "droop": 0.04, "delay_s": 0.5} for u in online], fast=[{"p_mw": 0.0, "size_mw": plant.p_bat, "room_mw": plant.p_bat + float(got["normal"]["charge"][start] - got["normal"]["discharge"][start]), "delay_s": 0.1, "full_hz": 0.5, "deadband_hz": 0.015}] if plant.p_bat else [], seconds=30)
            transient = {"t": r["t"], "f": r["f"]}
            low = float(np.min(r["f"]))
            checks.add("frequency", "Frequency after the separation above 47.5 Hz", low > 47.5, f"Lowest {low:.2f} Hz after losing {fmt(imp)} MW of import, with {fmt(shed_fast)} MW of other demand opened at once", value=low)
        else:
            checks.add("frequency", "Separation while exporting", None, f"{fmt(-imp)} MW of export is lost, which sources reduce")
    held = keep if not off_grid else 0.5 * room
    hours_alive = survival(plant, held)
    share_ok = float((hours_alive >= max(length if not off_grid else 24, 1)).mean()) * 100
    marks = [1, 2, 4, 8, 12, 24, 48, 72]
    emissions = {u.key: float(f[u.key].sum()) * u.emission_t for u in plant.units}
    grid_t = float(f["import"].sum()) * cat.EMISSION_FACTORS["grid_gb_2026"].value
    cost_energy = float((f["import"] * buy).sum() - (f["export"] * sell).sum()) + sum(float(f[u.key].sum()) * u.cost for u in plant.units) + float(f["discharge"].sum()) * plant.wear
    total = float(f["load"].sum() + f["ev"].sum())
    only = float(((f["load"] + (local.ev if local.ev is not None else 0)) * buy).sum())
    used_res = float((f["solar"] + f["wind"]).sum())
    own = 100 * (1 - min(float(f["import"].sum()) / max(total - unserved, 1e-9), 1)) if total else 0
    names = {"import": "Grid import", "solar": "Solar", "wind": "Wind", **{u.key: u.label for u in plant.units}, "discharge": "Battery discharge"}
    iso = [f"{np.datetime64(f'{YEAR}-01-01T00:00') + np.timedelta64(first + k, 'h')}Z" for k in range(p.hours)]
    kpis = [Kpi(key="unserved_mwh", label="Demand not served", value=unserved, unit="MWh", tone="critical" if dark > 1e-6 else "warning" if unserved > 1e-6 else "good"), Kpi(key="own_percent", label="Supplied by the site", value=own, unit="%"), Kpi(key="cost_gbp", label="Operating cost", value=cost_energy, unit="GBP"), Kpi(key="saving_gbp", label="Saving against grid only", value=only - cost_energy, unit="GBP"), Kpi(key="survival_percent", label="Hours of the year from which critical load survives", value=share_ok, unit="%", note=f"for {length if not off_grid else 24} hours"), Kpi(key="emissions_t", label="Emissions", value=grid_t + sum(emissions.values()), unit="tCO2e"), Kpi(key="curtailed_mwh", label="Curtailed", value=float(f["available"].sum()) - used_res, unit="MWh")]
    sources = [{"source": names[k], "energy": float(f[k].sum()), "peak": float(f[k].max()), "share": 100 * float(f[k].sum()) / max(sum(float(f[j].sum()) for j in names), 1e-9)} for k in names if f[k].max() > 1e-6]
    charts = [
        Chart(key="dispatch", title="Supply by source", x_label="Time", x=iso, y_label="Power", y_unit="MW", traces=[Trace(key=k, label=names[k], values=f[k], style="area", stack=True) for k in names if f[k].max() > 1e-6] + [Trace(key="load", label="Demand", values=f["load"] + f["ev"], style="line")]),
        *([Chart(key="soc", title="Energy in the battery", x_label="Time", x=iso, y_label="Energy", y_unit="MWh", traces=[Trace(key="soc", label="Energy", values=f["soc"], style="area")], limits=[{"value": plant.e_bat * plant.soc_max, "label": "Upper limit"}, {"value": plant.e_bat * plant.soc_min, "label": "Lower limit"}])] if plant.e_bat else []),
        Chart(key="survival", title="Chance that critical load survives", x_label="Length of the separation", x_unit="h", x=marks, y_label="Share of all starting hours", y_unit="%", traces=[Trace(key="s", label="Critical load stays on", values=[100 * float((hours_alive >= h).mean()) for h in marks])]),
        *([Chart(key="frequency", title="Frequency after the separation", x_label="Time", x_unit="s", x=transient["t"][::20], y_label="Frequency", y_unit="Hz", traces=[Trace(key="f", label="Frequency", values=transient["f"][::20])], limits=[{"value": 47.5, "label": "Lower limit"}])] if transient else []),
    ]  # fmt: skip
    by_id = {}
    for k, key in {"load": "load", "solar": "solar", "wind": "wind", "grid": "import", **{u.key: u.key for u in plant.units}}.items():
        if k in ids:
            by_id[ids[k]] = f[key]
    if "battery" in ids:
        by_id[ids["battery"]] = f["discharge"] - f["charge"]
    when = f"The site is off the grid for all {p.hours} hours." if off_grid else f"The grid is lost for {length} hours from {iso[start][:16].replace('T', ' ')}." if length else "The grid stays connected."
    lost = "Critical demand stays on" if dark < 1e-6 else f"{fmt(dark)} MWh of critical demand is lost"
    return StudyResult(
        engine=eng, title="Microgrid operation" + (" and islanding" if length else ""),
        summary=f"{when} {lost}" + (f" and {fmt(unserved - dark)} MWh of other demand is switched off." if unserved - dark > 1e-6 else ".") + f" Over the period the site's own sources supply {own:.0f} % of the demand served. Operation costs {gbp(cost_energy)}, against {gbp(only)} for the full demand from the grid alone. Critical load survives {length if not off_grid else 24} hours from {share_ok:.0f} % of all hours in the year.",
        kpis=kpis, tables=[Table(key="sources", title="Energy by source", columns=cols(("source", "Source"), ("energy", "Energy", "MWh"), ("peak", "Highest", "MW"), ("share", "Share", "%")), rows=sources)], charts=charts, checks=checks.items,
        assumptions=[*notes, NOTE, f"{fmt(keep)} MWh stays in the battery for a separation" if keep else "No energy is held back for a separation", "Engines run on diesel at £75/MWh, combined heat and power on gas at £33/MWh with 80 % of its heat used, hydrogen at £6/kg", "Grid electricity: DESNZ 2026 average factor"],
        limitations=["One busbar without cable limits; use a power flow for voltages", "The return of the grid is known once the separation has begun"],
        data={"index": iso, "p_mw": {k: list(v) for k, v in by_id.items()}, "soc_mwh": {ids["battery"]: list(f["soc"])} if "battery" in ids else {}, "price": list(buy), "demand_mw": list(f["load"]), "unserved_mw": list(f["shed"] + f["shed_critical"]), "island": [start, start + length]},
    )  # fmt: skip


class DesignInput(StudyInput):
    load_mw: float = Q(20.0, "MW", "Peak demand of the site", gt=0, le=2000, primary=True, hints=("load", "demand", "microgrid", "site"))
    sector: Literal["industrial", "commercial", "residential", "mixed", "data_centre"] = P("industrial", "Kind of demand")
    critical_percent: float = Q(40.0, "%", "Share of demand that must stay on", ge=0, le=100, hints=("critical", "essential"))
    autonomy_hours: int = Q(8, "h", "Hours without the grid that critical load must survive", ge=0, le=72, primary=True, hints=("autonomy", "outage", "island", "without"))
    grid_mw: float | None = Q(None, "MW", "Grid connection (a little above the peak when empty, 0 for off-grid)", ge=0, hints=("grid", "connection"))
    import_price: float = Q(110.0, "GBP/MWh", "Mean price of imported electricity", ge=0, primary=True)
    carbon_price: float = Q(60.0, "GBP/tCO2e", "Carbon price", ge=0)
    solar_max_mw: float = Q(40.0, "MW", "Room for solar", ge=0, hints=("solar",))
    wind_max_mw: float = Q(15.0, "MW", "Room for wind", ge=0, hints=("wind",))
    allow_engines: bool = P(True, "Diesel engines are allowed")
    discount_percent: float = Q(7.0, "%", "Discount rate", ge=0, le=30, hints=("discount",))
    seed: int = P(1, "Synthetic series", ge=0, advanced=True)


@study("microgrid.design", "Microgrid sizing", agent="microgrid", input=DesignInput,
       patterns=(r"(size|optimi[sz]e|optimal|best|cheapest) .*micro-?grid", r"micro-?grid .*(siz\w+|optimi[sz]\w+)", r"how much (solar|battery|storage) .*(site|microgrid|campus|factory)"), examples=("Find the cheapest microgrid for a 20 MW site that survives 12 hours without the grid",))  # fmt: skip
def design(ctx: Context, p: DesignInput) -> StudyResult:
    """Capacities of solar, wind, battery and engines with the lowest yearly cost, such that critical load survives a loss of the grid of the given length starting at any hour. Linear programme over eight weeks spread across the year."""
    base = MicrogridInput(load_mw=p.load_mw, sector=p.sector, critical_percent=p.critical_percent, solar_mw=1, wind_mw=1, battery_mw=0, grid_mw=p.grid_mw, import_price=p.import_price)
    plant, price = plant_of(base, {}, p.seed)
    weeks = [k * 6.5 for k in range(8)]
    pickh = np.concatenate([np.arange(168) + int(w * 7) * 24 for w in weeks]) % 8760
    n, scale = len(pickh), 8760 / (8 * 168)
    load, sun, wind, buy = plant.demand[pickh], plant.sun[pickh], plant.wind[pickh], price[pickh]
    peak = int(np.argmax(plant.demand))
    r = p.discount_percent / 100
    grid = 1.1 * p.load_mw if p.grid_mw is None else p.grid_mw
    li = cat.STORAGE["lithium_ion"]
    tech = {k: cat.GENERATION[k] for k in ("solar_pv", "wind_onshore")}
    yearly = {k: 1000 * (t.capex_gbp_per_kw * 1.1 * fin.annuity(r, t.life_years) + t.fixed_opex_gbp_per_kw_year) for k, t in tech.items()}
    c_p, c_e = 1000 * (li.capex_gbp_per_kw * fin.annuity(r, 15) + li.fixed_opex_gbp_per_kw_year), 1000 * li.capex_gbp_per_kwh * fin.annuity(r, 15)
    oil = cat.EMISSION_FACTORS["diesel"].value
    engine_mwh, c_eng = (75 + p.carbon_price * oil) / 0.42 + 14, 1000 * (480 * fin.annuity(r, 20) + 12)
    eta, crit = 0.94, p.critical_percent / 100

    def best(autonomy: int, own: bool = True) -> tuple | None:
        m = Programme()
        pv, wd = m.var("pv", 1, hi=p.solar_max_mw if own else 0, cost=yearly["solar_pv"]), m.var("wd", 1, hi=p.wind_max_mw if own else 0, cost=yearly["wind_onshore"])
        bp, be = m.var("bp", 1, hi=np.inf if own else 0, cost=c_p), m.var("be", 1, hi=np.inf if own else 0, cost=c_e)
        en = m.var("en", 1, hi=np.inf if own and p.allow_engines else 0, cost=c_eng)
        imp, exp = m.var("imp", n, hi=grid, cost=buy * scale), m.var("exp", n, hi=grid, cost=-0.55 * buy * scale)
        g = m.var("g", n, cost=engine_mwh * scale)
        ch, di = m.var("ch", n, cost=0.01), m.var("di", n, cost=9 * scale)
        s = m.var("s", n)
        cut = m.var("cut", n)
        lost = m.var("lost", n, cost=20000 * scale)
        m.add([(imp, 1), (exp, -1), (g, 1), (di, 1), (ch, -1), (pv, sun), (wd, wind), (cut, -1), (lost, 1)], load, load)
        m.add([(g, 1), (en, -1.0)], hi=0)
        m.add([(ch, 1), (bp, -1.0)], hi=0)
        m.add([(di, 1), (bp, -1.0)], hi=0)
        m.add([(s, 1), (be, -0.95)], hi=0)
        m.add([(s, 1), (be, -0.08)], lo=0)
        prev = np.arange(n).reshape(8, 168)
        prev = np.roll(prev, 1, axis=1).ravel()  # Each week ends as it began.
        m.add([(s, 1), (s[prev], -1), (ch, -eta), (di, 1 / eta)], 0, 0)
        m.add([(be, 1), (bp, -0.5)], lo=0)
        if autonomy and own:
            # From every hour and for every shorter time too: stored energy, engines, sun and wind cover the critical energy.
            for span in sorted({k for k in (1, 2, 4, 8, 12, 18, 24, 36, 48, 72) if k < autonomy} | {autonomy}):
                ahead = (np.arange(n)[:, None] + np.arange(span)[None, :]) % n
                m.add([(s, eta), (be, -0.08 * eta), (en, float(span)), (pv, 0.8 * sun[ahead].sum(axis=1)), (wd, 0.8 * wind[ahead].sum(axis=1))], lo=crit * load[ahead].sum(axis=1))
            m.add([(bp, 1), (en, 1)], lo=1.05 * crit * float(plant.demand[peak]))
        q = m.solve()
        if not q.ok:
            return None
        v = {k: q.x[at] for k, at in m.blocks.items()}
        return q.objective, {k: abs(float(v[k][0])) for k in ("pv", "wd", "bp", "be", "en")}, v

    got = best(p.autonomy_hours)
    eng = engine("SciPy with HiGHS", "Linear programme of capacity and operation over eight weeks", "scipy")
    if got is None:
        return StudyResult(status="infeasible", engine=eng, summary="No design meets the autonomy with the room and sources allowed")
    cost, size, v = got
    lone = best(0, own=False)
    grid_only = lone[0] if lone else None
    free = best(0)
    sweep = [(h, best(h)) for h in (0, 4, 12, 24, 48)]
    chosen = MicrogridInput(load_mw=p.load_mw, sector=p.sector, critical_percent=p.critical_percent, solar_mw=size["pv"], wind_mw=size["wd"], battery_mw=size["bp"], battery_mwh=size["be"], engine_mw=size["en"], grid_mw=grid, import_price=p.import_price)
    full, _ = plant_of(chosen, {}, p.seed)
    held = min(max(0.0, float((v["s"].min() - 0.08 * size["be"]) * eta)), 1e9)
    alive = survival(full, held if held > 0 else 0.0)
    alive_ok = 100 * float((alive >= p.autonomy_hours).mean()) if p.autonomy_hours else 100.0
    unmet = float(v["lost"].sum()) * scale
    capex = (size["pv"] * tech["solar_pv"].capex_gbp_per_kw * 1.1 + size["wd"] * tech["wind_onshore"].capex_gbp_per_kw * 1.1 + size["bp"] * li.capex_gbp_per_kw + size["be"] * li.capex_gbp_per_kwh + size["en"] * 480) / 1000
    checks = Checks()
    checks.add("served", "All demand is served in normal operation", unmet < 1e-3, f"{fmt(unmet)} MWh a year")
    if p.autonomy_hours:
        checks.add("autonomy", f"Critical load survives {p.autonomy_hours} hours from the lowest charge", alive_ok > 95, f"From {alive_ok:.0f} % of the hours of a whole year, tested hour by hour", bad="warning")
    if lone and free:
        costs = [q[0] for _, q in sweep if q]
        checks.add("order", "More autonomy never costs less", all(b >= a - 1e-3 * a for a, b in pairwise(costs)), f"{gbp(costs[0] / 1e6)}m a year without autonomy, {gbp(costs[-1] / 1e6)}m with {[h for h, q in sweep if q][-1]} hours")
    rows = [{"item": "Solar", "size": size["pv"], "unit": "MW"}, {"item": "Wind", "size": size["wd"], "unit": "MW"}, {"item": "Battery power", "size": size["bp"], "unit": "MW"}, {"item": "Battery energy", "size": size["be"], "unit": "MWh"}, {"item": "Engines", "size": size["en"], "unit": "MW"}, {"item": "Grid connection", "size": grid, "unit": "MW"}]
    diff = None if grid_only is None else grid_only - cost
    return StudyResult(
        engine=eng, summary=f"The cheapest design has {fmt(size['pv'])} MW of solar, {fmt(size['wd'])} MW of wind, a {fmt(size['bp'])} MW / {fmt(size['be'])} MWh battery and {fmt(size['en'])} MW of engines, for {gbp(capex)}m. It costs {gbp(cost / 1e6)}m a year" + (f", against {gbp(grid_only / 1e6)}m from the grid alone" if grid_only and unmet < 1 else "") + f", and keeps critical load on for {p.autonomy_hours} hours without the grid.",
        kpis=[Kpi(key="cost_m", label="Cost in a year", value=cost / 1e6, unit="£m"), Kpi(key="capex_m", label="Investment", value=capex, unit="£m"), Kpi(key="solar_mw", label="Solar", value=size["pv"], unit="MW"), Kpi(key="wind_mw", label="Wind", value=size["wd"], unit="MW"), Kpi(key="battery_mw", label="Battery power", value=size["bp"], unit="MW"), Kpi(key="battery_mwh", label="Battery energy", value=size["be"], unit="MWh"), Kpi(key="engine_mw", label="Engines", value=size["en"], unit="MW"), *([Kpi(key="saving_m", label="Saving in a year", value=diff / 1e6, unit="£m")] if diff is not None else [])],
        tables=[Table(key="design", title="Design", columns=cols(("item", "Part"), ("size", "Size"), ("unit", "Unit")), rows=rows), Table(key="autonomy", title="Cost of autonomy", columns=cols(("hours", "Autonomy", "h"), ("cost", "Cost in a year", "£m"), ("bp", "Battery", "MW"), ("be", "Battery", "MWh"), ("en", "Engines", "MW"), ("pv", "Solar", "MW"), ("wd", "Wind", "MW")), rows=[{"hours": h, "cost": q[0] / 1e6, **{k: q[1][k] for k in ("bp", "be", "en", "pv", "wd")}} for h, q in sweep if q])],
        charts=[Chart(key="autonomy", title="Cost of autonomy", x_label="Hours without the grid", x_unit="h", x=[h for h, q in sweep if q], y_label="Cost in a year", y_unit="£m", traces=[Trace(key="c", label="Cost", values=[q[0] / 1e6 for _, q in sweep if q])])],
        checks=checks.items, assumptions=[NOTE, "Solar and wind cost 10 % more than large plants", "Sun and wind count for 80 % of their output when planning for a separation", cat.ILLUSTRATIVE], limitations=["Eight weeks stand for the year", "Capacities are continuous; choose the next standard size"],
    )  # fmt: skip


class BlackStartInput(MicrogridInput):
    hour: int = P(12, "Hour of the day", ge=0, le=23)
    month: int = P(1, "Month", ge=1, le=12)
    soc_percent: float = Q(60.0, "%", "Charge of the battery at the start", ge=0, le=100, hints=("charge", "soc"))
    blocks: int = P(8, "Load blocks", ge=1, le=60)
    grid_returns_min: int | None = P(90, "Minutes until the grid is back (empty: it stays away)", ge=5, le=179)


@study("microgrid.black_start", "Black start", agent="microgrid", input=BlackStartInput, patterns=(r"black[- ]?start", r"restor\w+ .*(supply|power|load|microgrid)", r"restart from (black|dead)"), examples=("Simulate a black start of a 20 MW microgrid with a 5 MW battery",))  # fmt: skip
def restart(ctx: Context, p: BlackStartInput) -> StudyResult:
    """Minute-by-minute restart of a dead site: which source forms the voltage, how load returns in blocks with cold pick-up, when engines, sun and grid join, and the battery charge."""
    q, ids, notes = resolve(ctx, p)
    plant, _ = plant_of(q, ids)
    at = (np.datetime64(f"{YEAR}-{p.month:02d}-15") - np.datetime64(f"{YEAR}-01-01")).astype(int) * 24 + p.hour
    e0 = p.soc_percent / 100 * plant.e_bat
    r = black_start(plant, int(at), e0, p.blocks, p.grid_returns_min if plant.grid_in else None)
    x = list(range(180))
    checks = Checks()
    checks.add("critical", "Critical load returns without the grid", r["critical_min"] is not None and (p.grid_returns_min is None or not plant.grid_in or r["critical_min"] < p.grid_returns_min), f"After {r['critical_min']} minutes" if r["critical_min"] is not None else "It does not return within three hours", bad="fail" if r["critical_min"] is None else "warning")
    dropped = [e for e in r["log"] if "dropped" in e["event"]]
    checks.add("stable", "No block is dropped again", not dropped, f"{len(dropped)} dropped")
    if plant.e_bat:
        checks.add("soc", "The battery stays above its lower limit", float(r["soc"].min()) >= plant.soc_min * plant.e_bat - 0.02 * plant.e_bat, f"Lowest {100 * float(r['soc'].min()) / plant.e_bat:.0f} %")
    text = f"Critical load is back after {r['critical_min']} minutes" if r["critical_min"] is not None else "The critical load cannot be restored within three hours"
    if not r["ok"] and not r["supply"]:
        text = r["log"][0]["event"]
    names = {"battery": "Battery", "sun_wind": "Solar and wind", "grid": "Grid", **{u.key: u.label for u in plant.units}}
    return StudyResult(
        engine=engine("genii-energy microgrid", "Sequential simulation in steps of one minute"),
        summary=text + (f" and all load after {r['full_min']} minutes." if r["full_min"] is not None else ". The rest of the load does not return within three hours." if r["ok"] else "."),
        kpis=[Kpi(key="critical_min", label="Critical load back", value=r["critical_min"], unit="min"), Kpi(key="full_min", label="All load back", value=r["full_min"], unit="min"), Kpi(key="restored_mw", label="Load after three hours", value=float(r["restored"][-1]), unit="MW")],
        tables=[Table(key="log", title="Sequence", columns=cols(("minute", "Minute"), ("event", "Event")), rows=r["log"])],
        charts=[Chart(key="supply", title="Supply during the restart", x_label="Time", x_unit="min", x=x, y_label="Power", y_unit="MW", traces=[Trace(key=k, label=names[k], values=np.maximum(v, 0), style="area", stack=True) for k, v in r["supply"].items() if v.max() > 1e-6]), *([Chart(key="soc", title="Energy in the battery", x_label="Time", x_unit="min", x=x, y_label="Energy", y_unit="MWh", traces=[Trace(key="soc", label="Energy", values=r["soc"])])] if plant.e_bat and r["supply"] else [])],
        checks=checks.items, assumptions=[*notes, "A block draws 1.5 times its load when it returns and settles with a time constant of 15 minutes", "Inverters connect after five minutes of steady voltage", NOTE], limitations=["Inrush of transformers and motor starts need a study of the real switchgear"],
    )  # fmt: skip
