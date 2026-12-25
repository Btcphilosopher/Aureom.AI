"""Balance of a system over days: operating scenarios, calm spells and adequacy."""

from __future__ import annotations

import math
from typing import Literal

import numpy as np

from genii_energy.engines.generation.dispatch import Options, solve
from genii_energy.engines.generation.studies import (
    ENGINE_METHOD,
    LIMITS,
    dispatch_charts,
    dispatch_checks,
    dispatch_data,
    dispatch_kpis,
    supply_groups,
)
from genii_energy.engines.profiles import NOTE, series
from genii_energy.fields import P, Q
from genii_energy.model.components import (
    DistributionNetwork,
    ExternalGrid,
    Generator,
    HvdcLink,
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


class SnapshotInput(StudyInput):
    load_percent: float = Q(80.0, "%", "Demand, share of peak", gt=0, le=300, hints=("load", "demand"), primary=True)
    wind_percent: float = Q(45.0, "%", "Wind output, share of capacity", ge=0, le=100, hints=("wind",))
    solar_percent: float = Q(10.0, "%", "Solar output, share of capacity", ge=0, le=100, hints=("solar",))
    carbon_price: float = Q(60.0, "GBP/tCO2e", "Carbon price", ge=0, primary=True)


@study("balance.snapshot", "Balance of the system now", agent="balance", input=SnapshotInput, needs_model=True,
       patterns=(r"(system|supply|energy|grid) balance", r"(demand|generation) (and|versus|vs) (generation|demand|supply)", r"balance (the )?(system|grid|supply)", r"reserve margin"), examples=("Show the balance of demand and generation",))  # fmt: skip
def snapshot(ctx: Context, p: SnapshotInput) -> StudyResult:
    """Demand, generation, reserve and margin at one instant, by merit order, with the largest loss the system must cover."""
    from genii_energy.engines.generation.studies import group_of
    from genii_energy.engines.grid.operating_point import operating_point

    system = ctx.model
    op = operating_point(
        system,
        load=p.load_percent / 100,
        wind=p.wind_percent / 100,
        solar=p.solar_percent / 100,
        carbon_price=p.carbon_price,
        use_set_points=False,
    )
    groups: dict[str, float] = {}
    largest, largest_name, reserve = 0.0, "", 0.0
    firm = 0.0
    for c in system.of(Generator, WindFarm, SolarFarm, Storage, HvdcLink):
        mw = op.p_mw.get(c.id, 0.0)
        groups[group_of(c)] = groups.get(group_of(c), 0.0) + mw
        if mw > largest:
            largest, largest_name = mw, c.name
        if isinstance(c, Generator) and not c.condenser:
            firm += c.p_max_mw * c.availability
            if mw > 0:
                reserve += c.p_max_mw - mw
        if isinstance(c, Storage):
            firm += c.p_discharge_mw * min(1.0, c.hours / 4)
            reserve += c.p_discharge_mw - mw
    grids = sum(x.import_max_mw for x in system.of(ExternalGrid))
    gap = -op.balance_mw
    if any(system.of(ExternalGrid)):
        groups["Import"] = groups.get("Import", 0.0) + gap
    peak = sum(x.p_mw for x in system.of(Load)) + sum(d.p_peak_mw for d in system.of(DistributionNetwork))
    checks = Checks()
    unmet = max(0.0, gap - grids)
    checks.add(
        "balance",
        "Demand is covered",
        unmet < 1e-6,
        f"{fmt(unmet)} MW short" if unmet > 1e-6 else f"{fmt(op.demand_mw)} MW of demand",
    )
    checks.add(
        "reserve",
        "Reserve covers the largest loss",
        reserve + max(grids - gap, 0) >= largest,
        f"{fmt(reserve)} MW local reserve and {fmt(max(grids - gap, 0))} MW of import headroom against {fmt(largest)} MW ({largest_name})",
        bad="warning",
    )
    checks.add(
        "margin",
        "Firm capacity covers the peak",
        firm + grids >= peak,
        f"{fmt(firm)} MW firm and {fmt(grids)} MW import against {fmt(peak)} MW",
        bad="warning",
    )
    rows = [{"group": g, "mw": v, "share": 100 * v / op.demand_mw if op.demand_mw else None} for g, v in groups.items()]
    return StudyResult(
        engine=engine("genii-energy", "Merit order at one instant"), summary=f"Demand is {fmt(op.demand_mw)} MW and local generation {fmt(op.generation_mw)} MW. The external grid {'supplies' if gap >= 0 else 'takes'} {fmt(abs(gap))} MW. The largest single loss is {largest_name} at {fmt(largest)} MW.",
        kpis=[Kpi(key="demand_mw", label="Demand", value=op.demand_mw, unit="MW"), Kpi(key="generation_mw", label="Local generation", value=op.generation_mw, unit="MW"), Kpi(key="import_mw", label="Net import", value=gap, unit="MW"), Kpi(key="reserve_mw", label="Local reserve", value=reserve, unit="MW"), Kpi(key="largest_loss_mw", label="Largest single loss", value=largest, unit="MW", note=largest_name), Kpi(key="margin_percent", label="Firm margin over the peak", value=100 * (firm + grids - peak) / peak if peak else None, unit="%")],
        tables=[Table(key="mix", title="Supply", columns=cols(("group", "Source"), ("mw", "Power", "MW"), ("share", "Share of demand", "%")), rows=rows)],
        charts=[Chart(key="mix", title="Supply by source", x_label="Source", x=list(groups), y_label="Power", y_unit="MW", traces=[Trace(key="mw", label="Power", values=list(groups.values()), style="bar")])],
        checks=checks.items, assumptions=op.notes, limitations=["Losses are left out. Use a power flow for them"], data={"p_mw": op.p_mw},
    )  # fmt: skip


class ScenarioInput(StudyInput):
    scenario: Literal[
        "low_wind", "high_demand", "generation_outage", "interconnector_outage", "solar_drop", "high_wind"
    ] = P("low_wind", "Scenario")
    days: int = Q(7, "day", "Period", ge=1, le=21, primary=True)
    start: str = P("2030-01-14", "First day", pattern=r"^\d{4}-\d{2}-\d{2}")
    calm_days: float = Q(
        4.0, "day", "Low wind: length of the calm spell", gt=0, le=20, hints=("calm", "low", "prolonged", "lull")
    )
    demand_increase_percent: float = Q(
        15.0, "%", "High demand: increase", ge=0, le=200, hints=("increase", "rise", "surge", "growth"), primary=True
    )
    unit: str | None = P(None, "Unit that is out (the largest when empty)")
    carbon_price: float = Q(60.0, "GBP/tCO2e", "Carbon price", ge=0, primary=True)
    seed: int = P(1, "Synthetic weather series", ge=0, advanced=True)


TITLES = {
    "low_wind": "Prolonged low wind",
    "high_demand": "High demand",
    "generation_outage": "Generation outage",
    "interconnector_outage": "Interconnector outage",
    "solar_drop": "Loss of sunshine",
    "high_wind": "High wind",
}


@study("balance.scenario", "Operating scenario", agent="balance", input=ScenarioInput, needs_model=True, long=True,
       patterns=(r"outage of (the |a )?(nuclear|gas|largest|interconnector|\w+ (plant|station|unit))", r"(prolonged|extended|long|low|calm) .*(low )?wind", r"\bdunkelflaute\b", r"wind (drought|lull)", r"(low|no) wind", r"(generation|generator|nuclear|interconnector|plant|unit) outage", r"(demand|load) (increase|rises|surge|grows)", r"what (happens )?if .*(demand|wind|solar|outage)", r"stress (test|the system)"),
       examples=("Simulate a prolonged period of low wind generation", "What happens over a week with an outage of the nuclear plant?"))  # fmt: skip
def scenario(ctx: Context, p: ScenarioInput) -> StudyResult:
    """The same days dispatched twice, once as normal and once under a scenario: calm spell, high demand, outage of a unit or interconnector, or loss of sunshine. Reports what changes in cost, price, imports, storage, emissions and unserved demand."""
    system = ctx.model
    n = p.days * 24
    base_series = series(system, p.start, n, p.seed)
    other = series(system, p.start, n, p.seed)
    o = Options(carbon_price=p.carbon_price)
    note = ""
    if p.scenario == "low_wind":
        if not any(system.of(WindFarm)):
            raise StudyError("The model has no wind farm")
        first = max(0, round((n - p.calm_days * 24) / 2))
        other = series(system, p.start, n, p.seed, calm_from=first, calm_hours=round(p.calm_days * 24))
        note = f"Wind speed falls to 35 % of normal for {p.calm_days:g} days"
    elif p.scenario == "high_wind":
        for k in other.wind:
            other.wind[k] = np.maximum(other.wind[k], 0.9)
        note = "Wind farms can produce at least 90 % of their capacity"
    elif p.scenario == "high_demand":
        for k in other.demand:
            other.demand[k] = other.demand[k] * (1 + p.demand_increase_percent / 100)
        note = f"Demand is {p.demand_increase_percent:g} % higher in every hour"
    elif p.scenario == "solar_drop":
        for k in other.solar:
            other.solar[k] = other.solar[k] * 0.15
        note = "Thick cloud leaves 15 % of the solar output"
    else:
        links = (
            [*system.of(HvdcLink), *system.of(ExternalGrid)]
            if p.scenario == "interconnector_outage"
            else [g for g in system.of(Generator) if not g.condenser]
        )
        if not links:
            raise StudyError("The model has nothing of that kind to take out")
        size = lambda c: getattr(c, "p_max_mw", 0) or getattr(c, "import_max_mw", 0)  # noqa: E731
        unit = system.get(p.unit) if p.unit else max(links, key=size)
        o = Options(carbon_price=p.carbon_price, outages={unit.id: (0, n)})
        note = f"{unit.name} ({fmt(size(unit))} MW) is out for the whole period"
    a, b = solve(system, base_series, Options(carbon_price=p.carbon_price)), solve(system, other, o)
    eng = engine("PyPSA with HiGHS", ENGINE_METHOD, "pypsa")
    if not a.ok or not b.ok:
        return StudyResult(status="infeasible", engine=eng, summary=(a if not a.ok else b).message)
    ka, kb = {k.key: k for k in dispatch_kpis(system, a)}, {k.key: k for k in dispatch_kpis(system, b)}
    rows = [
        {
            "item": k.label,
            "unit": k.unit,
            "normal": k.value,
            "scenario": kb[key].value,
            "change": (kb[key].value - k.value)
            if isinstance(k.value, int | float) and isinstance(kb[key].value, int | float)
            else None,
        }
        for key, k in ka.items()
    ]
    ga, gb = supply_groups(system, a), supply_groups(system, b)
    mix = [
        {
            "group": g,
            "normal": float(ga.get(g, np.zeros(n)).sum()),
            "scenario": float(gb.get(g, np.zeros(n)).sum()),
            "change": float(gb.get(g, np.zeros(n)).sum() - ga.get(g, np.zeros(n)).sum()),
        }
        for g in ga | gb
    ]
    iso = base_series.iso()
    charts = dispatch_charts(system, b, iso)
    charts.insert(
        1,
        Chart(
            key="price_compare",
            title="Price",
            x_label="Time",
            x=iso,
            y_label="Price",
            y_unit="GBP/MWh",
            traces=[
                Trace(key="normal", label="Normal", values=a.price, style="step"),
                Trace(key="scenario", label=TITLES[p.scenario], values=b.price, style="step"),
            ],
        ),
    )
    if a.available:
        charts.insert(
            1,
            Chart(
                key="renewables",
                title="Wind and solar available",
                x_label="Time",
                x=iso,
                y_label="Power",
                y_unit="MW",
                traces=[
                    Trace(key="normal", label="Normal", values=sum(a.available.values())),
                    Trace(key="scenario", label=TITLES[p.scenario], values=sum(b.available.values())),
                ],
            ),
        )
    gains = max(mix, key=lambda x: x["change"])
    unserved = float(b.unserved.sum())
    extra = b.total_cost - a.total_cost
    was, is_ = gbp(ka["price_mean"].value), gbp(kb["price_mean"].value)
    moves = f"stays at {was}" if was == is_ else f"moves from {was} to {is_}"
    return StudyResult(
        title=TITLES[p.scenario], engine=eng,
        summary=f"{note}. Over {p.days} days the cost of operation {'rises' if extra >= 0 else 'falls'} by {gbp(abs(extra))} and the mean price {moves}/MWh. {gains['group']} covers most of the change with {fmt(gains['change'])} MWh more. " + (f"{fmt(unserved)} MWh of demand cannot be served." if unserved > 1e-3 else "All demand is served."),
        kpis=[Kpi(key="extra_cost_gbp", label="Change in cost", value=extra, unit="GBP"), Kpi(key="price_change", label="Change in mean price", value=kb["price_mean"].value - ka["price_mean"].value, unit="GBP/MWh"), kb["unserved_mwh"], Kpi(key="emissions_change_t", label="Change in direct emissions", value=b.emissions_t - a.emissions_t, unit="tCO2e"), Kpi(key="import_change_mwh", label="Change in net import", value=kb["net_import_mwh"].value - ka["net_import_mwh"].value, unit="MWh"), Kpi(key="peak_price", label="Highest price", value=float(b.price.max()), unit="GBP/MWh")],
        tables=[Table(key="compare", title="Normal and scenario", columns=cols(("item", "Quantity"), ("unit", "Unit"), ("normal", "Normal"), ("scenario", "Scenario"), ("change", "Change")), rows=rows), Table(key="mix", title="Energy by source", columns=cols(("group", "Source"), ("normal", "Normal", "MWh"), ("scenario", "Scenario", "MWh"), ("change", "Change", "MWh")), rows=mix)],
        charts=charts, checks=dispatch_checks(system, b), assumptions=[note, *base_series.notes], limitations=LIMITS, data=dispatch_data(b, iso),
    )  # fmt: skip


class AdequacyInput(StudyInput):
    years: int = P(200, "Years to simulate", ge=20, le=2000, advanced=True)
    peak_mw: float | None = Q(None, "MW", "Peak demand (from the model when empty)", gt=0, primary=True)
    islanded: bool = P(False, "Without the external grid", hints=("islanded", "isolated"))
    target_lole: float = P(3.0, "Reliability standard: hours a year of lost load", gt=0, le=100)
    seed: int = P(1, "Random series", ge=0, advanced=True)


@study("balance.adequacy", "Adequacy of supply", agent="balance", input=AdequacyInput, needs_model=True,
       patterns=(r"adequacy", r"loss of load", r"\blole\b", r"security of supply", r"capacity margin", r"reliability (standard|of supply)"), examples=("What is the loss of load expectation of this system?",))  # fmt: skip
def adequacy(ctx: Context, p: AdequacyInput) -> StudyResult:
    """Hours a year in which supply may fall short, by Monte Carlo over random outages of each unit, several weather years and storage that empties. Compared with the reliability standard."""
    system = ctx.model
    rng = np.random.default_rng(p.seed)
    peak0 = sum(x.p_mw for x in system.of(Load)) + sum(d.p_peak_mw for d in system.of(DistributionNetwork))
    if peak0 <= 0:
        raise StudyError("The model has no demand")
    scale = (p.peak_mw or peak0) / peak0
    years = [2030 + k for k in range(3)]
    weather = [series(system, f"{y}-01-01", 8760, p.seed + k) for k, y in enumerate(years)]
    residual = [
        scale * w.total_demand
        - sum((w.wind[c.id] * c.p_max_mw for c in system.of(WindFarm)), np.zeros(8760))
        - sum((w.solar[c.id] * c.p_ac_mw for c in system.of(SolarFarm)), np.zeros(8760))
        for w in weather
    ]
    units = [(g.p_max_mw, g.availability, g.name) for g in system.of(Generator) if not g.condenser]
    links = [(h.p_max_mw, 0.93, h.name) for h in system.of(HvdcLink) if h.bus_to is None] + (
        [] if p.islanded else [(x.import_max_mw, 0.995, x.name) for x in system.of(ExternalGrid)]
    )
    fleet = units + links
    stores = [
        (s.p_discharge_mw, s.e_mwh * (s.soc_max - s.soc_min), s.charge_efficiency * s.discharge_efficiency)
        for s in system.of(Storage)
    ]
    ps, es = sum(s[0] for s in stores), sum(s[1] for s in stores)
    eff = float(np.mean([s[2] for s in stores])) if stores else 1.0
    repair = 60.0  # hours

    def year(res: np.ndarray, extra: float = 0.0, with_store: bool = True) -> tuple[int, float, np.ndarray]:
        available = np.full(8760, extra)
        for size, a, _ in fleet:
            # Two-state Markov process with a mean repair time.
            up_time = repair * a / max(1 - a, 1e-6)
            t, state = 0, rng.random() < a
            line = np.zeros(8760)
            while t < 8760:
                span = max(1, round(rng.exponential(up_time if state else repair)))
                if state:
                    line[t : t + span] = size
                t += span
                state = not state
            available += line
        gap = res - available
        if with_store and ps > 0 and (gap > 0).any():
            level = es
            for h in np.nonzero(gap > 0)[0] if (gap > 0).sum() * 40 < 8760 else range(8760):
                # Between shortages far apart the store has time to refill.
                if gap[h] > 0:
                    if h and gap[h - 1] <= 0:
                        back = max(0, h - 48)
                        level = min(es, level + float(np.minimum(-gap[back:h], ps)[-gap[back:h] > 0].sum()) * eff)
                    give = min(gap[h], ps, level)
                    level -= give
                    gap[h] -= give
        short = np.maximum(gap, 0)
        return int((short > 1e-6).sum()), float(short.sum()), short

    lole, eens = [], []
    by_hour = np.zeros(24)
    for k in range(p.years):
        h, e, short = year(residual[k % len(residual)])
        lole.append(h)
        eens.append(e)
        by_hour += (short.reshape(365, 24) > 1e-6).sum(axis=0)
    mean, err = float(np.mean(lole)), float(np.std(lole) / math.sqrt(len(lole)))

    # Capacity to add or that could go: bisect with fewer years.
    def level(extra: float) -> float:
        return float(np.mean([year(residual[k % len(residual)], extra)[0] for k in range(min(60, p.years))]))

    lo, hi = -0.5 * peak0, 0.8 * peak0
    for _ in range(9):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if level(mid) > p.target_lole else (lo, mid)
    need = (lo + hi) / 2
    firm = sum(s * a for s, a, _ in fleet)
    checks = Checks()
    checks.add(
        "standard",
        "Reliability standard is met",
        mean <= p.target_lole,
        f"{mean:.1f} hours a year against {p.target_lole:g}",
        value=mean,
    )
    checks.add(
        "precision",
        "Enough years simulated",
        err < max(0.15 * mean, 0.3),
        f"Standard error {err:.2f} hours a year",
        bad="warning",
    )
    rows = [{"name": n, "size": s, "availability": 100 * a} for s, a, n in fleet]
    return StudyResult(
        engine=engine("genii-energy", f"Sequential Monte Carlo, {p.years} years of random outages over {len(residual)} weather years"),
        summary=f"Supply falls short in {mean:.1f} hours a year on average, against a standard of {p.target_lole:g}. The energy not served is {fmt(float(np.mean(eens)))} MWh a year. " + (f"About {fmt(need)} MW of firm capacity would bring it to the standard." if need > 0 else f"About {fmt(-need)} MW of firm capacity could be lost before it fails the standard."),
        kpis=[Kpi(key="lole", label="Loss of load expectation", value=mean, unit="h/year", tone="critical" if mean > p.target_lole else "good"), Kpi(key="eens_mwh", label="Expected energy not served", value=float(np.mean(eens)), unit="MWh/year"), Kpi(key="need_mw", label="Firm capacity to reach the standard", value=need, unit="MW"), Kpi(key="firm_mw", label="Mean available capacity without wind and solar", value=firm, unit="MW"), Kpi(key="peak_mw", label="Peak demand", value=peak0 * scale, unit="MW")],
        tables=[Table(key="units", title="Units in the simulation", columns=cols(("name", "Unit"), ("size", "Capacity", "MW"), ("availability", "Availability", "%")), rows=rows)],
        charts=[Chart(key="years", title="Distribution of hours short in a year", x_label="Share of years", x_unit="%", x=[100 * (i + 0.5) / p.years for i in range(p.years)], y_label="Hours short", y_unit="h", traces=[Trace(key="lole", label="Hours short", values=sorted(lole), style="step")], limits=[{"value": p.target_lole, "label": "Standard"}]),
                Chart(key="hour", title="Shortage by hour of the day", x_label="Hour", x=list(range(24)), y_label="Hours a year", y_unit="h/year", traces=[Trace(key="h", label="Hours short", values=by_hour / p.years, style="bar")])],
        checks=checks.items, assumptions=[NOTE, "Mean repair time of 60 hours", "The standard of 3 hours a year is the one used in Great Britain"], limitations=["The network is left out", "Three synthetic weather years give a rough picture of calm winters"],
    )  # fmt: skip
