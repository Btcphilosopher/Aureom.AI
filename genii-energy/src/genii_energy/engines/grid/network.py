"""Translate an energy system into a pandapower network and solve it."""

from __future__ import annotations

import logging
import math
import re
import warnings
from dataclasses import dataclass, field
from typing import Any, Literal

import numpy as np

from genii_energy import catalogue as cat
from genii_energy.engines.grid import reference
from genii_energy.engines.grid.operating_point import OperatingPoint, held_by_link
from genii_energy.model.components import (
    Bus,
    Component,
    DistributionNetwork,
    Electrolyser,
    ExternalGrid,
    Generator,
    HvdcLink,
    Line,
    Load,
    Shunt,
    SolarFarm,
    Storage,
    Transformer,
    WindFarm,
)
from genii_energy.model.system import EnergySystem
from genii_energy.model.validation import islands, open_branches
from genii_energy.studies.core import StudyError

with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    import pandapower as pp
    from pandapower.control import DiscreteTapControl
logging.getLogger("pandapower").setLevel(logging.ERROR)

Method = Literal["newton", "fast_decoupled", "dc"]


def hvdc_loss_mw(link: HvdcLink, p_mw: float) -> float:
    """Converter losses at both ends and resistive loss of a symmetrical monopole at `p_mw`."""
    p = abs(p_mw)
    if p < 1e-9:
        return 0.0
    i_ka = p / (2 * link.v_dc_kv)
    return 2 * link.converter_loss_percent / 100 * p + 2 * link.r_ohm_per_km * link.length_km * i_ka**2


@dataclass
class Grid:
    net: Any
    system: EnergySystem
    bus: dict[str, int] = field(default_factory=dict)
    line: dict[str, int] = field(default_factory=dict)
    trafo: dict[str, int] = field(default_factory=dict)
    gen: dict[str, int] = field(default_factory=dict)
    sgen: dict[str, int] = field(default_factory=dict)
    load: dict[str, int] = field(default_factory=dict)
    ext: dict[str, int] = field(default_factory=dict)
    slack_component: list[str] = field(default_factory=list)
    unsupplied: list[str] = field(default_factory=list)


def build(system: EnergySystem, op: OperatingPoint, *, tap_control: bool = False, short_circuit: bool = False) -> Grid:
    net = pp.create_empty_network(name=system.name, f_hz=system.frequency_hz, sn_mva=system.base_mva)
    g = Grid(net, system)
    for b in system.of(Bus):
        if b.current == "ac":
            g.bus[b.id] = pp.create_bus(net, b.v_nom_kv, name=b.id, min_vm_pu=b.v_min_pu, max_vm_pu=b.v_max_pu)
    if not g.bus:
        raise StudyError("The model has no AC busbar in service")
    opened = open_branches(system)
    for ln in system.of(Line):
        if ln.bus_from in g.bus and ln.bus_to in g.bus:
            g.line[ln.id] = pp.create_line_from_parameters(
                net, g.bus[ln.bus_from], g.bus[ln.bus_to], ln.length_km, ln.r_ohm_per_km, ln.x_ohm_per_km, ln.c_nf_per_km, ln.max_i_ka, name=ln.id, parallel=ln.circuits,
                r0_ohm_per_km=ln.r0_ohm_per_km if ln.r0_ohm_per_km is not None else ln.r_ohm_per_km + 0.15,
                x0_ohm_per_km=ln.x0_ohm_per_km if ln.x0_ohm_per_km is not None else 3 * ln.x_ohm_per_km,
                c0_nf_per_km=ln.c0_nf_per_km if ln.c0_nf_per_km is not None else 0.6 * ln.c_nf_per_km,
                endtemp_degree=80.0, in_service=ln.id not in opened,
            )  # fmt: skip
    for t in system.of(Transformer):
        group = re.sub(r"\d", "", t.vector_group)
        group = {"YNad": "YNyn", "YNa": "YNyn"}.get(group, group)
        g.trafo[t.id] = pp.create_transformer_from_parameters(
            net, g.bus[t.bus_hv], g.bus[t.bus_lv], t.sn_mva, net.bus.vn_kv.at[g.bus[t.bus_hv]], net.bus.vn_kv.at[g.bus[t.bus_lv]], t.vkr_percent, t.vk_percent, t.pfe_kw, t.i0_percent,
            shift_degree=0.0, tap_side="hv", tap_neutral=0, tap_min=t.tap_min, tap_max=t.tap_max, tap_step_percent=t.tap_step_percent, tap_pos=t.tap_pos, tap_changer_type="Ratio",
            name=t.id, parallel=t.units, vector_group=group, vk0_percent=t.vk_percent * 0.9, vkr0_percent=t.vkr_percent * 0.9, mag0_percent=100.0, mag0_rx=0.0, si0_hv_partial=0.9, in_service=t.id not in opened,
        )  # fmt: skip
        if tap_control and t.regulates_lv and t.id not in opened:
            band = max(t.tap_step_percent / 100 * 0.75, 0.0025)
            DiscreteTapControl(net, g.trafo[t.id], t.v_target_pu - band, t.v_target_pu + band, side="lv")
    for x in system.of(ExternalGrid):
        g.ext[x.id] = pp.create_ext_grid(
            net,
            g.bus[x.bus],
            x.vm_pu,
            name=x.id,
            s_sc_max_mva=x.s_sc_max_mva,
            s_sc_min_mva=x.s_sc_min_mva,
            rx_max=x.rx_max,
            rx_min=x.rx_max,
            r0x0_max=x.rx_max,
            x0x_max=1.0,
        )
    _slacks(g, op)
    for gen in system.of(Generator):
        if gen.id in g.slack_component:
            continue
        p = op.p_mw.get(gen.id, 0.0)
        qmax = gen.q_max_mvar if gen.q_max_mvar is not None else 0.5 * gen.p_max_mw
        qmin = gen.q_min_mvar if gen.q_min_mvar is not None else -0.3 * gen.p_max_mw
        synchronous = cat.GENERATION[gen.technology].synchronous
        if p <= 1e-9 and not gen.condenser:
            continue  # Off. A condenser turns at zero output and still holds the voltage.
        if gen.voltage_control and synchronous:
            vn = net.bus.vn_kv.at[g.bus[gen.bus]]
            zn = vn**2 / gen.sn_mva
            g.gen[gen.id] = pp.create_gen(
                net,
                g.bus[gen.bus],
                p,
                vm_pu=gen.vm_pu,
                name=gen.id,
                sn_mva=gen.sn_mva,
                min_q_mvar=qmin,
                max_q_mvar=qmax,
                vn_kv=vn,
                xdss_pu=gen.xdss_pu,
                rdss_ohm=0.05 * gen.xdss_pu * zn,
                cos_phi=gen.power_factor,
            )
        else:
            g.sgen[gen.id] = _sgen(g, gen, gen.bus, p, 0.0, gen.sn_mva)
    for w in system.of(WindFarm):
        p = op.p_mw.get(w.id, 0.0)
        g.sgen[w.id] = _sgen(g, w, w.bus, p, op.q_mvar.get(w.id, 0.0), w.p_max_mw / 0.95)
    for f in system.of(SolarFarm):
        p = op.p_mw.get(f.id, 0.0)
        g.sgen[f.id] = _sgen(g, f, f.bus, p, op.q_mvar.get(f.id, 0.0), f.p_ac_mw / 0.95)
    for s in system.of(Storage):
        if s.id not in g.slack_component:
            g.sgen[s.id] = _sgen(
                g, s, s.bus, op.p_mw.get(s.id, 0.0), op.q_mvar.get(s.id, 0.0), s.p_discharge_mw / s.power_factor
            )
    for h in system.of(HvdcLink):
        p = op.p_mw.get(h.id, h.p_mw)
        loss = hvdc_loss_mw(h, p)
        if h.bus_to is None:
            g.sgen[h.id] = _sgen(g, h, h.bus_from, p, 0.0, h.p_max_mw)
        else:  # Flow into bus_from is positive; the sending end supplies the losses.
            g.sgen[h.id] = _sgen(g, h, h.bus_from, p, 0.0, h.p_max_mw)
            if h.id + "#to" in g.ext:
                continue
            g.sgen[h.id + "#to"] = _sgen(g, h, h.bus_to, -(p + loss) if p >= 0 else -p - loss, 0.0, h.p_max_mw)
    for c in system.of(Load, DistributionNetwork, Electrolyser):
        g.load[c.id] = pp.create_load(net, g.bus[c.bus], op.p_mw.get(c.id, 0.0), op.q_mvar.get(c.id, 0.0), name=c.id)
    for sh in system.of(Shunt):
        pp.create_shunt(net, g.bus[sh.bus], q_mvar=-sh.q_mvar, step=sh.steps, name=sh.id)
    return g


def _sgen(g: Grid, c: Component, bus: str, p: float, q: float, sn: float) -> int:
    return pp.create_sgen(g.net, g.bus[bus], p, q, sn_mva=sn, name=c.id, generator_type="current_source", k=1.1, rx=0.1)


def _slacks(g: Grid, op: OperatingPoint) -> None:
    """Give every island without an external grid a voltage reference, or take it out of service."""
    held = {g.system.get(x).bus for x in g.ext}
    for group in islands(g.system):
        if group & held:
            continue
        link = next((i for i, buses in held_by_link(g.system).items() if buses == group), None)
        if link:  # The converter at the far end holds the voltage and balances the island.
            h = g.system.get(link, HvdcLink)
            level = 1.1 * h.p_max_mw
            g.ext[link + "#to"] = pp.create_ext_grid(g.net, g.bus[h.bus_to], 1.0, name=link, s_sc_max_mva=level, s_sc_min_mva=level, rx_max=0.1, rx_min=0.1, r0x0_max=0.1, x0x_max=1.0)  # type: ignore[index]
            continue
        # A condenser holds the voltage too, and is asked only when no unit of the island runs.
        machines: list[tuple[float, Component, float]] = [
            (m.sn_mva * 1e-6 if m.condenser else m.p_max_mw, m, m.vm_pu)
            for m in g.system.of(Generator)
            if m.bus in group and cat.GENERATION[m.technology].synchronous and (m.condenser or op.p_mw.get(m.id, 1.0) > 0)
        ]
        machines += [
            (s.p_discharge_mw * 0.999, s, 1.0) for s in g.system.of(Storage) if s.bus in group and s.grid_forming
        ]
        if machines:
            _, unit, vm = max(machines, key=lambda x: x[0])
            sn = getattr(unit, "sn_mva", None) or unit.p_discharge_mw  # type: ignore[attr-defined]
            level = sn / getattr(unit, "xdss_pu", 0.9)
            g.ext[unit.id] = pp.create_ext_grid(
                g.net,
                g.bus[unit.bus],
                vm,
                name=unit.id,
                s_sc_max_mva=level,
                s_sc_min_mva=level * 0.8,
                rx_max=0.05,
                rx_min=0.05,
                r0x0_max=0.1,
                x0x_max=1.0,
            )  # type: ignore[attr-defined]
            g.slack_component.append(unit.id)
        else:
            for b in group:
                g.net.bus.loc[g.bus[b], "in_service"] = False
                g.unsupplied.append(b)


@dataclass
class Flow:
    """A solved operating point. All values come from the solver."""

    converged: bool
    method: Method
    iterations: int
    message: str = ""
    buses: dict[str, dict[str, float]] = field(default_factory=dict)
    branches: dict[str, dict[str, float]] = field(default_factory=dict)
    units: dict[str, dict[str, float]] = field(default_factory=dict)
    losses_mw: float = 0.0
    load_mw: float = 0.0
    generation_mw: float = 0.0
    external_mw: float = 0.0
    taps: dict[str, int] = field(default_factory=dict)
    unsupplied: list[str] = field(default_factory=list)
    q_limited: list[str] = field(default_factory=list)


def solve(
    g: Grid,
    method: Method = "newton",
    *,
    q_limits: bool = True,
    tap_control: bool = False,
    init: str = "auto",
    tolerance_mva: float = 1e-8,
) -> Flow:
    net = g.net
    if not g.ext or not net.bus.in_service.any():
        return Flow(False, method, 0, unsupplied=g.unsupplied, message="Nothing holds the voltage: no external grid, running synchronous machine or grid-forming storage is connected")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            if method == "dc":
                pp.rundcpp(net, trafo_model="pi")
            else:
                pp.runpp(
                    net,
                    algorithm="nr" if method == "newton" else "fdbx",
                    init="dc" if init == "auto" and method == "newton" else "flat" if init == "auto" else init,
                    calculate_voltage_angles=True,
                    trafo_model="pi",
                    enforce_q_lims=q_limits,
                    tolerance_mva=tolerance_mva if method == "newton" else 1e-6,
                    max_iteration=40 if method == "newton" else 300,
                    run_control=tap_control,
                )
        except Exception as e:
            name = type(e).__name__
            if "NotConverged" not in name and "Controller" not in name:
                raise
            return Flow(
                False,
                method,
                0,
                message="The power flow did not converge. The operating point may be beyond what the network can carry",
            )
    ppc = net._ppc
    flow = Flow(True, method, int(ppc.get("iterations") or 0), unsupplied=g.unsupplied)
    dc = method == "dc"
    for id_, i in g.bus.items():
        r = net.res_bus.loc[i]
        if np.isfinite(r.vm_pu) or dc:
            flow.buses[id_] = {
                "vm_pu": 1.0 if dc else float(r.vm_pu),
                "va_deg": float(r.va_degree),
                "p_mw": -float(r.p_mw),
                "q_mvar": 0.0 if dc else -float(r.q_mvar),
            }
    for id_, i in g.line.items():
        if not net.line.in_service.at[i]:
            continue
        r = net.res_line.loc[i]
        if not np.isfinite(r.p_from_mw):
            continue
        flow.branches[id_] = {
            "p_from_mw": float(r.p_from_mw),
            "q_from_mvar": 0.0 if dc else float(r.q_from_mvar),
            "p_to_mw": float(r.p_to_mw),
            "q_to_mvar": 0.0 if dc else float(r.q_to_mvar),
            "i_ka": float(r.i_ka),
            "loading_percent": float(r.loading_percent),
            "loss_mw": 0.0 if dc else float(r.pl_mw),
        }
    for id_, i in g.trafo.items():
        if not net.trafo.in_service.at[i]:
            continue
        r = net.res_trafo.loc[i]
        if not np.isfinite(r.p_hv_mw):
            continue
        flow.branches[id_] = {
            "p_from_mw": float(r.p_hv_mw),
            "q_from_mvar": 0.0 if dc else float(r.q_hv_mvar),
            "p_to_mw": float(r.p_lv_mw),
            "q_to_mvar": 0.0 if dc else float(r.q_lv_mvar),
            "i_ka": float(r.i_hv_ka),
            "loading_percent": float(r.loading_percent),
            "loss_mw": 0.0 if dc else float(r.pl_mw),
        }
        flow.taps[id_] = int(net.trafo.tap_pos.at[i])
    for id_, i in g.ext.items():
        r = net.res_ext_grid.loc[i]
        if np.isfinite(r.p_mw):
            flow.units[id_] = {"p_mw": float(r.p_mw), "q_mvar": 0.0 if dc else float(r.q_mvar)}
            if id_ not in g.slack_component and not id_.endswith("#to"):
                flow.external_mw += float(r.p_mw)
    for id_, i in g.gen.items():
        r = net.res_gen.loc[i]
        flow.units[id_] = {"p_mw": float(r.p_mw), "q_mvar": 0.0 if dc else float(r.q_mvar)}
        if q_limits and not dc and np.isfinite(r.vm_pu) and abs(r.vm_pu - net.gen.vm_pu.at[i]) > 1e-5:
            flow.q_limited.append(id_)
    for id_, i in g.sgen.items():
        r = net.res_sgen.loc[i]
        flow.units[id_] = {"p_mw": float(r.p_mw), "q_mvar": float(r.q_mvar) if np.isfinite(r.q_mvar) else 0.0}
    for id_, i in g.load.items():
        r = net.res_load.loc[i]
        flow.units[id_] = {"p_mw": float(r.p_mw), "q_mvar": float(r.q_mvar) if np.isfinite(r.q_mvar) else 0.0}
    flow.losses_mw = sum(b["loss_mw"] for b in flow.branches.values())
    flow.load_mw = sum(flow.units[i]["p_mw"] for i in g.load)
    flow.generation_mw = sum(flow.units[i]["p_mw"] for i in (*g.gen, *g.sgen, *g.slack_component, *(x for x in g.ext if x.endswith("#to"))) if i in flow.units)
    return flow


@dataclass
class Agreement:
    mismatch_mva: float
    """Largest nodal mismatch when the reported voltages are put into independently built admittances."""
    voltage_difference_pu: float
    angle_difference_deg: float
    losses_mw: float
    solved: bool


def cross_check(g: Grid, flow: Flow) -> Agreement:
    """Check a solved AC flow with the independent solver, built from the model and not from pandapower."""
    system, base = g.system, g.system.base_mva
    ids = [b for b in flow.buses]
    index = {b: i for i, b in enumerate(ids)}
    v_kv = np.array([system.get(b, Bus).v_nom_kv for b in ids])
    br = reference.branch_admittances(system, index, v_kv, flow.taps, base)
    shunt = np.zeros(len(ids), complex)
    for sh in system.of(Shunt):
        if sh.bus in index:
            shunt[index[sh.bus]] += 1j * sh.q_mvar * sh.steps / base
    y = reference.admittance_matrix(br, len(ids), shunt)
    v = np.array([flow.buses[b]["vm_pu"] * np.exp(1j * math.radians(flow.buses[b]["va_deg"])) for b in ids])
    s = np.zeros(len(ids), complex)
    ref, pv = [], []
    for name, table in (("gen", g.gen), ("sgen", g.sgen), ("load", g.load), ("ext", g.ext)):
        for id_ in table:
            r = flow.units.get(id_)
            if r is None:
                continue
            c = system.get(id_.split("#")[0])
            bus = (c.bus_to if id_.endswith("#to") else c.bus_from) if isinstance(c, HvdcLink) else c.bus  # type: ignore[attr-defined]
            if bus not in index:
                continue
            s[index[bus]] += (-1 if name == "load" else 1) * complex(r["p_mw"], r["q_mvar"]) / base
            if name == "ext":
                ref.append(index[bus])
            elif name == "gen" and id_ not in flow.q_limited:
                pv.append(index[bus])
    mismatch = float(np.abs(v * np.conj(y @ v) - s).max() * base)
    ref_a = np.unique(np.array(ref, int))
    pv_a = np.setdiff1d(np.array(pv, int), ref_a)
    pq_a = np.setdiff1d(np.arange(len(ids)), np.union1d(ref_a, pv_a))
    v0 = np.ones(len(ids), complex)
    v0[ref_a], v0[pv_a] = v[ref_a], np.abs(v[pv_a])
    sol = reference.newton(y, s, v0, ref_a, pv_a, pq_a)
    if not sol.converged:
        return Agreement(mismatch, math.nan, math.nan, math.nan, False)
    sf, st = reference.branch_power(br, sol.v)
    return Agreement(
        mismatch,
        float(np.abs(np.abs(sol.v) - np.abs(v)).max()),
        float(np.degrees(np.abs(np.angle(sol.v / v))).max()),
        float((sf + st).real.sum() * base),
        True,
    )
