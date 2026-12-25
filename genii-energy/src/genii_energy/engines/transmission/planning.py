"""What a change does to the existing network."""

from __future__ import annotations

from typing import Any, Literal

import numpy as np
from pydantic import Field

from genii_energy.engines.grid.network import build, solve
from genii_energy.engines.grid.operating_point import operating_point
from genii_energy.engines.grid.power_flow import OperatingInput, flow_tables, point_for
from genii_energy.engines.grid.security import _outage, severity
from genii_energy.fields import P, Q
from genii_energy.model import build as make
from genii_energy.model.components import Bus, ExternalGrid, Line, Substation, Transformer
from genii_energy.model.system import EnergySystem, ModelOperation
from genii_energy.studies.core import (
    Chart,
    Checks,
    Context,
    Kpi,
    StudyError,
    StudyResult,
    Table,
    Trace,
    cols,
    engine,
    fmt,
    study,
)


class ConnectionInput(OperatingInput):
    kind: Literal[
        "industrial_load", "data_centre", "generation", "wind_farm", "solar_farm", "storage", "electrolyser"
    ] = P("industrial_load", "What is connected")
    p_mw: float = Q(100.0, "MW", "Size", gt=0, le=5000, primary=True)
    bus: str | None = P(None, "Busbar (the strongest at a suitable voltage when empty)")
    operations: list[ModelOperation] = Field(
        default_factory=list, title="Other changes to study instead", json_schema_extra={"advanced": True}
    )
    n_minus_1: bool = P(True, "Also study single outages")


def choose_bus(system: EnergySystem, p_mw: float) -> Bus:
    """A busbar at a voltage usual for the size, with the largest thermal capacity of branches behind it."""
    wanted = 400 if p_mw > 400 else 132 if p_mw > 40 else 33 if p_mw > 8 else 11
    buses = [b for b in system.of(Bus) if b.current == "ac"]
    if not buses:
        raise StudyError("The model has no AC busbar to connect to")
    capacity: dict[str, float] = {}
    for ln in system.of(Line):
        for b in (ln.bus_from, ln.bus_to):
            capacity[b] = capacity.get(b, 0) + ln.max_i_ka * ln.circuits * system.get(b, Bus).v_nom_kv * 1.732
    for t in system.of(Transformer):
        for b in (t.bus_hv, t.bus_lv):
            capacity[b] = capacity.get(b, 0) + t.sn_mva * t.units
    distance = min(abs(np.log(b.v_nom_kv / wanted)) for b in buses)
    near = [b for b in buses if abs(np.log(b.v_nom_kv / wanted)) < distance + 0.05]
    return max(near, key=lambda b: capacity.get(b.id, 0))


def _operation(system: EnergySystem, p: ConnectionInput, bus: str) -> ModelOperation:
    if p.kind in ("industrial_load", "data_centre"):
        return make.load(
            system,
            bus=bus,
            p_mw=p.p_mw,
            sector="industrial" if p.kind == "industrial_load" else "data_centre",
            name="New industrial demand" if p.kind == "industrial_load" else "New data centre",
        )
    if p.kind == "generation":
        return make.generator(system, bus=bus, technology="ccgt", p_max_mw=p.p_mw, p_mw=p.p_mw, name="New generation")
    if p.kind == "wind_farm":
        return make.wind_farm(system, bus=bus, p_max_mw=p.p_mw, offshore=p.p_mw >= 200, name="New wind farm")
    if p.kind == "solar_farm":
        return make.solar_farm(system, bus=bus, p_ac_mw=p.p_mw, name="New solar farm")
    if p.kind == "storage":
        return make.storage(system, bus=bus, p_mw=p.p_mw, name="New battery")
    return make.electrolyser(system, bus=bus, p_max_mw=p.p_mw, name="New electrolyser")


def _state(system: EnergySystem, p: ConnectionInput) -> dict[str, Any]:
    op = point_for(Context(system), p)
    grid = build(system, op, tap_control=True)
    flow = solve(grid, tap_control=True)
    if not flow.converged:
        return {"flow": flow, "converged": False}
    out: dict[str, Any] = {
        "flow": flow,
        "converged": True,
        "issues": severity(system, flow, 100)[1],
        "op": op,
        "insecure": {},
    }
    if p.n_minus_1:
        fixed = build(system, op)
        for id_, tap in flow.taps.items():
            fixed.net.trafo.loc[fixed.trafo[id_], "tap_pos"] = tap
        for i in flow.branches:
            f = _outage(fixed, i, "circuit")
            if not f.converged:
                out["insecure"][i] = ["No solution"]
            else:
                text = [x["text"] for x in severity(system, f, 100)[1]]
                if len(f.buses) < len(flow.buses):
                    text.insert(0, "Isolates busbars")
                if text:
                    out["insecure"][i] = text
    return out


@study("transmission.connection_impact", "Impact of a new connection", agent="transmission", input=ConnectionInput, needs_model=True, long=True,
       patterns=(r"impact of (connecting|adding|a new|the new)", r"connect(ing|ion)? .*\b(new|to the grid)\b.*", r"effect of (connecting|adding|a new)", r"what happens if we (add|connect)"), examples=("Model the impact of connecting a new industrial facility to the grid",))  # fmt: skip
def connection_impact(ctx: Context, p: ConnectionInput) -> StudyResult:
    """Solves the network before and after a change, intact and for each single outage, and reports what the change causes."""
    system = ctx.model
    assumptions: list[str] = []
    if p.operations:
        after_system, label, bus = system.apply(p.operations), "the changes", None
    else:
        b = system.get(p.bus, Bus) if p.bus else choose_bus(system, p.p_mw)
        if not p.bus:
            assumptions.append(f"Connected at {b.name}, the strongest busbar at a suitable voltage")
        if "p_mw" not in p.model_fields_set:
            assumptions.append(f"Size not given: {p.p_mw:g} MW")
        op = _operation(system, p, b.id)
        after_system, label, bus = (
            system.apply([op]),
            f"{fmt(p.p_mw)} MW of {p.kind.replace('_', ' ')} at {b.name}",
            b.id,
        )
    before, after = _state(system, p), _state(after_system, p)
    eng = engine("pandapower", "AC power flow before and after, with single outages", "pandapower")
    if not before["converged"]:
        return StudyResult(
            status="not_converged",
            engine=eng,
            summary="The network has no solution before the change, so the change cannot be judged",
        )
    if not after["converged"]:
        return StudyResult(
            status="not_converged",
            engine=eng,
            summary=f"The network cannot carry {label}: the power flow has no solution. It needs reinforcement first",
            assumptions=assumptions,
            data={"bus": bus},
        )
    fb, fa = before["flow"], after["flow"]
    new_issues = [x for x in after["issues"] if x["id"] not in {y["id"] for y in before["issues"]}]
    new_insecure = {i: t for i, t in after["insecure"].items() if i not in before["insecure"]}
    worse = [i for i, t in after["insecure"].items() if i in before["insecure"] and len(t) > len(before["insecure"][i])]
    checks = Checks()
    checks.add(
        "intact",
        "No new limit is broken in the intact network",
        not new_issues,
        "; ".join(x["text"] for x in new_issues) or "Voltages and loadings stay within limits",
    )
    if p.n_minus_1:
        checks.add(
            "n-1",
            "No outage becomes insecure because of the change",
            not new_insecure,
            "; ".join(
                f"{system.get(i).name if i in system.components else i}: {', '.join(t[:2])}"
                for i, t in list(new_insecure.items())[:6]
            )
            or f"{len(before['insecure'])} outages were already insecure before"
            if before["insecure"]
            else "All single outages stay secure",
        )
    for x in after_system.of(ExternalGrid):
        mw = fa.units.get(x.id, {}).get("p_mw", 0.0)
        checks.limit(
            f"import.{x.id}",
            f"{x.name} within its transfer limit",
            abs(mw),
            x.import_max_mw if mw >= 0 else x.export_max_mw,
            "MW",
        )
    rows = []
    for i, r in fa.branches.items():
        was = fb.branches.get(i, {}).get("loading_percent")
        rows.append(
            {
                "id": i,
                "name": after_system.get(i).name,
                "before": was,
                "after": r["loading_percent"],
                "change": r["loading_percent"] - was if was is not None else None,
            }
        )
    rows.sort(key=lambda r: -abs(r["change"] or 1e3))
    volts = [
        {"id": b, "name": after_system.get(b).name, "before": fb.buses.get(b, {}).get("vm_pu"), "after": r["vm_pu"]}
        for b, r in fa.buses.items()
    ]
    verdict = (
        "The connection breaks no new limit"
        if not new_issues and not new_insecure
        else f"It breaks {len(new_issues)} new limit{'s' if len(new_issues) != 1 else ''} in the intact network and makes {len(new_insecure)} more single outage{'s' if len(new_insecure) != 1 else ''} insecure"
    )
    top = rows[:20]
    return StudyResult(
        engine=eng, summary=f"With {label}, losses go from {fmt(fb.losses_mw)} to {fmt(fa.losses_mw)} MW and import from {fmt(fb.external_mw)} to {fmt(fa.external_mw)} MW. {verdict}.",
        kpis=[Kpi(key="losses_change_mw", label="Change in losses", value=fa.losses_mw - fb.losses_mw, unit="MW"), Kpi(key="max_loading_percent", label="Highest loading after", value=max(r["loading_percent"] for r in fa.branches.values()) if fa.branches else 0.0, unit="%"), Kpi(key="new_issues", label="New limits broken, intact", value=len(new_issues), tone="critical" if new_issues else "good"), Kpi(key="new_insecure", label="Outages that become insecure", value=len(new_insecure), tone="critical" if new_insecure else "good", note=f"{len(worse)} already insecure get worse" if worse else "")],
        tables=[Table(key="loading", title="Loading before and after", columns=cols(("name", "Branch"), ("before", "Before", "%", 100), ("after", "After", "%", 100), ("change", "Change", "points")), rows=rows), Table(key="voltage", title="Voltage before and after", columns=cols(("name", "Busbar"), ("before", "Before", "pu"), ("after", "After", "pu")), rows=volts), flow_tables(after_system, fa)[1]],
        charts=[Chart(key="loading", title="Loading before and after", x_label="Branch", x=[r["name"] for r in top], y_label="Loading", y_unit="%", traces=[Trace(key="before", label="Before", values=[r["before"] for r in top], style="bar"), Trace(key="after", label="After", values=[r["after"] for r in top], style="bar")], limits=[{"value": 100, "label": "Rating"}])],
        checks=checks.items, assumptions=[*assumptions, *after["op"].notes], limitations=["Fault levels, harmonics and stability after the change are separate studies", "This is not a connection offer; the network operator decides"],
        data={"bus": bus, "buses": fa.buses, "branches": fa.branches},
    )  # fmt: skip


class TransferInput(OperatingInput):
    source: str | None = P(None, "Sending substation or busbar (the one with most generation when empty)")
    sink: str | None = P(None, "Receiving substation or busbar (the one with most demand when empty)")
    n_minus_1: bool = P(True, "Keep the network secure for single outages")


@study("transmission.transfer_capability", "Transfer capability between two points", agent="transmission", input=TransferInput, needs_model=True, long=True,
       patterns=(r"transfer (capability|limit|capacity) (between|from|across)", r"how much (power|electricity) can .* (carry|transfer|flow)", r"congestion"), examples=("What is the transfer capability between two substations?",))  # fmt: skip
def transfer_capability(ctx: Context, p: TransferInput) -> StudyResult:
    """The added power that can flow from one point to another before a rating is exceeded, intact and after any single outage, from distribution factors, with an AC solution at the limit."""
    from genii_energy.engines.grid import reference

    system = ctx.model
    op = operating_point(
        system,
        load=p.load_percent / 100,
        wind=p.wind_percent / 100,
        solar=p.solar_percent / 100,
        storage=p.storage_percent / 100,
    )
    eng = engine("pandapower", "Distribution factors, confirmed by AC power flow", "pandapower")

    def bus_of(ref: str | None, producing: bool) -> str:
        if ref:
            c = system.get(ref)
            if isinstance(c, Substation):
                inside = [b for b in system.of(Bus) if b.substation == ref]
                if not inside:
                    raise StudyError(f"{c.name} has no busbar")
                return max(inside, key=lambda b: b.v_nom_kv).id
            return system.get(ref, Bus).id
        net: dict[str, float] = {}
        for i, mw in op.p_mw.items():
            c = system.get(i)
            b = getattr(c, "bus", None)
            if b:
                net[b] = net.get(b, 0) + (
                    mw if (c.kind in ("load", "distribution_network", "electrolyser")) != producing else 0
                )
        if not net:
            raise StudyError("Name the two points: the model has no generation or demand to infer them from")
        return max(net, key=lambda b: net[b])

    src, dst = bus_of(p.source, True), bus_of(p.sink, False)
    if src == dst:
        raise StudyError("The two points are the same busbar")
    grid = build(system, op, tap_control=True)
    base = solve(grid, tap_control=True)
    if not base.converged:
        return StudyResult(
            status="not_converged", engine=eng, summary="The network has no solution at this operating point"
        )
    ids = list(base.buses)
    index = {b: i for i, b in enumerate(ids)}
    v_kv = np.array([system.get(b, Bus).v_nom_kv for b in ids])
    outages: list[str | None] = [None, *(list(base.branches) if p.n_minus_1 else [])]
    limits, left_out = [], []
    fixed = build(system, op)
    for id_, tap in base.taps.items():
        fixed.net.trafo.loc[fixed.trafo[id_], "tap_pos"] = tap
    for out in outages:
        c = system.get(out) if out else None
        n = getattr(c, "circuits", getattr(c, "units", 1)) - 1 if c else None
        flow = base if out is None else _outage(fixed, out, "circuit")
        br = reference.branch_admittances(system, index, v_kv, base.taps, system.base_mva, {out: n} if out else None)  # type: ignore[dict-item]
        part = reference.separate_parts(br, len(ids))
        if part[index[src]] != part[index[dst]]:
            if c is None:
                raise StudyError(f"No line or transformer joins {system.get(src).name} and {system.get(dst).name}")
            limits.append({"branch": out, "name": c.name, "outage": c.name, "room_mw": 0.0, "sensitivity": 1.0})
            continue
        if not flow.converged or len(flow.buses) < len(ids):
            left_out.append(c.name if c else "")
            continue
        ptdf = reference.flow_matrices(br, len(ids))
        sens = ptdf[:, index[src]] - ptdf[:, index[dst]]
        for k, i in enumerate(br.ids):
            if abs(sens[k]) < 1e-3:
                continue
            r = flow.branches[i]
            rating = br.limit_mva[k]
            q = max(abs(r["q_from_mvar"]), abs(r["q_to_mvar"]))
            cap = np.sqrt(max(rating**2 - q**2, 0))
            room = (cap - np.sign(sens[k]) * r["p_from_mw"]) / abs(sens[k])
            limits.append(
                {
                    "branch": i,
                    "name": system.get(i).name,
                    "outage": system.get(out).name if out else "Intact network",
                    "room_mw": float(room),
                    "sensitivity": float(sens[k]),
                }
            )
    if not limits:
        raise StudyError("No branch carries power between these two points")
    limits.sort(key=lambda r: r["room_mw"])
    first = limits[0]
    room = first["room_mw"]
    after = solve(build(system, _shift(op, system, src, dst, max(room, 0))))
    checks = Checks()
    checks.add("positive", "There is room for more transfer", room > 0, f"{fmt(room)} MW", value=room)
    if after.converged:
        top = max(r["loading_percent"] for r in after.branches.values())
        checks.add(
            "ac",
            "AC power flow at the limit",
            top < 103,
            f"Highest loading {top:.0f} % in the intact network at the limit",
            bad="warning",
        )
    else:
        checks.add(
            "ac",
            "AC power flow at the limit",
            False,
            "No AC solution there: voltage limits the transfer first",
            bad="warning",
        )
    a, b = system.get(src).name, system.get(dst).name
    return StudyResult(
        engine=eng, summary=f"{fmt(max(room, 0))} MW more can flow from {a} to {b}. The limit is {first['name']}" + (" in the intact network." if first["outage"] == "Intact network" else " when one of its circuits is out." if first["outage"] == first["name"] else f" when {first['outage']} is out."),
        kpis=[Kpi(key="room_mw", label="Additional transfer", value=max(room, 0.0), unit="MW", note=f"{a} to {b}"), Kpi(key="binding", label="First limit", value=first["name"])],
        tables=[Table(key="limits", title="What limits the transfer", columns=cols(("name", "Branch"), ("outage", "Outage"), ("room_mw", "Room", "MW"), ("sensitivity", "Share of transfer on it")), rows=limits[:25])],
        checks=checks.items, assumptions=op.notes, limitations=["Thermal limits. Voltage and stability limits need their own studies"],
        warnings=[f"Outages that leave part of the network without a solution are not counted: {', '.join(left_out)}"] if left_out else [], data={"source": src, "sink": dst, "critical": [first["branch"]]},
    )  # fmt: skip


def _shift(op, system, src: str, dst: str, mw: float):
    """The same operating point with `mw` more made at one busbar and used at another."""
    from copy import deepcopy

    new = deepcopy(op)
    loads = [i for i in new.p_mw if system.get(i).kind in ("load", "distribution_network") and system.get(i).bus == dst]
    sources = [
        i
        for i in new.p_mw
        if system.get(i).kind in ("wind_farm", "solar_farm", "storage", "generator") and system.get(i).bus == src
    ]
    if loads:
        new.p_mw[loads[0]] += mw
    if sources:
        new.p_mw[sources[0]] += mw
    return new
