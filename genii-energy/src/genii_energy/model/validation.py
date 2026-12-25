"""Checks of a system before any calculation. Findings do not change the model."""

from __future__ import annotations

from collections import defaultdict
from typing import Literal

from pydantic import BaseModel

from genii_energy import catalogue as cat
from genii_energy.model.components import (
    Bus,
    DistributionNetwork,
    Electrolyser,
    ExternalGrid,
    Generator,
    HvdcLink,
    HydrogenPipeline,
    Line,
    Load,
    SolarFarm,
    Storage,
    Switch,
    Transformer,
    WindFarm,
)
from genii_energy.model.system import EnergySystem


class Finding(BaseModel):
    level: Literal["error", "warning", "info"]
    code: str
    message: str
    component: str | None = None


def open_branches(system: EnergySystem) -> set[str]:
    """Lines and transformers disconnected by an open switch."""
    return {s.line for s in system.of(Switch) if not s.closed}


def islands(system: EnergySystem) -> list[set[str]]:
    """Groups of AC buses joined by lines and transformers in service."""
    parent = {b.id: b.id for b in system.of(Bus) if b.current == "ac"}

    def root(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    opened = open_branches(system)
    for branch in system.of(Line, Transformer):
        a, b = (branch.bus_from, branch.bus_to) if isinstance(branch, Line) else (branch.bus_hv, branch.bus_lv)
        if branch.id not in opened and a in parent and b in parent:
            parent[root(a)] = root(b)
    groups: dict[str, set[str]] = defaultdict(set)
    for b in parent:
        groups[root(b)].add(b)
    return sorted(groups.values(), key=lambda g: (-len(g), min(g)))


def validate(system: EnergySystem) -> list[Finding]:
    out: list[Finding] = []

    def add(level: Literal["error", "warning", "info"], code: str, message: str, component: str | None = None) -> None:
        out.append(Finding(level=level, code=code, message=message, component=component))

    buses = {b.id: b for b in system.of(Bus, active=False)}
    for c in system.of(
        Line,
        Transformer,
        HvdcLink,
        Generator,
        WindFarm,
        SolarFarm,
        Storage,
        Electrolyser,
        ExternalGrid,
        Load,
        DistributionNetwork,
    ):
        for field, target in c.references().items():
            if field.startswith("bus") and target not in buses:
                add("error", "not_a_bus", f"{c.name} is connected to '{target}', which is not a busbar", c.id)
            elif field.startswith("bus") and not buses[target].active:
                add(
                    "error", "bus_out_of_service", f"{c.name} is in service on {buses[target].name}, which is not", c.id
                )
    if any(f.level == "error" for f in out):
        return out

    for ln in system.of(Line):
        a, b = buses[ln.bus_from], buses[ln.bus_to]
        if ln.bus_from == ln.bus_to:
            add("error", "line_loop", f"{ln.name} starts and ends at the same busbar", ln.id)
        if abs(a.v_nom_kv - b.v_nom_kv) > 0.02 * a.v_nom_kv:
            add(
                "error",
                "voltage_mismatch",
                f"{ln.name} joins {a.v_nom_kv:g} kV and {b.v_nom_kv:g} kV. That needs a transformer",
                ln.id,
            )
        if a.v_nom_kv >= 100 and ln.r_ohm_per_km > ln.x_ohm_per_km:
            add("warning", "r_above_x", f"{ln.name}: resistance above reactance is unusual at {a.v_nom_kv:g} kV", ln.id)
        if ln.construction == "cable" and a.v_nom_kv >= 220 and ln.length_km > 60:
            add(
                "warning",
                "long_ac_cable",
                f"{ln.name}: an AC cable of {ln.length_km:g} km at {a.v_nom_kv:g} kV uses much of its rating for charging current",
                ln.id,
            )
    for t in system.of(Transformer):
        if buses[t.bus_hv].v_nom_kv < buses[t.bus_lv].v_nom_kv:
            add("error", "transformer_reversed", f"{t.name}: the high-voltage side has the lower voltage", t.id)

    if buses:
        sources = {g.bus for g in system.of(ExternalGrid)}
        forming = {g.bus for g in system.of(Generator) if cat.GENERATION[g.technology].synchronous} | {
            s.bus for s in system.of(Storage) if s.grid_forming
        }
        loads: dict[str, float] = defaultdict(float)
        for ld in system.of(Load):
            loads[ld.bus] += ld.p_mw
        for d in system.of(DistributionNetwork):
            loads[d.bus] += d.p_peak_mw
        for e in system.of(Electrolyser):
            loads[e.bus] += e.p_max_mw
        for group in islands(system):
            if group & sources:
                continue
            demand = sum(loads[b] for b in group)
            names = ", ".join(sorted(buses[b].name for b in group)[:3])
            if any(h.bus_to in group and h.converter == "vsc" and h.bus_from not in group for h in system.of(HvdcLink)):
                add("info", "held_by_link", f"{names}: the converter of the HVDC link holds the voltage")
            elif group & forming:
                add(
                    "info",
                    "islanded",
                    f"{names}: no external grid; the largest synchronous machine or grid-forming inverter sets the voltage",
                )
            elif demand or len(buses) == 1 or len(group) > 1:
                add(
                    "warning",
                    "no_source",
                    f"{names}: nothing sets the voltage here. A power flow needs an external grid, a synchronous machine or a grid-forming inverter",
                )

    for s in system.of(Storage):
        if s.hours < 0.25 or s.hours > 1000:
            add(
                "warning",
                "storage_hours",
                f"{s.name}: {s.hours:.3g} hours at full power. Check that MW and MWh are not swapped",
                s.id,
            )
        t = cat.STORAGE[s.technology]
        rte = s.charge_efficiency * s.discharge_efficiency
        if rte > t.round_trip_efficiency + 0.08:
            add(
                "warning",
                "storage_efficiency",
                f"{s.name}: a round trip of {rte:.0%} is high for {t.label.lower()}",
                s.id,
            )
    for w in system.of(WindFarm):
        if w.turbine not in cat.TURBINES:
            add("error", "unknown_turbine", f"{w.name}: there is no turbine '{w.turbine}' in the catalogue", w.id)
        else:
            built = w.turbines * cat.TURBINES[w.turbine].rated_mw
            if abs(built - w.p_max_mw) > 0.15 * w.p_max_mw:
                add(
                    "warning",
                    "turbine_count",
                    f"{w.name}: {w.turbines} turbines make {built:g} MW, not {w.p_max_mw:g} MW",
                    w.id,
                )
    for f in system.of(SolarFarm):
        ratio = f.p_dc_mw / f.p_ac_mw
        if not 0.9 <= ratio <= 1.8:
            add("warning", "dc_ac_ratio", f"{f.name}: a DC to AC ratio of {ratio:.2f} is unusual", f.id)
    for g in system.of(Generator):
        limit = {"ccgt": 0.65, "ocgt": 0.45, "coal": 0.50, "nuclear": 0.42, "biomass": 0.45}.get(g.technology)
        if limit and g.efficiency > limit:
            add(
                "warning",
                "efficiency",
                f"{g.name}: an efficiency of {g.efficiency:.0%} is above what the technology reaches",
                g.id,
            )
    for p in system.of(HydrogenPipeline):
        if p.node_from == p.node_to:
            add("error", "pipe_loop", f"{p.name} starts and ends at the same node", p.id)
    for sw in system.of(Switch):
        target = system.components[sw.line]
        if not isinstance(target, Line | Transformer):
            add("error", "switch_target", f"{sw.name} does not act on a line or a transformer", sw.id)
        elif sw.bus not in target.references().values():
            add("error", "switch_bus", f"{sw.name} is not at an end of {target.name}", sw.id)
    for c in system.components.values():
        if c.location is None and c.kind in ("substation", "wind_farm", "solar_farm", "generator"):
            add("info", "no_location", f"{c.name} has no position, so it is not on the map", c.id)
    return out
