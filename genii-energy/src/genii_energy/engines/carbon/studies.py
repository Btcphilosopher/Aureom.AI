"""Greenhouse gas accounts and pathways. Every factor keeps its source and boundary."""

from __future__ import annotations

from typing import Literal

import numpy as np

from genii_energy import catalogue as cat
from genii_energy.engines import finance as fin
from genii_energy.engines.lp import Programme
from genii_energy.fields import P, Q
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

F = cat.EMISSION_FACTORS


def factor_rows(keys: list[str]) -> Table:
    return Table(key="factors", title="Emission factors", columns=cols(("label", "Factor"), ("value", "Value"), ("unit", "Unit"), ("boundary", "Boundary"), ("source", "Source")), rows=[{"label": F[k].label, "value": F[k].value, "unit": F[k].unit, "boundary": F[k].boundary, "source": F[k].source} for k in dict.fromkeys(keys)])


class InventoryInput(StudyInput):
    gas_mwh: float = Q(50000.0, "MWh", "Natural gas burnt in a year", ge=0, hints=("gas",))
    diesel_mwh: float = Q(2000.0, "MWh", "Diesel burnt in a year", ge=0, hints=("diesel",))
    coal_mwh: float = Q(0.0, "MWh", "Coal burnt in a year", ge=0, hints=("coal",))
    process_t: float = P(0.0, "Process emissions in a year, tCO2e", ge=0)
    electricity_mwh: float = Q(80000.0, "MWh", "Electricity bought in a year", ge=0, primary=True)
    renewable_contract_percent: float = Q(30.0, "%", "Share of electricity with renewable certificates", ge=0, le=100, hints=("renewable", "certificates"))
    residual_factor: float = P(0.35, "Residual mix for the market-based figure, tCO2e/MWh", ge=0, advanced=True)
    steel_t: float = P(0.0, "Primary steel bought in a year, tonnes", ge=0)
    freight_ktkm: float = P(0.0, "Road freight bought in a year, thousand tonne-km", ge=0)
    factor_year: Literal["2025", "2026"] = P("2026", "Year of the UK electricity factors")


@study("carbon.inventory", "Emissions inventory by scope", agent="carbon", input=InventoryInput,
       patterns=(r"scope (1|2|3|one|two|three)", r"(carbon|emissions?|ghg|greenhouse) (footprint|inventory|account\w*|report)", r"\bemissions? (of|from) (our|a|the) (site|company|factory|organi[sz]ation)"),
       examples=("Calculate scope 1, 2 and 3 emissions for a site with 80 GWh of electricity and 50 GWh of gas",))  # fmt: skip
def inventory(ctx: Context, p: InventoryInput) -> StudyResult:
    """Scope 1, 2 and 3 emissions from activity data, with electricity by location and by market, and the source and boundary of every factor."""
    g, td = f"grid_gb_{p.factor_year}", f"grid_gb_td_{p.factor_year}"
    rows = [
        ("Natural gas", "1", p.gas_mwh, "MWh", "natural_gas"), ("Diesel", "1", p.diesel_mwh, "MWh", "diesel"), ("Coal", "1", p.coal_mwh, "MWh", "coal"),
        ("Electricity, location based", "2", p.electricity_mwh, "MWh", g), ("Electricity network losses", "3", p.electricity_mwh, "MWh", td), ("Supply of natural gas", "3", p.gas_mwh, "MWh", "gas_upstream"),
        ("Primary steel", "3", p.steel_t, "t", "steel_primary"), ("Road freight", "3", p.freight_ktkm, "1000 t km", "diesel_truck"),
    ]  # fmt: skip
    table = [{"item": label, "scope": scope, "activity": a, "unit": u, "factor": F[k].value, "emissions": a * F[k].value} for label, scope, a, u, k in rows if a]
    if p.process_t:
        table.append({"item": "Process", "scope": "1", "activity": p.process_t, "unit": "t", "factor": 1.0, "emissions": p.process_t})
    by = {s: sum(r["emissions"] for r in table if r["scope"] == s) for s in ("1", "2", "3")}
    market = p.electricity_mwh * (1 - p.renewable_contract_percent / 100) * p.residual_factor
    total = sum(by.values())
    if total <= 0:
        raise StudyError("Give at least one activity")
    checks = Checks()
    checks.add("sum", "Lines add up to the total", abs(sum(r["emissions"] for r in table) - total) < 1e-9 * total, f"{fmt(total)} t")
    return StudyResult(
        engine=engine("genii-energy carbon", "Activity data times emission factors, GHG Protocol scopes"), summary=f"Emissions are {fmt(total)} t of CO2e a year: {fmt(by['1'])} t in scope 1, {fmt(by['2'])} t in scope 2 by location and {fmt(by['3'])} t in the parts of scope 3 covered here. By market, scope 2 is {fmt(market)} t.",
        kpis=[Kpi(key="total_t", label="Total, location based", value=total, unit="tCO2e"), Kpi(key="scope1_t", label="Scope 1", value=by["1"], unit="tCO2e"), Kpi(key="scope2_t", label="Scope 2, by location", value=by["2"], unit="tCO2e"), Kpi(key="scope2_market_t", label="Scope 2, by market", value=market, unit="tCO2e"), Kpi(key="scope3_t", label="Scope 3, parts covered", value=by["3"], unit="tCO2e")],
        tables=[Table(key="lines", title="Emissions", columns=cols(("item", "Activity"), ("scope", "Scope"), ("activity", "Amount"), ("unit", "Unit"), ("factor", "Factor, tCO2e per unit"), ("emissions", "Emissions", "tCO2e")), rows=table), factor_rows([k for _, _, a, _, k in rows if a])],
        charts=[Chart(key="scopes", title="Emissions by scope", x_label="Scope", x=["Scope 1", "Scope 2", "Scope 3"], y_label="Emissions", y_unit="tCO2e", traces=[Trace(key="e", label="Emissions", values=[by["1"], by["2"], by["3"]], style="bar")])],
        checks=checks.items, assumptions=[f"Residual mix of {p.residual_factor:g} tCO2e/MWh for electricity without certificates"], limitations=["Scope 3 covers energy supply, steel and road freight only. The other categories need their own data"],
    )  # fmt: skip


class IntensityInput(StudyInput):
    start: str = P("2030-01-14", "First day", pattern=r"^\d{4}-\d{2}-\d{2}$")
    hours: int = Q(48, "h", "Length", ge=24, le=168, hints=("hours", "period"))
    use_model: bool = P(True, "Use the open model (a synthetic national fleet when there is none)")
    carbon_price: float = Q(60.0, "GBP/tCO2e", "Carbon price", ge=0, primary=True)
    seed: int = P(1, "Synthetic series", ge=0, advanced=True)


@study("carbon.grid_intensity", "Carbon intensity of electricity", agent="carbon", input=IntensityInput,
       patterns=(r"(grid )?carbon intensity", r"marginal emissions?", r"gco2|g/kwh", r"(cleanest|greenest|lowest carbon) (hours?|time)"), examples=("Show the hourly carbon intensity of our system and the cleanest hours",))  # fmt: skip
def intensity(ctx: Context, p: IntensityInput) -> StudyResult:
    """Average, marginal and lifecycle carbon intensity by hour from the least-cost operation of the open model or of a synthetic national fleet, and the cleanest hours. The marginal figure is the change of emissions when demand rises by 1 %."""
    from genii_energy.model.components import DistributionNetwork, Generator, Load, SolarFarm, WindFarm

    s = ctx.open_model
    notes, checks = [], Checks()
    if p.use_model and s is not None and any(s.of(Generator, WindFarm, SolarFarm)) and any(s.of(Load, DistributionNetwork)):
        from dataclasses import replace

        from genii_energy.engines.generation.dispatch import Options, solve
        from genii_energy.engines.generation.studies import supply_groups
        from genii_energy.engines.profiles import NOTE, series
        from genii_energy.model.components import ExternalGrid, HvdcLink

        ctx.uses(s)
        x = series(s, p.start, p.hours, p.seed)
        o = Options(commitment=False, carbon_price=p.carbon_price, network=False)
        a = solve(s, x, o)
        b = solve(s, replace(x, demand={k: 1.01 * v for k, v in x.demand.items()}), o)
        if not (a.ok and b.ok):
            return StudyResult(status="infeasible", engine=engine("PyPSA with HiGHS", "Least-cost dispatch", "pypsa"), summary=f"The model cannot be operated: {a.message or b.message}")
        grid = F["grid_gb_2026"].value

        def emissions(d) -> np.ndarray:
            out = np.zeros(p.hours)
            for g in s.of(Generator):
                if g.id in d.p:
                    out += d.p[g.id] * cat.FUELS.get(g.fuel, cat.FUELS["none"]).emission_t_per_mwh / g.efficiency
            for e in s.of(ExternalGrid, HvdcLink):
                if e.id in d.p:
                    out += np.maximum(d.p[e.id], 0) * grid
            return out

        ea, eb = emissions(a), emissions(b)
        gen = sum(np.maximum(v, 0) for k, v in a.p.items() if s.get(k).kind in ("generator", "wind_farm", "solar_farm", "external_grid", "hvdc_link"))
        average = 1000 * ea / np.maximum(gen, 1e-9)
        extra = b.demand - a.demand
        marginal = 1000 * (eb - ea) / np.maximum(extra, 1e-9)
        tech = {"Wind": "wind_offshore", "Solar": "solar_pv", "Nuclear": "nuclear", "Hydro": "hydro"}
        life = 1000 * ea
        for name, v in supply_groups(s, a).items():
            for word, key in tech.items():
                if word.lower() in name.lower():
                    life = life + 1000 * np.maximum(v, 0) * cat.LIFECYCLE[key].value
        lifecycle = life / np.maximum(gen, 1e-9)
        iso, eng = x.iso(), engine("PyPSA with HiGHS", "Least-cost dispatch at two levels of demand", "pypsa")
        notes = [NOTE, "Imports count at the DESNZ 2026 average factor"]
        load = a.demand
    else:
        from genii_energy.engines.markets.stack import Fleet, simulate

        m0, m1 = simulate(Fleet(carbon_price=p.carbon_price, seed=p.seed)), simulate(Fleet(carbon_price=p.carbon_price, seed=p.seed, peak_demand=50500))
        first = int((np.datetime64(f"2030-{p.start[5:]}") - np.datetime64("2030-01-01")).astype(int)) * 24
        w = np.arange(first, first + p.hours) % 8760
        gas = F["natural_gas"].value / 0.5
        ea, eb = m0.gas * gas + np.maximum(m0.interconnector, 0) * 0.15, m1.gas * gas + np.maximum(m1.interconnector, 0) * 0.15
        load = m0.demand[w]
        average = 1000 * ea[w] / load
        marginal = 1000 * (eb - ea)[w] / (m1.demand - m0.demand)[w]
        lifecycle = average + 1000 * (m0.wind[w] * cat.LIFECYCLE["wind_offshore"].value + m0.solar[w] * cat.LIFECYCLE["solar_pv"].value + 5000 * cat.LIFECYCLE["nuclear"].value) / load
        iso = [f"{np.datetime64('2030-01-01T00:00') + np.timedelta64(int(first + k), 'h')}Z" for k in range(p.hours)]
        eng = engine("genii-energy markets", "Merit order at two levels of demand")
        notes = ["Synthetic national fleet of British size: not measured data", "Gas plant at 50 % mean efficiency, imports at 150 g/kWh"]
    marginal = np.clip(marginal, 0, 2000)
    mean = float((average * load).sum() / load.sum())
    order = np.argsort(average, kind="stable")
    best = sorted(order[: max(3, p.hours // 8)].tolist())
    checks.add("range", "Average between zero and the dirtiest plant", 0 <= average.min() and average.max() < 1200, f"{fmt(float(average.min()))} to {fmt(float(average.max()))} g/kWh")
    checks.add("life", "Lifecycle at least the direct figure", bool((lifecycle >= average - 1e-6).all()), "Lifecycle factors add construction and fuel supply")
    return StudyResult(
        engine=eng, summary=f"Electricity carries {fmt(mean)} g of CO2e for each kWh on average, between {fmt(float(average.min()))} and {fmt(float(average.max()))}. One more kWh of demand adds {fmt(float(marginal.mean()))} g on average, because {'fossil plant or imports serve' if marginal.mean() > mean else 'clean plant with spare output often serves'} it.",
        kpis=[Kpi(key="average", label="Average intensity", value=mean, unit="gCO2e/kWh"), Kpi(key="marginal", label="Marginal intensity", value=float(marginal.mean()), unit="gCO2e/kWh"), Kpi(key="lifecycle", label="Lifecycle intensity", value=float((lifecycle * load).sum() / load.sum()), unit="gCO2e/kWh"), Kpi(key="cleanest", label="Cleanest hour", value=iso[int(order[0])][:16].replace("T", " ")), Kpi(key="emissions_t", label="Direct emissions in the period", value=float((average * load).sum()) / 1000, unit="tCO2e")],
        tables=[Table(key="clean", title="Cleanest hours", columns=cols(("time", "Hour"), ("average", "Average", "gCO2e/kWh"), ("marginal", "Marginal", "gCO2e/kWh")), rows=[{"time": iso[k][:16].replace("T", " "), "average": average[k], "marginal": marginal[k]} for k in best])],
        charts=[Chart(key="intensity", title="Carbon intensity", x_label="Time", x=iso, y_label="Intensity", y_unit="gCO2e/kWh", traces=[Trace(key="average", label="Average", values=average), Trace(key="marginal", label="Marginal", values=marginal), Trace(key="lifecycle", label="Lifecycle", values=lifecycle)])],
        checks=checks.items, assumptions=[*notes, "Combustion: IPCC 2006 factors, CO2 only. Lifecycle: IPCC AR5 medians"], limitations=["Average intensity is for reporting; the marginal figure is for decisions about demand"],
    )  # fmt: skip


class AvoidedInput(StudyInput):
    technology: Literal["wind_offshore", "wind_onshore", "solar_pv", "nuclear", "hydro", "tidal", "biomass", "ccgt"] = P("wind_offshore", "Technology")
    p_max_mw: float = Q(400.0, "MW", "Capacity", gt=0, primary=True)
    capacity_factor_percent: float | None = Q(None, "%", "Capacity factor (catalogue when empty)", gt=0, le=100, hints=("capacity factor",))
    life_years: int | None = P(None, "Life in years (catalogue when empty)", ge=1, le=100)
    average_now: float = Q(131.0, "gCO2e/kWh", "Average intensity of the grid now", ge=0, hints=("average",))
    marginal_now: float = Q(380.0, "gCO2e/kWh", "Marginal intensity of the grid now", ge=0, hints=("marginal",))
    years_to_clean: float = P(20, "Years until the grid is almost clean", gt=0, le=60)


@study("carbon.avoided", "Lifecycle and avoided emissions of a project", agent="carbon", input=AvoidedInput, patterns=(r"(co2|carbon|emissions?) .*(avoid|save|displace)", r"(avoid|save|displace)\w* .*(co2|carbon|emissions?)", r"avoided (emissions|carbon|co2)", r"(emissions?|carbon|co2) (saved|savings?|avoided)", r"life-?cycle (emissions|carbon|assessment)", r"carbon payback"), examples=("How much CO2 does a 400 MW offshore wind farm avoid?",))  # fmt: skip
def avoided(ctx: Context, p: AvoidedInput) -> StudyResult:
    """Lifecycle emissions of a plant, emissions avoided against the average and the marginal grid as the grid gets cleaner, and carbon payback."""
    t = cat.GENERATION[p.technology]
    life = p.life_years or t.life_years
    cf = (p.capacity_factor_percent or 100 * t.capacity_factor) / 100
    energy = p.p_max_mw * 8760 * cf
    own = cat.LIFECYCLE[p.technology].value
    years = np.arange(life)
    fall = np.maximum(1 - years / p.years_to_clean, 0.05)
    out = {}
    for name, now in (("average", p.average_now), ("marginal", p.marginal_now)):
        out[name] = energy * (now / 1000 * fall - own)
    build = 0.75 * own * energy * life if t.fuel == "none" or p.technology == "nuclear" else 0.02 * own * energy * life
    first = energy * p.marginal_now / 1000
    payback = build / first if first > 0 else None
    total = {k: float(v.sum()) for k, v in out.items()}
    flat = energy * life * (p.marginal_now / 1000 - own)
    checks = Checks()
    checks.add("flat", "A falling grid intensity gives less than today's intensity for ever", total["marginal"] <= flat + 1e-6, f"{fmt(total['marginal'] / 1e6)} Mt against {fmt(flat / 1e6)} Mt")
    return StudyResult(
        engine=engine("genii-energy carbon", "Lifecycle factors against a grid that gets cleaner"), summary=f"The plant makes {fmt(energy / 1e6)} TWh a year. Over {life} years it avoids {fmt(total['marginal'] / 1e6)} Mt of CO2e against marginal plant and {fmt(total['average'] / 1e6)} Mt against the average grid, after its own lifecycle emissions of {fmt(own * energy * life / 1e6)} Mt." + (f" The emissions of construction are paid back in {fmt(12 * payback)} months." if payback is not None and build else ""),
        kpis=[Kpi(key="avoided_marginal_mt", label="Avoided against marginal plant", value=total["marginal"] / 1e6, unit="MtCO2e"), Kpi(key="avoided_average_mt", label="Avoided against the average grid", value=total["average"] / 1e6, unit="MtCO2e"), Kpi(key="own_mt", label="Own lifecycle emissions", value=own * energy * life / 1e6, unit="MtCO2e"), Kpi(key="payback_months", label="Carbon payback", value=None if payback is None else 12 * payback, unit="months"), Kpi(key="energy_twh", label="Energy in a year", value=energy / 1e6, unit="TWh")],
        charts=[Chart(key="total", title="Emissions avoided so far", x_label="Year", x=(years + 1).tolist(), y_label="Avoided", y_unit="MtCO2e", traces=[Trace(key=k, label="Against marginal plant" if k == "marginal" else "Against the average grid", values=np.cumsum(v) / 1e6) for k, v in out.items()])],
        checks=checks.items, assumptions=[f"Lifecycle factor of {1000 * own:.0f} g/kWh: {cat.LIFECYCLE[p.technology].source}", f"The grid loses its emissions evenly over {p.years_to_clean:g} years, to 5 % of today", "Three quarters of the lifecycle emissions come before operation"], limitations=["Avoided emissions are an estimate against a case that does not happen; report them apart from the inventory"],
    )  # fmt: skip


MEASURES = [
    # key, label, scope it cuts, share of that part, £/t capital a year at 7 %, running £/t, first year, years to full use
    ("efficiency", "Energy efficiency", "all", 0.14, 45, -190, 0, 5), ("contracts", "Renewable supply contracts", "electricity", 0.55, 0, 22, 0, 3), ("solar", "Solar on site", "electricity", 0.12, 260, -330, 1, 4),
    ("heat_pump", "Heat pumps for low-temperature heat", "gas", 0.34, 95, -10, 1, 8), ("electric", "Electric heating at high temperature", "gas", 0.22, 60, 75, 3, 8), ("hydrogen", "Hydrogen for high temperature", "gas", 0.25, 55, 230, 5, 8),
    ("fleet", "Electric vehicles", "diesel", 0.95, 140, -120, 1, 7), ("capture", "Carbon capture", "process", 0.88, 75, 65, 6, 5),
]  # fmt: skip


class PathwayInput(StudyInput):
    electricity_t: float = P(10500.0, "Emissions from electricity now, tCO2e a year", ge=0)
    gas_t: float = P(10100.0, "Emissions from gas now, tCO2e a year", ge=0)
    diesel_t: float = P(530.0, "Emissions from vehicles and diesel now, tCO2e a year", ge=0)
    process_t: float = P(0.0, "Process emissions now, tCO2e a year", ge=0)
    target_percent: float = Q(90.0, "%", "Cut at the end", gt=0, le=100, primary=True, hints=("cut", "target", "reduction", "reduce"))
    years: int = Q(20, "year", "Years to the target", ge=3, le=40, primary=True)
    interim_percent: float | None = Q(None, "%", "Cut at half time (half of the target when empty)", ge=0, le=100, hints=("interim", "half"))
    grid_fall_percent: float = Q(6.0, "%", "Yearly fall of the grid's intensity", ge=0, le=50, hints=("grid",))
    discount_percent: float = Q(7.0, "%", "Discount rate", ge=0, le=30, hints=("discount",))


@study("carbon.pathway", "Decarbonisation pathway", agent="carbon", input=PathwayInput,
       patterns=(r"decarboni[sz]ation (pathway|plan|strategy|roadmap)", r"net[- ]zero (pathway|plan|strategy|roadmap|target)", r"(abatement|macc)", r"(cut|reduce|lower) (our |the )?(emissions|carbon)"), examples=("Find the cheapest pathway to cut our emissions by 90% in 20 years",))  # fmt: skip
def pathway(ctx: Context, p: PathwayInput) -> StudyResult:
    """Cheapest timing of eight kinds of measure that keeps yearly emissions below a falling limit, by linear programme, with an abatement cost curve and the marginal cost of the target."""
    base = {"electricity": p.electricity_t, "gas": p.gas_t, "diesel": p.diesel_t, "process": p.process_t}
    total = sum(base.values())
    if total <= 0:
        raise StudyError("Give the emissions of today")
    n = p.years
    years = np.arange(1, n + 1)
    half = p.interim_percent if p.interim_percent is not None else p.target_percent / 2
    limit = total * (1 - np.interp(years, [0, n / 2, n], [0, half, p.target_percent]) / 100)
    grid = (1 - p.grid_fall_percent / 100) ** years
    r = p.discount_percent / 100
    crf = fin.annuity(r, 20) / fin.annuity(0.07, 20)
    df = (1 + r) ** -years

    def solve(cap: np.ndarray) -> tuple | None:
        m = Programme()
        x, cost = {}, {}
        for key, _, part, share, capital, run, first, ramp in MEASURES:
            size = share * (total if part == "all" else base[part])
            # Emissions a full measure removes in each year; a cleaner grid leaves less to cut.
            cut = share * (sum(v * (grid if k == "electricity" else 1) for k, v in base.items()) if part == "all" else base[part] * (grid if part == "electricity" else np.ones(n)))
            c = size * (capital * crf + run)
            x[key] = m.var(key, n, hi=np.clip((years - first) / ramp, 0, 1) if size else 0, cost=c * df)
            cost[key] = (cut, c)
            m.add([(x[key][1:], 1), (x[key][:-1], -1)], lo=0)
        over = m.var("over", n, cost=5000 * df)
        # Measures on the same part work one after the other, so the sum is scaled to what is left.
        m.add([*[(x[k], cost[k][0]) for k in x], (over, 1)], lo=sum(v * (grid if k == "electricity" else 1) for k, v in base.items()) - cap)
        for part in ("electricity", "gas"):
            m.add([(x[k[0]], k[3]) for k in MEASURES if k[2] in (part, "all")], hi=1.0)
        q = m.solve()
        return (q, {k: q.x[v] for k, v in x.items()}, cost, q.x[over]) if q.ok else None

    got = solve(limit)
    if got is None:
        raise StudyError("The pathway could not be solved")
    q, use, cost, over = got
    idle = sum(v * (grid if k == "electricity" else 1) for k, v in base.items())
    left = idle - sum(use[k] * cost[k][0] for k in use)
    tighter = solve(limit - 0.01 * total)
    marginal = (tighter[0].objective - q.objective) / (0.01 * total * df.sum()) if tighter else None
    label = {m[0]: m[1] for m in MEASURES}
    rows = []
    for key, name, part, share, capital, run, first, _ in MEASURES:
        size = share * (total if part == "all" else base[part])
        if size <= 0:
            continue
        started = np.nonzero(use[key] > 1e-3)[0]
        rows.append({"measure": name, "unit": capital * crf + run, "potential": size, "use": 100 * float(use[key][-1]), "year": int(years[started[0]]) if started.size else None, "available": first, "cost": float(use[key][-1]) * cost[key][1] / 1e6})
    rows.sort(key=lambda z: z["unit"])
    end = float(left[-1])
    checks = Checks()
    miss = float(over.max())
    checks.add("target", "Limit kept in every year", miss < 1e-3 * total, "All years" if miss < 1e-3 * total else f"Up to {fmt(miss)} t above the limit in year {int(years[int(np.argmax(over))])}: the measures are not fast or large enough", bad="warning")
    checks.add("sum", "What is left is what the measures do not remove", bool((left >= -1e-6 * total).all()), f"{fmt(end)} t in the last year")
    names = {"electricity": "Electricity", "gas": "Gas", "diesel": "Vehicles", "process": "Process"}
    return StudyResult(
        engine=engine("SciPy with HiGHS", "Linear programme of measures by year", "scipy"), summary=f"The cheapest pathway brings emissions from {fmt(total)} to {fmt(end)} t of CO2e a year in {n} years, a cut of {100 * (1 - end / total):.0f} %. It costs {gbp(q.objective / 1e6 - float((5000 * df * over).sum()) / 1e6)}m in present value" + (f", and one more tonne would cost {gbp(marginal)}." if marginal is not None and miss < 1e-3 * total else "."),
        kpis=[Kpi(key="end_t", label="Emissions at the end", value=end, unit="tCO2e"), Kpi(key="cut_percent", label="Cut", value=100 * (1 - end / total), unit="%"), Kpi(key="cost_m", label="Present value of the cost", value=(q.objective - float((5000 * df * over).sum())) / 1e6, unit="£m"), Kpi(key="marginal", label="Cost of one more tonne", value=marginal if miss < 1e-3 * total else None, unit="GBP/tCO2e"), Kpi(key="grid_t", label="Fall from a cleaner grid alone", value=total - float(idle[-1]), unit="tCO2e")],
        tables=[Table(key="measures", title="Measures by cost", columns=cols(("measure", "Measure"), ("unit", "Cost", "GBP/tCO2e"), ("potential", "Potential today", "tCO2e"), ("use", "Used at the end", "%"), ("year", "First year"), ("cost", "Cost in the last year", "£m")), rows=rows)],
        charts=[Chart(key="wedges", title="Emissions and measures", x_label="Year", x=years.tolist(), y_label="Emissions", y_unit="tCO2e", traces=[Trace(key="left", label="Emissions left", values=left, style="area", stack=True), *[Trace(key=k, label=label[k], values=use[k] * cost[k][0], style="area", stack=True) for k in use if use[k].max() > 1e-3 and cost[k][0].max() > 0], Trace(key="limit", label="Limit", values=limit)]),
                Chart(key="macc", title="Abatement cost curve", x_label="Measure", x=[z["measure"] for z in rows], y_label="Cost", y_unit="GBP/tCO2e", traces=[Trace(key="c", label="Cost", values=[z["unit"] for z in rows], style="bar")], limits=[{"value": 0, "label": "Pays for itself"}])],
        checks=checks.items, assumptions=["Potential and cost of the measures are illustrative figures for a mixed industrial site", f"Parts: {', '.join(f'{names[k]} {fmt(v)} t' for k, v in base.items() if v)}", "The grid gets cleaner every year at the rate given"], limitations=["Interactions between measures on the same fuel are a simple cap on their sum"],
    )  # fmt: skip
