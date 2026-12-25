"""Dispatch, economic dispatch and generating-unit studies."""

from __future__ import annotations

import numpy as np

from genii_energy import catalogue as cat
from genii_energy.engines.generation.dispatch import UNSERVED, Dispatch, Options, solve
from genii_energy.engines.grid.operating_point import marginal_cost
from genii_energy.engines.profiles import Series, series
from genii_energy.fields import P, Q
from genii_energy.model.components import (
    DistributionNetwork,
    Electrolyser,
    ExternalGrid,
    Generator,
    GenTech,
    HvdcLink,
    Load,
    SolarFarm,
    Storage,
    WindFarm,
)
from genii_energy.model.system import EnergySystem
from genii_energy.studies.core import (
    Chart,
    Check,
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


class HorizonInput(StudyInput):
    hours: int = Q(24, "h", "Period", ge=2, le=744, hints=("period", "next", "over"), primary=True)
    start: str = P("2030-01-14", "First day (sets season and weekday)", pattern=r"^\d{4}-\d{2}-\d{2}")
    load_percent: float = Q(100.0, "%", "Demand level", gt=0, le=300, hints=("load", "demand"), primary=True)
    wind_percent: float | None = Q(
        None, "%", "Constant wind output (synthetic weather when empty)", ge=0, le=100, hints=("wind",)
    )
    solar_percent: float | None = Q(
        None, "%", "Constant solar output (synthetic weather when empty)", ge=0, le=100, hints=("solar",)
    )
    seed: int = P(1, "Synthetic weather series", ge=0, advanced=True)

    def series(self, system: EnergySystem) -> Series:
        return series(
            system,
            self.start,
            self.hours,
            self.seed,
            load=self.load_percent / 100,
            wind=None if self.wind_percent is None else self.wind_percent / 100,
            solar=None if self.solar_percent is None else self.solar_percent / 100,
        )


class DispatchInput(HorizonInput):
    carbon_price: float = Q(60.0, "GBP/tCO2e", "Carbon price", ge=0, le=1000, primary=True, hints=("carbon",))
    gas_price: float | None = Q(None, "GBP/MWh", "Gas price (catalogue when empty)", ge=0, hints=("gas",))
    reserve_percent: float = Q(5.0, "%", "Reserve, share of demand", ge=0, le=100, hints=("reserve",))
    commitment: bool = P(True, "Decide on and off (unit commitment)")
    network: bool = P(True, "Respect line and transformer ratings")
    gas_limit_mwh: float | None = Q(
        None, "MWh", "Gas available in the period", ge=0, hints=("gas", "fuel"), advanced=True
    )
    hydrogen_price: float = Q(
        0.0, "GBP/kg", "Price for hydrogen beyond the demand", ge=0, hints=("hydrogen",), advanced=True
    )

    def options(self) -> Options:
        return Options(
            commitment=self.commitment,
            network=self.network,
            reserve_percent=self.reserve_percent,
            carbon_price=self.carbon_price,
            fuel_prices={} if self.gas_price is None else {"natural_gas": self.gas_price},
            gas_limit_mwh=self.gas_limit_mwh,
            h2_price=self.hydrogen_price,
        )


GROUPS = [
    "Nuclear",
    "Gas",
    "Coal",
    "Biomass",
    "Hydro",
    "Hydrogen",
    "Other",
    "Offshore wind",
    "Onshore wind",
    "Solar",
    "Storage",
    "Import",
]


def group_of(c) -> str:
    if isinstance(c, WindFarm):
        return "Offshore wind" if c.offshore else "Onshore wind"
    if isinstance(c, SolarFarm):
        return "Solar"
    if isinstance(c, Storage):
        return "Storage"
    if isinstance(c, ExternalGrid | HvdcLink):
        return "Import"
    return {
        "nuclear": "Nuclear",
        "ccgt": "Gas",
        "ocgt": "Gas",
        "gas_engine": "Gas",
        "chp": "Gas",
        "coal": "Coal",
        "biomass": "Biomass",
        "hydro": "Hydro",
        "hydrogen_turbine": "Hydrogen",
        "fuel_cell": "Hydrogen",
    }.get(c.technology, "Other")


def supply_groups(system: EnergySystem, d: Dispatch) -> dict[str, np.ndarray]:
    out: dict[str, np.ndarray] = {}
    for c in system.of(Generator, WindFarm, SolarFarm, Storage, ExternalGrid, HvdcLink):
        if c.id in d.p and not (isinstance(c, HvdcLink) and c.bus_to is not None):
            out[group_of(c)] = out.get(group_of(c), np.zeros(len(d.index))) + d.p[c.id]
    return {g: out[g] for g in GROUPS if g in out}


def dispatch_checks(system: EnergySystem, d: Dispatch) -> list[Check]:
    """Tests of the answer against the model, made after the optimisation."""
    checks = Checks()
    supply = sum(supply_groups(system, d).values(), np.zeros(len(d.index)))
    use = d.demand - d.moved - d.unserved + sum((d.p[e.id] for e in system.of(Electrolyser)), np.zeros(len(d.index)))
    error = float(np.abs(supply - use - d.link_loss).max())
    checks.add(
        "balance",
        "Generation equals demand in every hour",
        error < 1e-3 + 1e-7 * float(d.demand.max()),
        f"Largest difference {error:.1e} MW" + (f". Links between busbars lose up to {fmt(float(d.link_loss.max()))} MW" if d.link_loss.max(initial=0) > 1e-3 else ""),
        value=error,
    )
    checks.add(
        "supply",
        "All demand is served",
        float(d.unserved.sum()) < 1e-3,
        f"{fmt(float(d.unserved.sum()))} MWh not served"
        if d.unserved.sum() > 1e-3
        else "No demand is left without supply",
    )
    if d.h2_unserved_kg > 1:
        checks.add("hydrogen", "All hydrogen demand is served", False, f"{fmt(d.h2_unserved_kg)} kg not served")
    if d.reserve_needed.size and d.reserve_needed.max() > 0:
        gap = d.reserve_needed - d.reserve
        checks.add(
            "reserve",
            "Reserve is held in every hour",
            float(gap.max()) < 1e-2,
            f"Smallest margin {fmt(round(max(float(-gap.max()), 0.0), 3))} MW"
            if gap.max() < 1e-2
            else f"Short in {int((gap > 1e-2).sum())} hours, by up to {fmt(float(gap.max()))} MW",
            bad="warning",
        )
    for s in system.of(Storage):
        soc, p = d.soc[s.id], d.p[s.id]
        inside = (
            soc.min() >= s.soc_min * s.e_mwh - 1e-3
            and soc.max() <= s.soc_max * s.e_mwh + 1e-3
            and p.max() <= s.p_discharge_mw + 1e-3
            and p.min() >= -s.p_charge_mw - 1e-3
        )
        step = np.where(p < 0, -p * s.charge_efficiency, -p / s.discharge_efficiency)
        usable = soc - s.soc_min * s.e_mwh
        keep = (1 - s.self_discharge_per_day) ** (1 / 24)
        drift = float(np.abs(usable[1:] - usable[:-1] * keep - step[1:]).max(initial=0))
        checks.add(
            f"storage.{s.id}",
            f"{s.name} within its power and energy limits",
            bool(inside and drift < 1e-2 * max(1, s.p_discharge_mw)),
            f"State of charge {100 * soc.min() / s.e_mwh:.0f} to {100 * soc.max() / s.e_mwh:.0f} %, energy balance error {drift:.1e} MWh",
        )
    if d.binding:
        checks.add(
            "congestion",
            "No line or transformer at its limit",
            False,
            ", ".join(f"{system.get(i).name} for {n} h" for i, n in d.binding.items()),
            bad="warning",
        )
    return checks.items


def dispatch_charts(system: EnergySystem, d: Dispatch, iso: list[str]) -> list[Chart]:
    groups = supply_groups(system, d)
    charts = [
        Chart(key="dispatch", title="Dispatch", x_label="Time", x=iso, y_label="Power", y_unit="MW",
              traces=[Trace(key=g.lower().replace(" ", "_"), label=g, values=v, style="area", stack=True) for g, v in groups.items()] + [Trace(key="demand", label="Demand", values=d.demand - d.moved)]),
        Chart(key="price", title="Marginal cost of supply", x_label="Time", x=iso, y_label="Price", y_unit="GBP/MWh", traces=[Trace(key="price", label="Demand-weighted price", values=d.price, style="step")]),
    ]  # fmt: skip
    if d.soc:
        charts.append(
            Chart(
                key="soc",
                title="Energy in storage",
                x_label="Time",
                x=iso,
                y_label="Energy",
                y_unit="MWh",
                traces=[Trace(key=i, label=system.get(i).name, values=v) for i, v in d.soc.items()],
            )
        )
    if d.h2_kg:
        traces = [Trace(key=i, label=system.get(i).name, values=v, style="step") for i, v in d.h2_kg.items()]
        charts.append(
            Chart(
                key="hydrogen",
                title="Hydrogen production",
                x_label="Time",
                x=iso,
                y_label="Production",
                y_unit="kg/h",
                traces=traces,
            )
        )
    if d.h2_level:
        charts.append(
            Chart(
                key="h2_level",
                title="Hydrogen in storage",
                x_label="Time",
                x=iso,
                y_label="Hydrogen",
                y_unit="t",
                traces=[
                    Trace(key=i, label=system.get(i).name, values=v / 1000, style="area") for i, v in d.h2_level.items()
                ],
            )
        )
    if d.branch:
        top = sorted(d.branch, key=lambda i: -float(np.abs(d.branch[i]).max() / d.branch_limit[i]))[:4]
        charts.append(
            Chart(
                key="branches",
                title="Most loaded lines and transformers",
                x_label="Time",
                x=iso,
                y_label="Loading",
                y_unit="%",
                traces=[
                    Trace(key=i, label=system.get(i).name, values=100 * np.abs(d.branch[i]) / d.branch_limit[i])
                    for i in top
                ],
                limits=[{"value": 100, "label": "Rating"}],
            )
        )
    return charts


def dispatch_tables(system: EnergySystem, d: Dispatch, carbon_price: float = 60.0) -> list[Table]:
    hours = len(d.index)
    rows = []
    for c in system.of(Generator, WindFarm, SolarFarm, Storage, ExternalGrid, HvdcLink, Electrolyser):
        if c.id not in d.p:
            continue
        p = d.p[c.id]
        size = (
            getattr(c, "p_max_mw", None)
            or getattr(c, "p_ac_mw", None)
            or getattr(c, "p_discharge_mw", None)
            or getattr(c, "import_max_mw", None)
            or 0
        )
        energy = np.maximum(p, 0).sum()
        price = d.price if not d.price_bus else d.price_bus.get(getattr(c, "bus", getattr(c, "bus_from", "")), d.price)
        income = float((p * price).sum()) * (-1 if isinstance(c, Electrolyser) else 1)
        rows.append(
            {
                "id": c.id,
                "name": c.name,
                "type": "Electrolyser" if isinstance(c, Electrolyser) else group_of(c),
                "energy_mwh": energy,
                "use_percent": 100 * energy / size / hours if size else None,
                "peak_mw": float(np.abs(p).max()),
                "starts": d.starts.get(c.id),
                "marginal_cost": marginal_cost(c, carbon_price) if isinstance(c, Generator) else None,
                "income_gbp": income,
                "curtailed_mwh": float((d.available[c.id] - p).sum()) if c.id in d.available else None,
            }
        )
    names = {
        "fuel": "Fuel",
        "carbon": "Carbon",
        "variable": "Variable operation",
        "starts": "Starts",
        "import": "Imports",
        "export": "Exports (income)",
        "unserved": "Demand not served",
    }
    return [
        Table(key="units", title="Plant", columns=cols(("name", "Plant"), ("type", "Type"), ("energy_mwh", "Energy", "MWh"), ("use_percent", "Use of capacity", "%"), ("peak_mw", "Highest output", "MW"), ("starts", "Starts"), ("marginal_cost", "Marginal cost", "GBP/MWh"), ("income_gbp", "Value of energy", "GBP"), ("curtailed_mwh", "Curtailed", "MWh")), rows=sorted(rows, key=lambda x: -x["energy_mwh"])),
        Table(key="costs", title="Cost of operation", columns=cols(("item", "Cost"), ("gbp", "Amount", "GBP")), rows=[{"item": names[k], "gbp": v} for k, v in d.cost.items()] + [{"item": "Total", "gbp": d.total_cost}]),
    ]  # fmt: skip


def dispatch_kpis(system: EnergySystem, d: Dispatch) -> list[Kpi]:
    served = float((d.demand - d.unserved).sum())
    clean = sum(float(np.maximum(d.p[c.id], 0).sum()) for c in system.of(WindFarm, SolarFarm)) + sum(
        float(d.p[g.id].sum())
        for g in system.of(Generator)
        if g.id in d.p and cat.GENERATION[g.technology].group == "renewable"
    )
    generated = sum(float(d.p[g.id].sum()) for g in system.of(Generator) if g.id in d.p) + sum(
        float(d.p[c.id].sum()) for c in system.of(WindFarm, SolarFarm)
    )
    trade = sum(
        float(d.p[x.id].sum())
        for x in system.of(ExternalGrid, HvdcLink)
        if x.id in d.p and not (isinstance(x, HvdcLink) and x.bus_to)
    )
    return [
        Kpi(key="cost_gbp", label="Cost of operation", value=d.total_cost, unit="GBP"),
        Kpi(
            key="cost_per_mwh",
            label="Cost for each MWh served",
            value=d.total_cost / served if served else None,
            unit="GBP/MWh",
        ),
        Kpi(
            key="price_mean",
            label="Mean price",
            value=float(np.average(d.price, weights=np.maximum(d.demand, 1e-9))),
            unit="GBP/MWh",
        ),
        Kpi(key="demand_mwh", label="Demand", value=float(d.demand.sum()), unit="MWh"),
        Kpi(key="peak_mw", label="Highest demand", value=float(d.demand.max()), unit="MW"),
        Kpi(
            key="renewable_percent",
            label="Renewable share of local generation",
            value=100 * clean / generated if generated else None,
            unit="%",
        ),
        Kpi(key="curtailed_mwh", label="Wind and solar curtailed", value=float(d.curtailed.sum()), unit="MWh"),
        Kpi(
            key="unserved_mwh",
            label="Demand not served",
            value=float(d.unserved.sum()),
            unit="MWh",
            tone="critical" if d.unserved.sum() > 1e-3 else "neutral",
        ),
        Kpi(key="net_import_mwh", label="Net import", value=trade, unit="MWh"),
        Kpi(key="emissions_t", label="Direct emissions", value=d.emissions_t, unit="tCO2e"),
        Kpi(
            key="intensity_g_per_kwh",
            label="Carbon intensity of local generation",
            value=1000 * d.emissions_t / generated if generated else None,
            unit="gCO2e/kWh",
        ),
    ]


def dispatch_data(d: Dispatch, iso: list[str]) -> dict:
    """Hourly values by component, which the map, the single-line diagram and the replay read."""
    return {
        "index": iso,
        "p_mw": d.p,
        "soc_mwh": d.soc,
        "h2_kg": d.h2_level,
        "branch_mw": d.branch,
        "branch_limit": d.branch_limit,
        "price": d.price,
        "price_bus": d.price_bus,
        "demand_mw": d.demand - d.moved,
        "moved_mw": -d.moved,
        "unserved_mw": d.unserved,
    }


ENGINE_METHOD = "Mixed-integer unit commitment, solved again as a linear programme for prices"
LIMITS = [
    "Lossless DC network inside the optimisation. A power flow of the busiest hour checks voltage and losses",
    "The plan knows demand, weather and prices in advance",
    "Constant efficiency at part load",
]


def ac_check(system: EnergySystem, d: Dispatch, checks: list[Check]) -> dict | None:
    """AC power flow of the hour with the highest branch loading, with the dispatch as injections."""
    from genii_energy.engines.grid.network import build
    from genii_energy.engines.grid.network import solve as flow_solve
    from genii_energy.engines.grid.operating_point import operating_point
    from genii_energy.engines.grid.power_flow import network_checks

    if not d.branch:
        return None
    loading = np.max([np.abs(v) / d.branch_limit[i] for i, v in d.branch.items()], axis=0)
    hour = int(np.argmax(loading))
    flow = None
    try:
        op = operating_point(system, overrides={k: float(v[hour]) for k, v in d.p.items()}, use_set_points=False)
        flow = flow_solve(build(system, op, tap_control=True), "newton", q_limits=True, tap_control=True)
    except Exception as e:
        checks.append(
            Check(key="ac", label="AC power flow of the busiest hour", status="info", detail=f"Not possible: {e}")
        )
        return None
    if not flow.converged:
        checks.append(Check(key="ac", label="AC power flow of the busiest hour", status="fail", detail=flow.message))
        return None
    c = Checks()
    network_checks(system, flow, c, prefix="ac.")
    for item in c.items:
        item.label += f" in the busiest hour ({d.index[hour]:%d %b %H:%M})"
    checks.extend(c.items)
    return {"hour": hour, "losses_mw": flow.losses_mw}


@study("generation.dispatch", "Generation dispatch", agent="generation", input=DispatchInput, needs_model=True, long=True,
       patterns=(r"\bdispatch\b(?!.*(battery|storage|price))", r"unit commitment", r"merit order", r"(cheapest|least[- ]cost) (operation|generation|dispatch)", r"generation (schedule|dispatch|mix over)", r"(simulate|run) .*(day|week|hours) of (operation|the system)"),
       examples=("Dispatch the system for the next 48 hours", "Run unit commitment for a week with a carbon price of £90/t"))  # fmt: skip
def dispatch(ctx: Context, p: DispatchInput) -> StudyResult:
    """Least-cost hourly operation with unit commitment, ramps, minimum up and down times, start costs, reserve, storage, hydrogen, interconnectors, curtailment and network limits. The busiest hour is checked by AC power flow."""
    system = ctx.model
    s = p.series(system)
    d = solve(system, s, p.options())
    eng = engine("PyPSA with HiGHS", ENGINE_METHOD, "pypsa")
    if not d.ok:
        return StudyResult(status="infeasible", engine=eng, summary=d.message)
    checks = dispatch_checks(system, d)
    ac = ac_check(system, d, checks) if p.network else None
    kpis = dispatch_kpis(system, d)
    if ac:
        kpis.append(Kpi(key="losses_mw", label="Network losses in the busiest hour", value=ac["losses_mw"], unit="MW"))
    groups = supply_groups(system, d)
    lead = max(groups, key=lambda g: groups[g].sum())
    text = f"Serving {fmt(float(d.demand.sum()))} MWh over {p.hours} hours {'costs ' + gbp(d.total_cost) + ', or ' + gbp(kpis[1].value) + '/MWh' if d.total_cost >= 0 else 'leaves ' + gbp(-d.total_cost) + ' from exports after all costs'}. {lead} supplies the most energy, {fmt(float(groups[lead].sum()))} MWh. "
    text += f"The price averages {gbp(kpis[2].value)}/MWh and lies between {gbp(float(d.price.min()))} and {gbp(float(d.price.max()))}/MWh. "
    if d.unserved.sum() > 1e-3:
        text += f"{fmt(float(d.unserved.sum()))} MWh of demand cannot be served."
    elif d.curtailed.sum() > 1:
        text += f"{fmt(float(d.curtailed.sum()))} MWh of wind and solar is curtailed."
    order = sorted(system.of(Generator), key=lambda g: marginal_cost(g, p.carbon_price, p.options().fuel_prices))
    merit = Table(
        key="merit_order",
        title="Merit order",
        columns=cols(
            ("name", "Plant"),
            ("p_max_mw", "Capacity", "MW"),
            ("cumulative_mw", "Cumulative", "MW"),
            ("cost", "Marginal cost", "GBP/MWh"),
        ),
        rows=[],
    )
    total = 0.0
    for g in order:
        total += g.p_max_mw
        merit.rows.append(
            {
                "id": g.id,
                "name": g.name,
                "p_max_mw": g.p_max_mw,
                "cumulative_mw": total,
                "cost": marginal_cost(g, p.carbon_price, p.options().fuel_prices),
            }
        )
    return StudyResult(
        engine=eng,
        summary=text,
        kpis=kpis,
        tables=[*dispatch_tables(system, d, p.carbon_price), merit],
        charts=dispatch_charts(system, d, s.iso()),
        checks=checks,
        assumptions=[
            *s.notes,
            f"Demand not served is valued at £{UNSERVED:g}/MWh",
            "Storage ends the period as full as it began",
        ],
        limitations=LIMITS,
        data=dispatch_data(d, s.iso()),
    )


# --- Economic dispatch with quadratic costs --------------------------------------------------------------------------


def lambda_dispatch(units: list[tuple[float, float, float, float, float]], demand: float) -> tuple[np.ndarray, float]:
    """Units as (a, b, c, p_min, p_max) with cost a + bP + cP². Bisection on the common incremental cost."""
    a = np.array(units, float)
    b, c, lo_p, hi_p = a[:, 1], np.maximum(a[:, 2], 1e-9), a[:, 3], a[:, 4]
    if not lo_p.sum() - 1e-9 <= demand <= hi_p.sum() + 1e-9:
        raise StudyError(f"The units can supply {fmt(lo_p.sum())} to {fmt(hi_p.sum())} MW, not {fmt(demand)} MW")
    low, high = (b + 2 * c * lo_p).min() - 1, (b + 2 * c * hi_p).max() + 1
    out = lo_p
    for _ in range(200):
        lam = (low + high) / 2
        out = np.clip((lam - b) / (2 * c), lo_p, hi_p)
        low, high = (lam, high) if out.sum() < demand else (low, lam)
    return out, lam


class EconomicInput(StudyInput):
    demand_mw: float | None = Q(None, "MW", "Demand on the dispatchable plant (three quarters of its range)", gt=0, primary=True)
    carbon_price: float = Q(60.0, "GBP/tCO2e", "Carbon price", ge=0, primary=True)
    curvature: float = P(0.10, "Rise in incremental cost from minimum to full output", ge=0, le=1, advanced=True)


@study("generation.economic_dispatch", "Economic dispatch of one hour", agent="generation", input=EconomicInput, needs_model=True,
       patterns=(r"economic dispatch", r"incremental cost", r"equal lambda"), examples=("Economic dispatch for 600 MW",))  # fmt: skip
def economic_dispatch(ctx: Context, p: EconomicInput) -> StudyResult:
    """Share of a demand between the dispatchable units at equal incremental cost, with quadratic cost curves. Solved by lambda iteration and again as a quadratic programme."""
    from scipy.optimize import Bounds, LinearConstraint, minimize

    gens = [g for g in ctx.model.of(Generator) if not g.condenser]
    if not gens:
        raise StudyError("The model has no generators")
    curves = []
    for g in gens:
        mc = marginal_cost(g, p.carbon_price)
        c = mc * p.curvature / 2 / max(g.p_max_mw - g.p_min_mw, 1e-6)
        curves.append((0.0, mc * (1 - p.curvature / 2) - 2 * c * g.p_min_mw, c, g.p_min_mw, g.p_max_mw))
    a = np.array(curves)
    demand = p.demand_mw or float(a[:, 3].sum() + 0.75 * (a[:, 4] - a[:, 3]).sum())
    out, lam = lambda_dispatch(curves, demand)
    cost = lambda x: float((a[:, 1] * x + a[:, 2] * x**2).sum())  # noqa: E731
    start = a[:, 3] + (a[:, 4] - a[:, 3]) * (demand - a[:, 3].sum()) / max((a[:, 4] - a[:, 3]).sum(), 1e-9)
    check = minimize(
        lambda x: cost(x) / 1000,
        start,
        jac=lambda x: (a[:, 1] + 2 * a[:, 2] * x) / 1000,
        bounds=Bounds(a[:, 3], a[:, 4]),
        constraints=LinearConstraint(np.ones(len(a)), demand, demand),
        method="SLSQP",
        options={"ftol": 1e-12, "maxiter": 500},
    )
    rows = [
        {
            "id": g.id,
            "name": g.name,
            "p_mw": x,
            "p_min_mw": g.p_min_mw,
            "p_max_mw": g.p_max_mw,
            "incremental": cu[1] + 2 * cu[2] * x,
            "cost": cu[1] * x + cu[2] * x * x,
        }
        for g, x, cu in zip(gens, out, curves, strict=True)
    ]
    checks = Checks()
    checks.add("balance", "Output equals demand", abs(out.sum() - demand) < 1e-4, f"{out.sum():.4f} MW")
    checks.add(
        "optimum",
        "A second method finds the same cost",
        abs(check.fun * 1000 - cost(out)) < 1e-4 * max(cost(out), 1),
        f"£{check.fun * 1000:,.2f} against £{cost(out):,.2f} an hour",
    )
    return StudyResult(
        engine=engine("genii-energy", "Lambda iteration on quadratic costs"), summary=f"Supplying {fmt(demand)} MW costs {gbp(cost(out))} an hour at an incremental cost of {gbp(lam)}/MWh.",
        kpis=[Kpi(key="cost_per_hour", label="Cost in the hour", value=cost(out), unit="GBP"), Kpi(key="lambda", label="Incremental cost", value=lam, unit="GBP/MWh")],
        tables=[Table(key="units", title="Units", columns=cols(("name", "Unit"), ("p_mw", "Output", "MW"), ("p_min_mw", "Minimum", "MW"), ("p_max_mw", "Maximum", "MW"), ("incremental", "Incremental cost", "GBP/MWh"), ("cost", "Cost", "GBP/h")), rows=rows)],
        charts=[Chart(key="units", title="Output by unit", x_label="Unit", x=[g.name for g in gens], y_label="Output", y_unit="MW", traces=[Trace(key="p", label="Output", values=out, style="bar")])],
        checks=checks.items, limitations=["All units are on. Use dispatch to decide which units run"],
    )  # fmt: skip


# --- One generating unit ---------------------------------------------------------------------------------------------


class UnitInput(StudyInput):
    technology: GenTech = P("ccgt", "Technology")
    p_max_mw: float = Q(500.0, "MW", "Installed capacity", gt=0, le=10000, primary=True)
    full_load_hours: float = P(4000, "Full-load hours a year", gt=0, le=8760)
    starts_per_year: int = P(80, "Starts a year", ge=0, le=2000)
    carbon_price: float = Q(60.0, "GBP/tCO2e", "Carbon price", ge=0, primary=True)
    fuel_price: float | None = Q(None, "GBP/MWh", "Fuel price", ge=-100, hints=("fuel", "gas"), primary=True)


def part_load_efficiency(technology: str, rated: float, load: np.ndarray) -> np.ndarray:
    """Willans line: fuel use is linear in output with a fixed part at no load."""
    fixed = {
        "ccgt": 0.16,
        "ocgt": 0.30,
        "coal": 0.10,
        "nuclear": 0.06,
        "biomass": 0.12,
        "chp": 0.16,
        "gas_engine": 0.14,
        "diesel": 0.14,
        "hydrogen_turbine": 0.16,
        "fuel_cell": -0.10,
    }.get(technology, 0.12)
    return rated * load / (fixed + (1 - fixed) * load)


@study("generation.unit", "Generating unit performance", agent="generation", input=UnitInput,
       patterns=(r"heat rate", r"part[- ]load efficiency", r"(model|describe|design) .*\b(ccgt|ocgt|gas turbine|gas plant|gas-fired|nuclear (plant|reactor|station)|coal plant|power station|diesel|fuel cell|chp plant)\b"), examples=("Model a 500 MW gas turbine plant running 4,000 hours a year",))  # fmt: skip
def unit(ctx: Context, p: UnitInput) -> StudyResult:
    """Fuel use, part-load efficiency, marginal cost, start cost, emissions and flexibility of a generating unit."""
    t, size = cat.GENERATION[p.technology], p.p_max_mw
    fuel = cat.FUELS[t.fuel]
    price = fuel.price_gbp_per_mwh if p.fuel_price is None else p.fuel_price
    load = np.linspace(max(t.p_min_pu, 0.05), 1, 20)
    eff = part_load_efficiency(p.technology, t.efficiency, load)
    mc = (price + p.carbon_price * fuel.emission_t_per_mwh) / t.efficiency + t.variable_opex_gbp_per_mwh
    energy = size * p.full_load_hours
    burn = energy / t.efficiency
    start_cost = p.starts_per_year * t.start_cost_gbp_per_mw * size
    co2 = burn * fuel.emission_t_per_mwh
    fixed = t.fixed_opex_gbp_per_kw_year * size * 1000
    checks = Checks()
    checks.add(
        "hours",
        "Full-load hours within availability",
        p.full_load_hours <= 8760 * t.availability,
        f"{p.full_load_hours:g} of {8760 * t.availability:.0f} available hours",
        bad="warning",
    )
    rows = [
        {"item": "Minimum stable output", "value": t.p_min_pu * size, "unit": "MW"}, {"item": "Ramp", "value": t.ramp_pu_per_h * size, "unit": "MW/h"},
        {"item": "Start time", "value": t.start_hours, "unit": "h"}, {"item": "Minimum up time", "value": t.min_up_h, "unit": "h"}, {"item": "Minimum down time", "value": t.min_down_h, "unit": "h"},
        {"item": "Heat rate", "value": 3600 / t.efficiency / 1000, "unit": "GJ/MWh"}, {"item": "Fuel in a year", "value": burn / 1000, "unit": "GWh"}, {"item": "Start cost in a year", "value": start_cost / 1e6, "unit": "£m"},
        {"item": "Fixed operating cost", "value": fixed / 1e6, "unit": "£m/year"}, {"item": "Inertia constant", "value": t.inertia_h_s, "unit": "s"}, {"item": "Stored energy at synchronous speed", "value": t.inertia_h_s * size / 0.9, "unit": "MWs"},
    ]  # fmt: skip
    return StudyResult(
        title=f"{t.label} unit", engine=engine("genii-energy", "Heat balance with a Willans line"),
        summary=f"{fmt(size)} MW of {low(t.label)} running {fmt(p.full_load_hours)} full-load hours makes {fmt(energy / 1000)} GWh a year from {fmt(burn / 1000)} GWh of {fuel.label.lower()}. Its marginal cost is {gbp(mc)}/MWh and it emits {fmt(co2 / 1000)} ktCO2e a year.",
        kpis=[Kpi(key="marginal_cost", label="Marginal cost", value=mc, unit="GBP/MWh"), Kpi(key="energy_gwh", label="Energy in a year", value=energy / 1000, unit="GWh"), Kpi(key="fuel_gwh", label="Fuel in a year", value=burn / 1000, unit="GWh"), Kpi(key="emissions_kt", label="Direct emissions in a year", value=co2 / 1000, unit="ktCO2e"), Kpi(key="intensity", label="Emission intensity", value=1000 * co2 / energy, unit="gCO2e/kWh"), Kpi(key="variable_cost_m", label="Variable cost in a year", value=(mc * energy + start_cost) / 1e6, unit="£m")],
        tables=[Table(key="values", title="Characteristics", columns=cols(("item", "Quantity"), ("value", "Value"), ("unit", "Unit")), rows=rows)],
        charts=[Chart(key="efficiency", title="Efficiency at part load", x_label="Load", x_unit="%", x=100 * load, y_label="Efficiency", y_unit="%", traces=[Trace(key="eff", label="Efficiency", values=100 * eff)])],
        checks=checks.items, assumptions=[f"{t.label}: {t.source}"], limitations=["Constant ambient conditions"],
    )  # fmt: skip


__all__ = ["DispatchInput", "HorizonInput", "dispatch", "lambda_dispatch"]

# Demand components, used by callers that build their own balances.
DEMAND = (Load, DistributionNetwork)
