"""Electricity and hydrogen as one system: joint optimisation, then the physics of both networks."""

from __future__ import annotations

from typing import Literal

import numpy as np

from genii_energy.engines.generation.dispatch import Options, solve
from genii_energy.engines.generation.studies import (
    ENGINE_METHOD,
    LIMITS,
    HorizonInput,
    ac_check,
    dispatch_charts,
    dispatch_checks,
    dispatch_data,
)
from genii_energy.engines.hydrogen import gas
from genii_energy.engines.hydrogen.transport import solve_network
from genii_energy.fields import P, Q
from genii_energy.model.components import (
    Electrolyser,
    HydrogenNode,
    HydrogenPipeline,
    HydrogenStore,
    SolarFarm,
    WindFarm,
)
from genii_energy.model.system import EnergySystem, ModelOperation
from genii_energy.studies.core import (
    Chart,
    Checks,
    Context,
    Kpi,
    StudyResult,
    Table,
    Trace,
    cols,
    engine,
    fmt,
    study,
)


class IntegratedInput(HorizonInput):
    hours: int = Q(48, "h", "Period", ge=6, le=168, hints=("period", "next", "over"), primary=True)
    region: Literal["open_model", "scotland"] = P(
        "open_model", "Network to study", hints=("scotland",), primary=True
    )
    carbon_price: float = Q(60.0, "GBP/tCO2e", "Carbon price", ge=0, le=1000, hints=("carbon",))
    p_supply_bar: float = Q(70.0, "bar", "Pressure held at the main hydrogen store", gt=2, hints=("pressure",))


def without_hydrogen(system: EnergySystem) -> EnergySystem:
    kinds = (Electrolyser, HydrogenNode, HydrogenPipeline, HydrogenStore)
    return system.apply([ModelOperation(op="update", id=c.id, values={"status": "out_of_service"}) for c in system.of(*kinds)])


@study("system.integrated", "Integrated electricity and hydrogen network", agent="hydrogen", input=IntegratedInput, long=True,
       patterns=(r"integrated .*(electricity|power|energy).*(hydrogen|network|system)", r"(electricity|power) and hydrogen (network|system)", r"hydrogen and (electricity|power) (network|system)"),
       examples=("Design an integrated electricity and hydrogen network for Scotland", "Run the electricity and hydrogen system for the next 48 hours"))  # fmt: skip
def integrated(ctx: Context, p: IntegratedInput) -> StudyResult:
    """Joint least-cost operation of power stations, storage, electrolysers, hydrogen stores and pipelines, followed by an AC power flow of the busiest hour and the hydraulics of the hydrogen network in every hour. A second run without hydrogen shows what the electrolysers change."""
    notes: list[str] = []
    system = ctx.open_model
    usable = system is not None and any(system.of(HydrogenNode)) and any(system.of(Electrolyser)) and any(system.of(HydrogenPipeline))
    if p.region == "scotland" or not usable:
        from genii_energy.templates import scotland

        system = scotland()
        notes.append(f"The network is the reference system '{system.name}', which is synthetic")
        if p.region != "scotland":
            notes.append("The open model has no electrolyser, hydrogen node or pipeline, so the reference system is used")
    ctx.uses(system)
    assert system is not None
    s = p.series(system)
    eng = engine("PyPSA with HiGHS", ENGINE_METHOD + "; pandapower for AC flow; own solver for gas flow", "pypsa")
    o = Options(commitment=False, carbon_price=p.carbon_price)
    d = solve(system, s, o)
    if not d.ok:
        return StudyResult(status="infeasible", engine=eng, summary=d.message)
    plain_system = without_hydrogen(system)
    plain = solve(plain_system, p.series(plain_system), o)
    checks = dispatch_checks(system, d)
    ac = ac_check(system, d, checks)

    # Hydraulics of every hour with the flows of the plan.
    nodes, pipes = list(system.of(HydrogenNode)), list(system.of(HydrogenPipeline))
    stores = sorted(system.of(HydrogenStore), key=lambda x: -x.capacity_kg)
    slack = stores[0].node if stores else nodes[0].id
    hours = len(d.index)
    net: dict[str, np.ndarray] = {n.id: np.full(hours, -n.demand_kg_per_h) for n in nodes}
    for e in system.of(Electrolyser):
        if e.node in net:
            net[e.node] = net[e.node] + d.h2_kg[e.id]
    for x in stores:
        level = d.h2_level[x.id]
        if x.node in net:
            net[x.node] = net[x.node] + np.roll(level, 1) - level
    pressure = {n.id: np.full(hours, np.nan) for n in nodes}
    flow = {q.id: np.zeros(hours) for q in pipes}
    speed, failed, gap = np.zeros(hours), 0, 0.0
    spec = [(q.id, q.node_from, q.node_to, q.length_km, q.diameter_mm, q.roughness_mm) for q in pipes]
    for h in range(hours):
        r = solve_network({i: float(v[h]) / 3600 for i, v in net.items()}, spec, slack, p.p_supply_bar)
        if not r["ok"]:
            failed += 1
            continue
        for i, bar in r["p_bar"].items():
            pressure[i][h] = bar
        for q in pipes:
            flow[q.id][h] = r["flow"][q.id] * 3600
            low_end = min(r["p_bar"][q.node_from], r["p_bar"][q.node_to])
            speed[h] = max(speed[h], gas.velocity(abs(r["flow"][q.id]), low_end, q.diameter_mm))
            gap = max(gap, abs(flow[q.id][h] - d.p[q.id][h]))
    c = Checks()
    c.add("h2_solved", "Hydrogen hydraulics solved in every hour", failed == 0, f"{hours - failed} of {hours} hours")
    bad = [n.name for n in nodes if not (np.nanmin(pressure[n.id]) >= n.p_min_bar and np.nanmax(pressure[n.id]) <= n.p_max_bar)]
    c.add("h2_pressure", "Hydrogen pressures within limits in every hour", not bad, ", ".join(bad) or f"{len(nodes)} nodes, {hours} hours")
    c.limit("h2_velocity", "Gas velocity", float(speed.max()), 20.0, "m/s", warn=15.0)
    tree = len(pipes) == len(nodes) - 1
    if tree:
        c.add("h2_flow", "The hydraulics carry the flows of the plan", gap < 1.0, f"Largest difference {gap:.2g} kg/h")
    served = 1 - d.h2_unserved_kg / max(sum(n.demand_kg_per_h for n in nodes) * hours, 1e-9)
    c.add("h2_served", "Hydrogen demand is served", served > 0.9999, f"{100 * served:.1f} % of the demand")
    checks += c.items

    made = sum(d.h2_kg.values())
    power = sum(d.p[e.id] for e in system.of(Electrolyser))
    renewable = float(sum(d.p[x.id].sum() for x in system.of(WindFarm, SolarFarm)))
    demand = float(d.demand.sum())
    lost, lost_plain = float(d.curtailed.sum()), float(plain.curtailed.sum()) if plain.ok else float("nan")
    need = sum(n.demand_kg_per_h for n in nodes)
    lowest = min(nodes, key=lambda n: np.nanmin(pressure[n.id]))
    text = f"Over {hours} hours the electrolysers use {fmt(float(power.sum()))} MWh and make {fmt(float(made.sum()) / 1000)} t of hydrogen for a demand of {fmt(need * hours / 1000)} t. "
    text += f"The lowest hydrogen pressure is {np.nanmin(pressure[lowest.id]):.1f} bar at {lowest.name}. "
    if plain.ok:
        text += f"Curtailed wind and solar falls from {fmt(lost_plain)} MWh without hydrogen to {fmt(lost)} MWh. " if lost_plain - lost > 1 else f"Curtailment is {fmt(lost)} MWh, the same as without hydrogen. "
    if ac:
        text += f"In the busiest hour the electricity network loses {fmt(ac['losses_mw'])} MW."
    iso = s.iso()
    rows = [{"id": q.id, "name": q.name, "peak": float(np.abs(flow[q.id]).max()), "mean": float(np.abs(flow[q.id]).mean()), "mw": float(np.abs(flow[q.id]).max()) * 0.03333, "drop": float(np.nanmax(np.abs(pressure[q.node_from] - pressure[q.node_to])))} for q in pipes]
    data = dispatch_data(d, iso) | {"h2_bar": pressure, "h2_flow_kg_per_h": flow, "system": system.model_dump(mode="json") if system is not ctx.open_model else None}
    return StudyResult(
        engine=eng, summary=text,
        kpis=[
            Kpi(key="h2_t", label="Hydrogen produced", value=float(made.sum()) / 1000, unit="t"), Kpi(key="electrolysis_mwh", label="Electricity to electrolysers", value=float(power.sum()), unit="MWh"),
            Kpi(key="load_percent", label="Use of the electrolysers", value=100 * float(power.sum()) / (sum(e.p_max_mw for e in system.of(Electrolyser)) * hours), unit="%"),
            Kpi(key="renewable_percent", label="Wind and solar against total demand", value=100 * renewable / (demand + float(power.sum())), unit="%"),
            Kpi(key="curtailed_mwh", label="Curtailed wind and solar", value=lost, unit="MWh"), Kpi(key="curtailed_plain_mwh", label="Curtailed without hydrogen", value=lost_plain, unit="MWh"),
            Kpi(key="p_min_bar", label="Lowest hydrogen pressure", value=float(np.nanmin(pressure[lowest.id])), unit="bar"), Kpi(key="emissions_t", label="Emissions of power stations", value=d.emissions_t, unit="tCO2e"),
            *([Kpi(key="losses_mw", label="Electricity losses in the busiest hour", value=ac["losses_mw"], unit="MW")] if ac else []),
        ],
        tables=[
            Table(key="pipelines", title="Hydrogen pipelines", columns=cols(("name", "Pipeline"), ("peak", "Highest flow", "kg/h"), ("mean", "Mean flow", "kg/h"), ("mw", "Highest flow", "MW"), ("drop", "Largest pressure drop", "bar")), rows=rows),
            Table(key="nodes", title="Hydrogen nodes", columns=cols(("name", "Node"), ("use", "Use"), ("demand", "Demand", "kg/h"), ("low", "Lowest pressure", "bar"), ("high", "Highest pressure", "bar")), rows=[{"id": n.id, "name": n.name, "use": n.use, "demand": n.demand_kg_per_h, "low": float(np.nanmin(pressure[n.id])), "high": float(np.nanmax(pressure[n.id]))} for n in nodes]),
        ],
        charts=[*dispatch_charts(system, d, iso), Chart(key="pressure", title="Hydrogen pressure", x_label="Time", x=iso, y_label="Pressure", y_unit="bar", traces=[Trace(key=n.id, label=n.name, values=pressure[n.id]) for n in nodes])],
        checks=checks, assumptions=[*notes, *s.notes, "Storage and hydrogen stores end the period as full as they began", f"The store at {system.get(slack).name} holds {p.p_supply_bar:g} bar"],
        limitations=[*LIMITS, "The gas flow is steady within each hour. Gas stored by packing the pipes is not used"], data=data,
    )  # fmt: skip
