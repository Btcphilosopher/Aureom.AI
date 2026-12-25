"""Least-cost operation of a system: merit order, unit commitment, reserve, storage, hydrogen and network limits.

PyPSA builds the optimisation and HiGHS solves it. After a run with on/off decisions the same problem is solved again as a
linear programme with those decisions fixed, because only a linear programme gives prices.
"""

from __future__ import annotations

import logging
import warnings
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from genii_energy import catalogue as cat
from genii_energy.engines.grid.operating_point import marginal_cost
from genii_energy.engines.profiles import Series
from genii_energy.model.components import (
    Bus,
    DistributionNetwork,
    Electrolyser,
    ExternalGrid,
    Generator,
    HvdcLink,
    HydrogenNode,
    HydrogenPipeline,
    HydrogenStore,
    Line,
    Load,
    SolarFarm,
    Storage,
    Transformer,
    WindFarm,
)
from genii_energy.model.system import EnergySystem

for _name in ("pypsa", "linopy", "highspy"):
    logging.getLogger(_name).setLevel(logging.ERROR)

UNSERVED = 6000.0
"""GBP/MWh. Value of lost load used by the GB cash-out arrangements."""
RESERVE_SHORT = 1000.0
H2_UNSERVED = 15.0


@dataclass
class Options:
    commitment: bool = True
    network: bool = True
    reserve_percent: float = 5.0
    reserve_mw: float = 0.0
    carbon_price: float = 60.0
    fuel_prices: dict[str, float] = field(default_factory=dict)
    gas_limit_mwh: float | None = None
    h2_price: float = 0.0
    """GBP/kg paid for hydrogen above the demand at the nodes. Zero: only the demand is made."""
    cyclic: bool = True
    outages: dict[str, tuple[int, int]] = field(default_factory=dict)
    fixed_soc: dict[str, float] = field(default_factory=dict)
    flexible_demand: bool = True
    time_limit_s: float = 45.0


@dataclass
class Dispatch:
    ok: bool
    message: str
    index: pd.DatetimeIndex
    p: dict[str, np.ndarray] = field(default_factory=dict)
    """MW by component. Sources positive; storage negative when charging; demand and electrolysers as consumption."""
    available: dict[str, np.ndarray] = field(default_factory=dict)
    soc: dict[str, np.ndarray] = field(default_factory=dict)
    h2_level: dict[str, np.ndarray] = field(default_factory=dict)
    branch: dict[str, np.ndarray] = field(default_factory=dict)
    branch_limit: dict[str, float] = field(default_factory=dict)
    on: dict[str, np.ndarray] = field(default_factory=dict)
    price: np.ndarray = field(default_factory=lambda: np.zeros(0))
    price_bus: dict[str, np.ndarray] = field(default_factory=dict)
    unserved: np.ndarray = field(default_factory=lambda: np.zeros(0))
    moved: np.ndarray = field(default_factory=lambda: np.zeros(0))
    link_loss: np.ndarray = field(default_factory=lambda: np.zeros(0))
    h2_unserved_kg: float = 0.0
    h2_kg: dict[str, np.ndarray] = field(default_factory=dict)
    reserve: np.ndarray = field(default_factory=lambda: np.zeros(0))
    reserve_needed: np.ndarray = field(default_factory=lambda: np.zeros(0))
    demand: np.ndarray = field(default_factory=lambda: np.zeros(0))
    cost: dict[str, float] = field(default_factory=dict)
    emissions_t: float = 0.0
    starts: dict[str, int] = field(default_factory=dict)
    gap: float = 0.0
    objective: float = 0.0
    binding: dict[str, int] = field(default_factory=dict)

    @property
    def curtailed(self) -> np.ndarray:
        return sum((self.available[k] - self.p[k] for k in self.available), np.zeros(len(self.index)))

    @property
    def total_cost(self) -> float:
        return sum(self.cost.values())


def _s_max_mva(system: EnergySystem, c: Line | Transformer) -> float:
    if isinstance(c, Line):
        thermal = 3**0.5 * system.get(c.bus_from, Bus).v_nom_kv * c.max_i_ka * c.circuits
        return min(thermal, c.transfer_limit_mw or thermal)
    return c.sn_mva * c.units


def solve(system: EnergySystem, series: Series, options: Options | None = None) -> Dispatch:
    """Find the cheapest operation that serves demand within the limits."""
    import pypsa

    o = options or Options()
    n = pypsa.Network()
    hours = len(series.index)
    n.set_snapshots(pd.RangeIndex(hours))
    result = Dispatch(True, "", series.index)
    net = o.network and any(system.of(Line, Transformer))
    where = (lambda b: b) if net else (lambda b: "system")
    for carrier in ("AC", "H2"):
        n.add("Carrier", carrier)
    if net:
        for b in system.of(Bus):
            n.add("Bus", b.id, v_nom=b.v_nom_kv, carrier="AC")
    else:
        n.add("Bus", "system", carrier="AC")
    if net:
        for ln in system.of(Line):
            s = _s_max_mva(system, ln)
            result.branch_limit[ln.id] = s
            n.add(
                "Line",
                ln.id,
                bus0=ln.bus_from,
                bus1=ln.bus_to,
                x=ln.x_ohm_per_km * ln.length_km / ln.circuits,
                r=ln.r_ohm_per_km * ln.length_km / ln.circuits,
                s_nom=s,
            )
        for t in system.of(Transformer):
            s = _s_max_mva(system, t)
            result.branch_limit[t.id] = s
            n.add(
                "Transformer",
                t.id,
                bus0=t.bus_hv,
                bus1=t.bus_lv,
                x=t.vk_percent / 100,
                r=t.vkr_percent / 100,
                s_nom=s,
                model="pi",
            )

    def outage(id_: str) -> np.ndarray:
        up = np.ones(hours)
        if id_ in o.outages:
            a, b = o.outages[id_]
            up[max(a, 0) : b + 1] = 0
        return up

    # Demand. A flexible share may move within a day; the auxiliary load of storage is added to it.
    demand = np.zeros(hours)
    at_bus: dict[str, np.ndarray] = {}
    for c in system.of(Load, DistributionNetwork):
        p = series.demand[c.id] * outage(c.id)
        at_bus[where(c.bus)] = at_bus.get(where(c.bus), np.zeros(hours)) + p
        demand += p
        result.p[c.id] = p
        flex = c.flexible_share if isinstance(c, Load) and o.flexible_demand else 0.0
        if flex > 0:
            n.add(
                "StorageUnit",
                f"flex:{c.id}",
                bus=where(c.bus),
                p_nom=flex * c.p_mw,
                max_hours=4,
                efficiency_store=1,
                efficiency_dispatch=1,
                cyclic_state_of_charge=True,
                marginal_cost=4.0,
            )
    for s in system.of(Storage):
        if s.auxiliary_mw:
            at_bus[where(s.bus)] = at_bus.get(where(s.bus), np.zeros(hours)) + s.auxiliary_mw
            demand = demand + s.auxiliary_mw
    for b, p in at_bus.items():
        n.add("Load", f"load:{b}", bus=b, p_set=p)
        n.add("Generator", f"unserved:{b}", bus=b, p_nom=1.0, p_max_pu=np.maximum(p, 0) + 1e-9, marginal_cost=UNSERVED)
    result.demand = demand

    for w in system.of(WindFarm):
        pu = series.wind[w.id] * outage(w.id)
        result.available[w.id] = pu * w.p_max_mw
        n.add(
            "Generator",
            w.id,
            bus=where(w.bus),
            p_nom=w.p_max_mw,
            p_max_pu=pu,
            marginal_cost=cat.GENERATION["wind_offshore" if w.offshore else "wind_onshore"].variable_opex_gbp_per_mwh
            * 0.01,
        )
    for f in system.of(SolarFarm):
        pu = series.solar[f.id] * outage(f.id)
        result.available[f.id] = pu * f.p_ac_mw
        n.add("Generator", f.id, bus=where(f.bus), p_nom=f.p_ac_mw, p_max_pu=pu, marginal_cost=0.0)
    units: list[Generator] = []
    for g in system.of(Generator):
        if g.condenser:
            result.p[g.id] = np.zeros(hours)
            continue
        units.append(g)
        up = outage(g.id)
        for a, b in g.outages:
            up[max(a, 0) : b + 1] = 0
        top = up * (g.p_max_mw if g.technology != "hydro" else g.p_max_mw * 1.0) / g.p_max_mw
        extra: dict[str, Any] = {}
        ramp = min(1.0, g.ramp_mw_per_h / g.p_max_mw)
        can_commit = o.commitment and (g.p_min_mw > 0 or g.start_cost_gbp > 0) and up.min() > 0
        if can_commit:
            start = max(ramp, g.p_min_mw / g.p_max_mw)
            extra = {
                "committable": True,
                "p_min_pu": g.p_min_mw / g.p_max_mw,
                "start_up_cost": g.start_cost_gbp,
                "min_up_time": min(g.min_up_h, hours),
                "min_down_time": min(g.min_down_h, hours),
                "up_time_before": 1000,
                "ramp_limit_start_up": start,
                "ramp_limit_shut_down": start,
            }
        if ramp < 1 and up.min() > 0:
            extra |= {"ramp_limit_up": ramp, "ramp_limit_down": ramp}
        n.add(
            "Generator",
            g.id,
            bus=where(g.bus),
            p_nom=g.p_max_mw,
            p_max_pu=top,
            marginal_cost=marginal_cost(g, o.carbon_price, o.fuel_prices),
            **extra,
        )
    trades: list[str] = []
    for x in system.of(ExternalGrid):
        trades.append(x.id)
        up = outage(x.id)
        size = max(x.import_max_mw, x.export_max_mw, 1e-6)
        # A small spread between buying and selling stops circular trade.
        n.add(
            "Generator",
            x.id,
            bus=where(x.bus),
            p_nom=size,
            p_max_pu=up * x.import_max_mw / size,
            p_min_pu=0.0,
            marginal_cost=series.price[x.id] + 0.5,
        )
        n.add(
            "Generator",
            f"export:{x.id}",
            bus=where(x.bus),
            p_nom=size,
            p_max_pu=0.0,
            p_min_pu=-up * x.export_max_mw / size,
            marginal_cost=series.price[x.id] - 0.5,
        )
    for h in system.of(HvdcLink):
        up = outage(h.id)
        loss = (
            2 * h.converter_loss_percent / 100
            + h.r_ohm_per_km * h.length_km * 2 * (h.p_max_mw / (2 * h.v_dc_kv)) ** 2 / h.p_max_mw
        )
        if h.bus_to is None:
            trades.append(h.id)
            n.add(
                "Generator",
                h.id,
                bus=where(h.bus_from),
                p_nom=h.p_max_mw,
                p_max_pu=up * (1 - loss),
                marginal_cost=series.price[h.id] / (1 - loss) + 0.5,
            )
            n.add(
                "Generator",
                f"export:{h.id}",
                bus=where(h.bus_from),
                p_nom=h.p_max_mw,
                p_max_pu=0.0,
                p_min_pu=-up,
                marginal_cost=series.price[h.id] * (1 - loss) - 0.5,
            )
        elif net:
            for tag, a, b in (("", h.bus_from, h.bus_to), ("back:", h.bus_to, h.bus_from)):
                n.add(
                    "Link",
                    f"{tag}{h.id}",
                    bus0=a,
                    bus1=b,
                    p_nom=h.p_max_mw,
                    p_max_pu=up,
                    efficiency=1 - loss,
                    marginal_cost=0.1,
                )
    stores = list(system.of(Storage))
    for s in stores:
        up = outage(s.id)
        usable = s.e_mwh * (s.soc_max - s.soc_min)
        tech = cat.STORAGE[s.technology]
        start_soc = o.fixed_soc.get(s.id, s.soc_initial)
        n.add("StorageUnit", s.id, bus=where(s.bus), p_nom=s.p_discharge_mw, p_max_pu=up, p_min_pu=-up * s.p_charge_mw / s.p_discharge_mw, max_hours=usable / s.p_discharge_mw,
              efficiency_store=s.charge_efficiency, efficiency_dispatch=s.discharge_efficiency, standing_loss=1 - (1 - s.self_discharge_per_day) ** (1 / 24),
              cyclic_state_of_charge=o.cyclic, state_of_charge_initial=0.0 if o.cyclic else (start_soc - s.soc_min) * s.e_mwh, marginal_cost=tech.variable_opex_gbp_per_mwh)  # fmt: skip
    _hydrogen(system, n, where, outage, o, hours, result)

    reserve_need = o.reserve_percent / 100 * demand + o.reserve_mw
    committed = [g.id for g in units if g.id in n.generators.index and bool(n.generators.at[g.id, "committable"])]
    fast = [g for g in units if cat.GENERATION[g.technology].dispatchable and g.technology != "nuclear"]

    def extra_constraints(net_: Any, sns: Any) -> None:
        m = net_.model
        if reserve_need.max() > 0:
            need = pd.Series(reserve_need, index=pd.RangeIndex(hours, name="snapshot"))
            short = m.add_variables(lower=0, coords=[need.index], name="reserve-short")
            total: Any = 1 * short
            gen_p = m.variables["Generator-p"]
            rhs = need.copy()
            for g in fast:
                r = m.add_variables(
                    lower=0,
                    upper=g.ramp_mw_per_h / 4 if g.ramp_mw_per_h < g.p_max_mw else g.p_max_mw,
                    coords=[need.index],
                    name=f"reserve-{g.id}",
                )
                if g.id in committed:
                    m.add_constraints(
                        gen_p.sel(name=g.id, drop=True)
                        + r
                        - g.p_max_mw * m.variables["Generator-status"].sel(name=g.id, drop=True)
                        <= 0,
                        name=f"reserve-room-{g.id}",
                    )
                else:
                    m.add_constraints(
                        gen_p.sel(name=g.id, drop=True) + r
                        <= pd.Series(
                            n.get_switchable_as_dense("Generator", "p_max_pu")[g.id] * g.p_max_mw, index=need.index
                        ),
                        name=f"reserve-room-{g.id}",
                    )
                total = total + r
            for x in system.of(ExternalGrid):
                r = m.add_variables(lower=0, coords=[need.index], name=f"reserve-{x.id}")
                m.add_constraints(gen_p.sel(name=x.id, drop=True) + r <= x.import_max_mw, name=f"reserve-room-{x.id}")
                total = total + r
            for s in stores:
                r = m.add_variables(
                    lower=0, upper=s.p_discharge_mw + s.p_charge_mw, coords=[need.index], name=f"reserve-{s.id}"
                )
                m.add_constraints(
                    m.variables["StorageUnit-p_dispatch"].sel(name=s.id, drop=True)
                    - m.variables["StorageUnit-p_store"].sel(name=s.id, drop=True)
                    + r
                    <= s.p_discharge_mw,
                    name=f"reserve-room-{s.id}",
                )
                # Half an hour of energy must stand behind the reserve.
                m.add_constraints(
                    0.5 / s.discharge_efficiency * r
                    - m.variables["StorageUnit-state_of_charge"].sel(name=s.id, drop=True)
                    <= 0,
                    name=f"reserve-energy-{s.id}",
                )
                total = total + r
            m.add_constraints(total >= rhs, name="reserve")
            m.objective = m.objective + RESERVE_SHORT * short.sum()
        if o.gas_limit_mwh is not None:
            gas = [g for g in units if g.fuel == "natural_gas"]
            if gas:
                burn: Any = sum(
                    (m.variables["Generator-p"].sel(name=g.id, drop=True) * (1 / g.efficiency)).sum() for g in gas
                )
                m.add_constraints(burn <= o.gas_limit_mwh, name="gas-limit")

    settings = {"output_flag": False, "mip_rel_gap": 1e-3, "time_limit": o.time_limit_s, "threads": 2}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        status, condition = n.optimize(
            solver_name="highs",
            extra_functionality=extra_constraints,
            solver_options=settings,
            log_to_console=False,
            include_objective_constant=False,
            progress=False,
        )
        if status != "ok" and n.model.objective.value is None:
            return Dispatch(False, f"The dispatch problem has no solution ({condition})", series.index, demand=demand)
        frames = _read(n)
        result.gap = 0.0 if not committed else 1e-3
        result.objective = float(n.model.objective.value)
        if committed:
            for name in ("status", "start_up", "shut_down"):
                v = n.model.variables[f"Generator-{name}"]
                fixed = v.solution.round()
                v.lower, v.upper = fixed, fixed
                v.attrs["binary"] = False
                v.attrs["integer"] = False
            n.model.solve(solver_name="highs", output_flag=False, threads=2, log_to_console=False, progress=False)
    balance = n.model.constraints["Bus-nodal_balance"].dual.to_pandas()
    _collect(system, result, frames, balance, series, o, net, units, committed, trades, reserve_need, n)
    return result


def _hydrogen(system: EnergySystem, n: Any, where: Any, outage: Any, o: Options, hours: int, result: Dispatch) -> None:
    electrolysers = list(system.of(Electrolyser))
    nodes = list(system.of(HydrogenNode))
    if not electrolysers and not nodes:
        return
    pipes = any(system.of(HydrogenPipeline))
    # Without pipes every node shares one balance.
    spot = (lambda i: i or "hydrogen") if pipes else (lambda i: "hydrogen")
    for name in {spot(x.id) for x in nodes} | {spot(e.node) for e in electrolysers}:
        n.add("Bus", name, carrier="H2")
        n.add("Generator", f"h2unserved:{name}", bus=name, p_nom=1e7, marginal_cost=H2_UNSERVED)
        if o.h2_price > 0:
            n.add(
                "Generator",
                f"h2sold:{name}",
                bus=name,
                p_nom=1e7,
                p_max_pu=0.0,
                p_min_pu=-1.0,
                marginal_cost=o.h2_price,
            )
    for e in electrolysers:
        n.add(
            "Link",
            e.id,
            bus0=where(e.bus),
            bus1=spot(e.node),
            p_nom=e.p_max_mw,
            p_max_pu=outage(e.id) * e.availability,
            efficiency=1000 / e.kwh_per_kg,
            marginal_cost=0.5,
        )
    for x in nodes:
        if x.demand_kg_per_h:
            n.add("Load", f"h2:{x.id}", bus=spot(x.id), p_set=x.demand_kg_per_h)
    for s in system.of(HydrogenStore):
        rate = s.max_rate_kg_per_h or s.capacity_kg
        n.add("Bus", f"store:{s.id}", carrier="H2")
        n.add("Link", f"rate:{s.id}", bus0=spot(s.node), bus1=f"store:{s.id}", p_nom=rate, p_min_pu=-1.0, efficiency=1.0)
        n.add(
            "Store",
            s.id,
            bus=f"store:{s.id}",
            e_nom=s.capacity_kg,
            e_cyclic=o.cyclic,
            e_initial=s.capacity_kg * s.level_initial,
        )
    for pipe in system.of(HydrogenPipeline):
        area = np.pi * (pipe.diameter_mm / 1000) ** 2 / 4
        capacity = area * 15 * pipe.p_max_bar * 0.7 * 1e5 * 0.002016 / (1.04 * 8.314 * 283.15) * 3600
        # A very small cost per kilogram keeps gas from moving back and forth for no reason.
        for tag, a, b in (("", pipe.node_from, pipe.node_to), ("back:", pipe.node_to, pipe.node_from)):
            n.add("Link", f"{tag}{pipe.id}", bus0=spot(a), bus1=spot(b), p_nom=capacity, efficiency=1.0, marginal_cost=1e-3)


def _read(n: Any) -> dict[str, pd.DataFrame]:
    return {
        "gen": n.generators_t.p.copy(), "su": n.storage_units_t.p.copy(), "soc": n.storage_units_t.state_of_charge.copy(), "link": n.links_t.p0.copy(),
        "store": n.stores_t.e.copy(), "line": n.lines_t.p0.copy(), "trafo": n.transformers_t.p0.copy(), "status": n.generators_t.status.copy(),
    }  # fmt: skip


def _collect(
    system: EnergySystem,
    r: Dispatch,
    f: dict[str, pd.DataFrame],
    balance: Any,
    series: Series,
    o: Options,
    net: bool,
    units: list[Generator],
    committed: list[str],
    trades: list[str],
    need: np.ndarray,
    n: Any,
) -> None:
    gen, hours = f["gen"], len(r.index)
    col = lambda name: gen[name].to_numpy() if name in gen else np.zeros(hours)  # noqa: E731
    for c in system.of(WindFarm, SolarFarm):
        r.p[c.id] = col(c.id)
    cost = {"fuel": 0.0, "carbon": 0.0, "variable": 0.0, "starts": 0.0, "import": 0.0, "export": 0.0}
    room = np.zeros(hours)
    for g in units:
        p = np.where(np.abs(col(g.id)) < 1e-6, 0, col(g.id))
        r.p[g.id] = p
        fuel = cat.FUELS.get(g.fuel, cat.FUELS["none"])
        price = (
            g.fuel_price_gbp_per_mwh
            if g.fuel_price_gbp_per_mwh is not None
            else o.fuel_prices.get(g.fuel, fuel.price_gbp_per_mwh)
        )
        burn = p.sum() / g.efficiency
        cost["fuel"] += burn * price
        cost["carbon"] += burn * fuel.emission_t_per_mwh * o.carbon_price
        cost["variable"] += p.sum() * g.variable_opex_gbp_per_mwh
        r.emissions_t += burn * fuel.emission_t_per_mwh
        on = f["status"][g.id].to_numpy().round() if g.id in committed else (p > 1e-6).astype(float)
        r.on[g.id] = on
        r.starts[g.id] = int((np.diff(np.concatenate([[1.0 if g.id in committed else on[0]], on])) > 0.5).sum())
        cost["starts"] += r.starts[g.id] * g.start_cost_gbp
        if cat.GENERATION[g.technology].dispatchable and g.technology != "nuclear":
            room += np.minimum(on * g.p_max_mw - p, g.ramp_mw_per_h / 4 if g.ramp_mw_per_h < g.p_max_mw else g.p_max_mw)
    for t in trades:
        bought, sold = col(t), col(f"export:{t}")
        r.p[t] = bought + sold
        price = series.price[t]
        cost["import"] += float((bought * price).sum())
        cost["export"] += float((sold * price).sum())
        x = system.get(t)
        if isinstance(x, ExternalGrid):
            room += np.maximum(x.import_max_mw - r.p[t], 0)
    for s in system.of(Storage):
        p, soc = f["su"][s.id].to_numpy(), f["soc"][s.id].to_numpy()
        r.p[s.id], r.soc[s.id] = p, soc + s.soc_min * s.e_mwh
        room += np.minimum(s.p_discharge_mw - p, 2 * s.discharge_efficiency * soc)
        cost["variable"] += np.maximum(p, 0).sum() * cat.STORAGE[s.technology].variable_opex_gbp_per_mwh
    r.link_loss = np.zeros(hours)
    r.moved = sum((f["su"][c].to_numpy() for c in f["su"] if c.startswith("flex:")), np.zeros(hours))
    for c in f["su"]:
        if c.startswith("flex:"):
            r.p[c[5:]] = r.p[c[5:]] - f["su"][c].to_numpy()
    r.unserved = sum((gen[c].to_numpy() for c in gen if c.startswith("unserved:")), np.zeros(hours))
    r.unserved = np.where(r.unserved < 1e-5, 0, r.unserved)
    r.h2_unserved_kg = float(sum((gen[c].sum() for c in gen if c.startswith("h2unserved:")), 0.0))
    for e in system.of(Electrolyser):
        r.p[e.id] = f["link"][e.id].to_numpy()
        r.h2_kg[e.id] = r.p[e.id] * 1000 / e.kwh_per_kg
    if net:
        for h in system.of(HvdcLink):
            if h.bus_to is not None:
                # Positive into bus_from. The sending end supplies the losses.
                out, back = f["link"][h.id].to_numpy(), f["link"][f"back:{h.id}"].to_numpy()
                keep = float(n.links.at[h.id, "efficiency"])
                r.p[h.id] = keep * back - out
                r.link_loss = r.link_loss + (1 - keep) * (out + back)
    for s in system.of(HydrogenStore):
        r.h2_level[s.id] = f["store"][s.id].to_numpy()
    for pipe in system.of(HydrogenPipeline):
        r.p[pipe.id] = f["link"][pipe.id].to_numpy() - f["link"][f"back:{pipe.id}"].to_numpy()
    if net:
        for ln in system.of(Line):
            r.branch[ln.id] = f["line"][ln.id].to_numpy()
        for t in system.of(Transformer):
            r.branch[t.id] = f["trafo"][t.id].to_numpy()
        r.binding = {
            i: int((np.abs(v) > 0.999 * r.branch_limit[i]).sum())
            for i, v in r.branch.items()
            if (np.abs(v) > 0.999 * r.branch_limit[i]).any()
        }
    cost["unserved"] = float(r.unserved.sum()) * UNSERVED + r.h2_unserved_kg * H2_UNSERVED
    r.cost = {k: float(v) for k, v in cost.items() if abs(v) > 1e-9}
    r.reserve, r.reserve_needed = room, need
    if "name" in balance.index.names or balance.index.name == "name":
        balance = balance.T
    names = [b.id for b in system.of(Bus)] if net else ["system"]
    r.price_bus = {b: balance[b].to_numpy() for b in names if b in balance}
    weights = {b: np.zeros(hours) for b in r.price_bus}
    for c in system.of(Load, DistributionNetwork):
        b = c.bus if net else "system"
        if b in weights:
            weights[b] = weights[b] + np.maximum(r.p[c.id], 0)
    total = sum(weights.values(), np.zeros(hours))
    r.price = np.where(
        total > 0,
        sum((weights[b] * r.price_bus[b] for b in weights), np.zeros(hours)) / np.maximum(total, 1e-9),
        np.mean(list(r.price_bus.values()), axis=0),
    )
