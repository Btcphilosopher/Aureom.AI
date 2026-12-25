"""Transmission expansion: the cheapest new circuits by a mixed-integer programme, and a staged plan that keeps N-1 security."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

import numpy as np

from genii_energy import catalogue as cat
from genii_energy.engines.grid.network import build, solve
from genii_energy.engines.grid.operating_point import operating_point
from genii_energy.engines.grid.security import _outage, severity
from genii_energy.engines.lp import Programme
from genii_energy.fields import P, Q
from genii_energy.model.components import Bus, DistributionNetwork, Line, Load, Transformer
from genii_energy.model.system import EnergySystem, ModelOperation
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
    count,
    engine,
    gbp,
    study,
)


@dataclass
class Corridor:
    f: int
    t: int
    x: float
    """Reactance of one circuit, per unit."""
    limit: float
    """MW of one circuit."""
    cost: float
    existing: int = 0
    most: int = 4
    id: str = ""


@dataclass
class Expansion:
    ok: bool
    cost: float = 0.0
    added: list[int] = field(default_factory=list)
    flow: list[float] = field(default_factory=list)
    generation: list[float] = field(default_factory=list)
    message: str = ""


def cheapest_circuits(corridors: list[Corridor], demand: np.ndarray, g_max: np.ndarray, g_min: np.ndarray | None = None, base: float = 100.0, time_limit: float = 40.0) -> Expansion:
    """Smallest cost of new circuits that carries the demand in the DC approximation.

    A new circuit follows the angle difference only when it is built: the disjunctive model with a bound for the rest.
    """
    n = len(demand)
    m = Programme()
    theta = m.var("theta", n, lo=-2.0, hi=2.0)
    g = m.var("g", n, lo=0 if g_min is None else g_min, hi=g_max)
    m.add([(theta[:1], 1)], 0, 0)
    out: list[list[tuple[np.ndarray, float]]] = [[] for _ in range(n)]
    old, new = [], []
    for k, c in enumerate(corridors):
        if c.existing:
            f = m.var(f"f{k}", 1, lo=-c.limit * c.existing, hi=c.limit * c.existing)
            b = base * c.existing / c.x
            m.add([(f, 1), (theta[[c.f]], -b), (theta[[c.t]], b)], 0, 0)
            out[c.f].append((f, -1))
            out[c.t].append((f, 1))
            old.append(f)
        else:
            old.append(None)
        big = base / c.x * 4.0
        us, fs = [], []
        for j in range(c.most):
            u = m.var(f"u{k}_{j}", 1, hi=1, cost=c.cost * (1 + 1e-6 * j), whole=True)
            q = m.var(f"q{k}_{j}", 1, lo=-c.limit, hi=c.limit)
            m.add([(q, 1), (u, -c.limit)], hi=0)
            m.add([(q, 1), (u, c.limit)], lo=0)
            b = base / c.x
            m.add([(q, 1), (theta[[c.f]], -b), (theta[[c.t]], b), (u, big)], hi=big)
            m.add([(q, 1), (theta[[c.f]], -b), (theta[[c.t]], b), (u, -big)], lo=-big)
            if us:  # Identical circuits are built in order.
                m.add([(us[-1], 1), (u, -1)], lo=0)
            out[c.f].append((q, -1))
            out[c.t].append((q, 1))
            us.append(u)
            fs.append(q)
        new.append((us, fs))
    for i in range(n):
        m.add([(g[[i]], 1), *out[i]], float(demand[i]), float(demand[i]))
    r = m.solve(time_limit=time_limit, gap=1e-6)
    if not r.ok:
        return Expansion(False, message=r.message)
    added = [round(sum(float(r.x[u][0]) for u in us)) for us, _ in new]
    flow = [(float(r.x[o][0]) if o is not None else 0.0) + sum(float(r.x[q][0]) for q in fs) for o, (_, fs) in zip(old, new, strict=True)]
    return Expansion(True, sum(a * c.cost for a, c in zip(added, corridors, strict=True)), added, flow, r.x[g].tolist(), r.message)


def garver(redispatch: bool) -> Expansion:
    """Garver's six-bus system (1970). Known optimum: 110 with free generation, 200 with fixed generation."""
    rows = [(1, 2, 0.40, 100, 40, 1), (1, 3, 0.38, 100, 38, 0), (1, 4, 0.60, 80, 60, 1), (1, 5, 0.20, 100, 20, 1), (1, 6, 0.68, 70, 68, 0), (2, 3, 0.20, 100, 20, 1), (2, 4, 0.40, 100, 40, 1), (2, 5, 0.31, 100, 31, 0), (2, 6, 0.30, 100, 30, 0), (3, 4, 0.59, 82, 59, 0), (3, 5, 0.20, 100, 20, 1), (3, 6, 0.48, 100, 48, 0), (4, 5, 0.63, 75, 63, 0), (4, 6, 0.30, 100, 30, 0), (5, 6, 0.61, 78, 61, 0)]  # fmt: skip
    corridors = [Corridor(a - 1, b - 1, x, lim, c, e, 4, f"{a}-{b}") for a, b, x, lim, c, e in rows]
    demand = np.array([80, 240, 40, 160, 240, 0.0])
    top = np.array([150, 0, 360, 0, 0, 600.0]) if redispatch else np.array([50, 0, 165, 0, 0, 545.0])
    return cheapest_circuits(corridors, demand, top, None if redispatch else top)


def branch_cost_m(system: EnergySystem, c: Line | Transformer) -> float:
    """Cost of one more circuit or unit in £m."""
    if isinstance(c, Line):
        known = cat.LINE_TYPES.get(c.line_type)
        v = system.get(c.bus_from, Bus).v_nom_kv
        per_km = known.capex_gbp_per_km / 1e6 if known else (0.0045 if c.construction == "overhead" else 0.02) * v
        return per_km * c.length_km
    for t in cat.TRANSFORMER_TYPES.values():
        if abs(t.sn_mva - c.sn_mva) < 1e-6 and abs(t.v_hv_kv - system.get(c.bus_hv, Bus).v_nom_kv) < 1:
            return t.capex_gbp / 1e6
    return 0.012 * c.sn_mva + 0.4


def one_more(system: EnergySystem, id_: str) -> ModelOperation:
    c = system.get(id_)
    key = "circuits" if isinstance(c, Line) else "units"
    return ModelOperation(op="update", id=id_, values={key: getattr(c, key) + 1})


class ReinforcementInput(StudyInput):
    growth_percent: float = Q(2.0, "%", "Demand growth a year", ge=-5, le=20, primary=True, hints=("growth", "grows"))
    horizon_years: Literal[1, 5, 10, 15, 20, 25, 30] = P(20, "Years to plan for", hints=("horizon", "years"))
    n_minus_1: bool = P(True, "Stay within limits after any single outage")
    rating_percent: float = Q(100.0, "%", "Permitted loading after an outage", ge=80, le=150, hints=("rating",))
    wind_percent: float = Q(30.0, "%", "Wind output at the peak", ge=0, le=100, hints=("wind",))
    discount_percent: float = Q(6.0, "%", "Discount rate", ge=0, le=20, hints=("discount",))
    loss_price: float = Q(75.0, "GBP/MWh", "Value of losses", ge=0, primary=True)
    max_steps: int = P(25, "Most reinforcements to consider", ge=1, le=60, advanced=True)


def weak_spots(system: EnergySystem, load: float, p: ReinforcementInput) -> dict[str, Any]:
    """Excess loading by branch, low voltages and isolating outages, intact and after each outage."""
    op = operating_point(system, load=load, wind=p.wind_percent / 100)
    grid = build(system, op, tap_control=True)
    flow = solve(grid, tap_control=True)
    if not flow.converged:
        return {"solved": False, "load": {}, "volt": {}, "cut": [], "losses": None, "peak": None, "cases": []}
    over: dict[str, float] = {}
    volt: dict[str, float] = {}
    cut: list[str] = []
    cases: list[str] = []

    def note(issues: list[dict], case: str) -> None:
        for x in issues:
            store = over if x["type"] == "loading" else volt if x["type"] == "low_voltage" else None
            if store is not None:
                store[x["id"]] = max(store.get(x["id"], 0), x["excess"])
                cases.append(f"{case}: {x['text']}")

    note(severity(system, flow, 100)[1], "Intact")
    if p.n_minus_1:
        fixed = build(system, op)
        for id_, tap in flow.taps.items():
            fixed.net.trafo.loc[fixed.trafo[id_], "tap_pos"] = tap
        for i in flow.branches:
            f = _outage(fixed, i, "circuit")
            name = system.get(i).name
            if not f.converged:
                over[i] = max(over.get(i, 0), 1.0)
                cases.append(f"{name} out: no solution")
                continue
            lost = set(flow.buses) - set(f.buses)
            if lost and any(op.p_mw.get(x.id, 0) > 0 for x in system.of(Load, DistributionNetwork) if x.bus in lost):
                cut.append(i)
                cases.append(f"{name} out: demand loses its supply")
            note(severity(system, f, p.rating_percent)[1], f"{name} out")
    top = max((r["loading_percent"] for r in flow.branches.values()), default=0.0)
    return {"solved": True, "load": over, "volt": volt, "cut": cut, "losses": flow.losses_mw, "peak": top, "cases": cases}


@study("planning.reinforcement", "Long-term network reinforcement", agent="planning", input=ReinforcementInput, needs_model=True, long=True,
       patterns=(r"(network|grid) (reinforcement|planning|investment|upgrade)", r"reinforce\w*", r"(plan|planning) .*(network|grid|transmission)", r"(20|10|30|5)[- ]year (network|grid|transmission) plan", r"when (will|does) .*(overload|need reinforcement)"),
       examples=("Plan network reinforcement for the next 20 years at 2% demand growth",))  # fmt: skip
def reinforcement(ctx: Context, p: ReinforcementInput) -> StudyResult:
    """New circuits and transformers by year as demand grows, so that the network stays within limits with AC power flow and any single outage. Needless ones are taken out again, and a mixed-integer programme gives the lowest possible cost for the intact network."""
    base = ctx.model
    if not any(base.of(Line, Transformer)):
        raise StudyError("The model has no lines or transformers")
    marks = [y for y in (0, 1, 5, 10, 15, 20, 25, 30) if y <= p.horizon_years]
    r = p.discount_percent / 100
    system, plan, stages = base, [], []
    steps = 0
    unresolved: list[str] = []
    for y in marks:
        load = (1 + p.growth_percent / 100) ** y
        w = weak_spots(system, load, p)
        before = w
        added: list[str] = []
        while steps < p.max_steps and (not w["solved"] or w["load"] or w["cut"] or w["volt"]):
            # Rank by the excess that one more circuit removes for each pound.
            options: dict[str, float] = {i: 5.0 for i in w["cut"]}
            for i, v in w["load"].items():
                options[i] = options.get(i, 0) + v
            if not options:
                # Only voltages are low: the branch with the highest loading towards the lowest voltage.
                worst = max(w["volt"], key=lambda b: w["volt"][b]) if w["volt"] else None
                near = [c for c in system.of(Line, Transformer) if worst in c.references().values()] if worst else list(system.of(Line, Transformer))
                if not near:
                    break
                options = {c.id: 1.0 for c in near}
            limit = {c.id: (c.circuits if isinstance(c, Line) else c.units) for c in system.of(Line, Transformer)}
            options = {i: v for i, v in options.items() if limit.get(i, 99) < (8 if isinstance(system.get(i), Line) else 12)}
            if not options:
                break
            pick = max(options, key=lambda i: options[i] / branch_cost_m(system, system.get(i)) ** 0.5)
            system = system.apply([one_more(system, pick)])
            added.append(pick)
            steps += 1
            w = weak_spots(system, load, p)
        # Take out what later additions made needless, dearest first.
        for i in sorted(set(added), key=lambda i: -branch_cost_m(base, base.get(i))):
            c = system.get(i)
            key = "circuits" if isinstance(c, Line) else "units"
            trial = system.apply([ModelOperation(op="update", id=i, values={key: getattr(c, key) - 1})])
            t = weak_spots(trial, load, p)
            if t["solved"] and not (t["load"] or t["cut"] or t["volt"]):
                system, w = trial, t
                added.remove(i)
        cost = sum(branch_cost_m(base, base.get(i)) for i in added)
        for i in dict.fromkeys(added):
            n = added.count(i)
            c = base.get(i)
            plan.append({"year": y, "id": i, "name": c.name, "kind": "Circuit" if isinstance(c, Line) else "Transformer", "count": n, "cost": n * branch_cost_m(base, c), "present": n * branch_cost_m(base, c) / (1 + r) ** y})
        left = [] if w["solved"] and not (w["load"] or w["cut"] or w["volt"]) else w["cases"][:3] or ["No solution"]
        if left:
            unresolved.append(f"Year {y}: {'; '.join(left)}")
        stages.append({"year": y, "demand": load * (sum(x.p_mw for x in base.of(Load)) + sum(d.p_peak_mw for d in base.of(DistributionNetwork))), "problems": len(before["cases"]) if before["solved"] else None, "first": before["cases"][0] if before["cases"] else "", "added": len(added), "cost": cost, "losses": w["losses"], "loading": w["peak"], "left": len(left)})
    total, present = sum(x["cost"] for x in plan), sum(x["present"] for x in plan)
    opex = sum(0.015 * x["cost"] * sum((1 + r) ** -k for k in range(x["year"] + 1, p.horizon_years + 1)) for x in plan)
    loss_years = np.interp(np.arange(1, p.horizon_years + 1), [s["year"] for s in stages], [s["losses"] or 0 for s in stages])
    losses = float(sum(v * 8760 * 0.35 * p.loss_price / 1e6 / (1 + r) ** k for k, v in enumerate(loss_years, 1)))
    checks = Checks()
    checks.add("secure", "Within limits in every year" + (" after any single outage" if p.n_minus_1 else ""), not unresolved, " | ".join(unresolved) or f"{len(marks)} years checked with AC power flow", bad="warning")
    # Lower bound for the intact network.
    final = (1 + p.growth_percent / 100) ** marks[-1]
    bound = network_optimum(base, final, p.wind_percent / 100)
    if bound is not None:
        checks.add("bound", "Not cheaper than the optimum for the intact network", total >= bound.cost - 1e-6, f"Mixed-integer optimum without outages {gbp(bound.cost)}m, this plan {gbp(total)}m")
    first = next((x for x in stages if x["problems"]), None)
    return StudyResult(
        engine=engine("pandapower with genii-energy", "AC power flow for each year and outage; step-by-step additions with removal of needless ones", "pandapower"),
        summary=(f"Over {p.horizon_years} years the network needs {count(sum(x['count'] for x in plan), 'reinforcement')} for {gbp(total)}m, or {gbp(present)}m in present value. " + (f"The first limit is reached {'now' if first['year'] == 0 else 'by year ' + str(first['year'])}: {first['first']}." if first else "") if plan else f"The network needs no reinforcement for {p.horizon_years} years at {p.growth_percent:g} % growth.") + (f" {count(len(unresolved), 'year')} with a limit still broken." if unresolved else ""),
        kpis=[Kpi(key="count", label="Reinforcements", value=sum(x["count"] for x in plan)), Kpi(key="capex_m", label="Investment", value=total, unit="£m"), Kpi(key="present_m", label="Present value of the investment", value=present, unit="£m"), Kpi(key="opex_m", label="Present value of upkeep", value=opex, unit="£m"), Kpi(key="loss_m", label="Present value of losses", value=losses, unit="£m"), Kpi(key="final_loading", label="Highest loading in the last year, intact", value=stages[-1]["loading"], unit="%")],
        tables=[Table(key="plan", title="Reinforcements", columns=cols(("year", "Year"), ("name", "Where"), ("kind", "Kind"), ("count", "Number"), ("cost", "Cost", "£m"), ("present", "Present value", "£m")), rows=plan), Table(key="stages", title="Years", columns=cols(("year", "Year"), ("demand", "Peak demand", "MW"), ("problems", "Limits broken before work"), ("added", "Added"), ("cost", "Cost", "£m"), ("loading", "Highest loading", "%"), ("losses", "Losses at peak", "MW")), rows=stages)],
        charts=[Chart(key="cost", title="Investment by year", x_label="Year", x=[str(s["year"]) for s in stages], y_label="Cost", y_unit="£m", traces=[Trace(key="c", label="Investment", values=[s["cost"] for s in stages], style="bar")]), Chart(key="losses", title="Losses at peak after the work", x_label="Year", x=[s["year"] for s in stages], y_label="Losses", y_unit="MW", traces=[Trace(key="l", label="Losses", values=[s["losses"] for s in stages])])],
        checks=checks.items, assumptions=["Demand grows equally everywhere and generation follows the merit order", "Reinforcements are more circuits or units of the kind already there", "Costs of circuits and transformers from the catalogue, illustrative", "Losses over a year: 35 % of the losses at peak"], limitations=["New routes, voltage control equipment and flexible demand are left out", "The step-by-step search does not prove the lowest cost"],
        data={"critical": [x["id"] for x in plan], "operations": [ModelOperation(op="update", id=i, values={("circuits" if isinstance(system.get(i), Line) else "units"): getattr(system.get(i), "circuits" if isinstance(system.get(i), Line) else "units")}).model_dump() for i in dict.fromkeys(x["id"] for x in plan)]},
    )  # fmt: skip


def network_optimum(system: EnergySystem, load: float, wind: float) -> Expansion | None:
    """The mixed-integer optimum for the intact network, for networks small enough to solve in seconds."""
    branches = list(system.of(Line, Transformer))
    buses = list(system.of(Bus))
    if len(branches) > 30:
        return None
    at = {b.id: k for k, b in enumerate(buses)}
    op = operating_point(system, load=load, wind=wind)
    from genii_energy.model.components import ExternalGrid

    demand, supply = np.zeros(len(buses)), np.zeros(len(buses))
    for c in system.components.values():
        bus = getattr(c, "bus", None)
        if bus not in at or c.id not in op.p_mw:
            continue
        (demand if isinstance(c, Load | DistributionNetwork) or c.kind == "electrolyser" else supply)[at[bus]] += op.p_mw[c.id]
    low, high = supply.copy(), supply.copy()
    gap = demand.sum() - supply.sum()
    slack = [at[x.bus] for x in system.of(ExternalGrid)] or [int(np.argmax(supply))]
    for k in slack:
        low[k], high[k] = low[k] + min(gap, 0), high[k] + max(gap, 0)
    demand = demand - np.minimum(low, 0)
    high, low = high - np.minimum(low, 0), np.maximum(low, 0)
    corridors = []
    for c in branches:
        if isinstance(c, Line):
            v = system.get(c.bus_from, Bus).v_nom_kv
            corridors.append(Corridor(at[c.bus_from], at[c.bus_to], c.x_ohm_per_km * c.length_km * 100 / v**2, 3**0.5 * v * c.max_i_ka, branch_cost_m(system, c), c.circuits, 2, c.id))
        else:
            corridors.append(Corridor(at[c.bus_hv], at[c.bus_lv], c.vk_percent / c.sn_mva, c.sn_mva, branch_cost_m(system, c), c.units, 2, c.id))
    got = cheapest_circuits(corridors, demand, high, low, time_limit=10)
    return got if got.ok else None
