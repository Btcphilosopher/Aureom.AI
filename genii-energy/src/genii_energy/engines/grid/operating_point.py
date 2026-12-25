"""What every component injects or takes at one instant, before losses."""

from __future__ import annotations

from dataclasses import dataclass, field

from genii_energy import catalogue as cat
from genii_energy.model.components import (
    DistributionNetwork,
    Electrolyser,
    ExternalGrid,
    Generator,
    HvdcLink,
    Load,
    SolarFarm,
    Storage,
    WindFarm,
)
from genii_energy.model.system import EnergySystem
from genii_energy.model.validation import islands


def marginal_cost(g: Generator, carbon_price: float = 0.0, fuel_prices: dict[str, float] | None = None) -> float:
    """Short-run marginal cost in GBP/MWh of electricity."""
    fuel = cat.FUELS.get(g.fuel, cat.FUELS["none"])
    price = g.fuel_price_gbp_per_mwh
    if price is None:
        price = (fuel_prices or {}).get(g.fuel, fuel.price_gbp_per_mwh)
    return (price + carbon_price * fuel.emission_t_per_mwh) / g.efficiency + g.variable_opex_gbp_per_mwh


def held_by_link(system: EnergySystem) -> dict[str, set[str]]:
    """HVDC links with a voltage-source converter that alone hold the voltage of the AC island at their far end."""
    sources = {x.bus for x in system.of(ExternalGrid)}
    sources |= {g.bus for g in system.of(Generator) if cat.GENERATION[g.technology].synchronous}
    sources |= {s.bus for s in system.of(Storage) if s.grid_forming}
    out: dict[str, set[str]] = {}
    for h in system.of(HvdcLink):
        if h.bus_to is None or h.converter != "vsc":
            continue
        group = next((g for g in islands(system) if h.bus_to in g), set())
        if group and not group & sources and h.bus_from not in group and not any(group == v for v in out.values()):
            out[h.id] = group
    return out


@dataclass
class OperatingPoint:
    p_mw: dict[str, float] = field(default_factory=dict)
    """Generation positive for sources, consumption positive for loads, by component."""
    q_mvar: dict[str, float] = field(default_factory=dict)
    demand_mw: float = 0.0
    generation_mw: float = 0.0
    balance_mw: float = 0.0
    """Generation minus demand before losses. The external grid covers the difference."""
    notes: list[str] = field(default_factory=list)


def operating_point(
    system: EnergySystem,
    *,
    load: float = 1.0,
    wind: float = 0.6,
    solar: float = 0.0,
    carbon_price: float = 60.0,
    storage: float = 0.0,
    overrides: dict[str, float] | None = None,
    availability: bool = False,
    use_set_points: bool = True,
) -> OperatingPoint:
    """A plausible instant. Set points in the model are used; other dispatchable plant follows the merit order.

    `load`, `wind` and `solar` are shares of peak demand and of installed capacity. `storage` is discharge as a share of
    its rated power, negative to charge.
    """
    fixed = overrides or {}
    op = OperatingPoint()
    for ld in system.of(Load):
        op.p_mw[ld.id] = fixed.get(ld.id, ld.p_mw * load)
        op.q_mvar[ld.id] = ld.reactive_mvar * (op.p_mw[ld.id] / ld.p_mw if ld.p_mw else 0)
    for d in system.of(DistributionNetwork):
        op.p_mw[d.id] = fixed.get(d.id, d.p_peak_mw * load - d.pv_mw * solar)
        op.q_mvar[d.id] = d.reactive_mvar * load
    for e in system.of(Electrolyser):
        op.p_mw[e.id] = fixed.get(e.id, e.p_mw if e.p_mw is not None and use_set_points else e.p_max_mw)
        op.q_mvar[e.id] = 0.0
    demand = sum(op.p_mw.values())

    supply = 0.0
    for w in system.of(WindFarm):
        p = w.p_mw if w.p_mw is not None and use_set_points else w.p_max_mw * wind
        op.p_mw[w.id] = fixed.get(w.id, min(p, w.export_limit_mw or p))
        supply += op.p_mw[w.id]
    for f in system.of(SolarFarm):
        p = f.p_mw if f.p_mw is not None and use_set_points else f.p_ac_mw * solar
        op.p_mw[f.id] = fixed.get(f.id, min(p, f.export_limit_mw or p))
        supply += op.p_mw[f.id]
    for s in system.of(Storage):
        p = (
            s.p_mw
            if s.p_mw is not None and use_set_points
            else storage * (s.p_discharge_mw if storage >= 0 else s.p_charge_mw)
        )
        op.p_mw[s.id] = fixed.get(s.id, p)
        supply += op.p_mw[s.id]
    held = held_by_link(system)
    for h in system.of(HvdcLink):
        op.p_mw[h.id] = fixed.get(h.id, h.p_mw)
        if h.id in held and h.id not in fixed:
            # The link balances an island that has no other source of voltage.
            there = [c for c in system.components.values() if c.active and getattr(c, "bus", None) in held[h.id]]
            net = sum(op.p_mw.get(c.id, 0) * (-1 if isinstance(c, Load | DistributionNetwork | Electrolyser) else 1) for c in there)
            op.p_mw[h.id] = max(-h.p_max_mw, min(h.p_max_mw, net))
            if abs(net) > h.p_max_mw:
                op.notes.append(f"{h.name} is full: {abs(net) - h.p_max_mw:.0f} MW cannot pass")
        if h.bus_to is None:
            supply += op.p_mw[h.id]

    free: list[Generator] = []
    for g in system.of(Generator):
        if g.condenser:
            op.p_mw[g.id] = 0.0
        elif g.id in fixed or (g.p_mw is not None and use_set_points):
            op.p_mw[g.id] = fixed.get(g.id, g.p_mw or 0.0)
            supply += op.p_mw[g.id]
        else:
            free.append(g)
    # The external grid takes its place in the merit order, with its import limit.
    imports = sorted((x.price_gbp_per_mwh, x.import_max_mw) for x in system.of(ExternalGrid))
    for g in sorted(free, key=lambda x: marginal_cost(x, carbon_price)):
        cost = marginal_cost(g, carbon_price)
        cheaper = 0.0 if g.fuel == "uranium" else sum(limit for price, limit in imports if price < cost)
        # One per cent is left for network losses, which imports would otherwise cover beyond their limit.
        room = demand * 1.01 - supply - cheaper if cheaper else demand - supply
        top = g.p_max_mw * (g.availability if availability else 1.0)
        # A unit cannot run below its minimum; the external grid then imports less.
        fits = room >= g.p_min_mw or (room > 0 and demand - supply >= g.p_min_mw)
        if room <= 1e-9 or not fits:
            op.p_mw[g.id] = 0.0
            if cheaper and demand - supply > 0 and room <= 1e-9:
                op.notes.append(f"{g.name} is off: imports are cheaper than its marginal cost of £{cost:.0f}/MWh")
        else:
            op.p_mw[g.id] = min(top, max(room, g.p_min_mw))
        supply += op.p_mw[g.id]
    alone = not system.of(ExternalGrid)
    for g in sorted(free, key=lambda x: marginal_cost(x, carbon_price)) if alone else ():
        # What is missing may be less than any unit's minimum. The cheapest then runs at its minimum all the same.
        if demand - supply <= 1e-6 * demand:
            break
        if op.p_mw[g.id] == 0:
            op.p_mw[g.id] = max(g.p_min_mw, min(g.p_max_mw, demand - supply))
            supply += op.p_mw[g.id]
    surplus = supply - demand * 1.01
    weather = [c for c in (*system.of(WindFarm), *system.of(SolarFarm)) if c.id not in fixed and op.p_mw[c.id] > 0]
    if surplus > 0 and weather and alone:
        # Nobody outside takes what is left over, so wind and solar are turned down together.
        most = sum(op.p_mw[c.id] for c in weather)
        cut = min(surplus, most)
        for c in weather:
            op.p_mw[c.id] *= 1 - cut / most
        supply -= cut
        op.notes.append(f"{cut:,.0f} MW of wind and solar is turned down, because demand is lower and there is no grid outside the model")
    op.demand_mw, op.generation_mw, op.balance_mw = demand, supply, supply - demand
    return op
