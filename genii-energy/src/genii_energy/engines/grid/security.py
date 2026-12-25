"""Contingency analysis and voltage stability."""

from __future__ import annotations

from typing import Any, Literal

import numpy as np

from genii_energy.engines.grid.network import Flow, build, cross_check, solve
from genii_energy.engines.grid.power_flow import OperatingInput, point_for
from genii_energy.fields import P, Q
from genii_energy.model.components import (
    Bus,
    ExternalGrid,
    Generator,
    HvdcLink,
    Line,
    SolarFarm,
    Storage,
    Transformer,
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
    study,
)


class ContingencyInput(OperatingInput):
    element: str | None = P(None, "Only the outage of this line, transformer or unit (every one when empty)")
    lines: bool = P(True, "Outages of line circuits")
    transformers: bool = P(True, "Outages of transformers")
    units: bool = P(True, "Outages of generating units and interconnectors")
    whole_double_circuits: bool = P(False, "Also lose both circuits of double-circuit lines (N-D)", hints=("double",))
    post_fault_rating_percent: float = Q(
        100.0, "%", "Permitted loading after a fault", ge=80, le=150, hints=("rating",)
    )


def severity(system, flow: Flow, rating: float) -> tuple[float, list[dict[str, Any]]]:
    issues: list[dict[str, Any]] = []
    for i, r in flow.branches.items():
        if r["loading_percent"] > rating + 1e-6:
            issues.append(
                {
                    "id": i,
                    "type": "loading",
                    "text": f"{system.get(i).name} {r['loading_percent']:.0f} %",
                    "excess": r["loading_percent"] / rating - 1,
                }
            )
    for b, r in flow.buses.items():
        bus = system.get(b, Bus)
        if r["vm_pu"] < bus.v_min_pu - 1e-6:
            issues.append(
                {
                    "id": b,
                    "type": "low_voltage",
                    "text": f"{bus.name} {r['vm_pu']:.3f} pu",
                    "excess": (bus.v_min_pu - r["vm_pu"]) * 5,
                }
            )
        elif r["vm_pu"] > bus.v_max_pu + 1e-6:
            issues.append(
                {
                    "id": b,
                    "type": "high_voltage",
                    "text": f"{bus.name} {r['vm_pu']:.3f} pu",
                    "excess": (r["vm_pu"] - bus.v_max_pu) * 5,
                }
            )
    return sum(x["excess"] for x in issues), issues


@study("grid.contingency", "N-1 security", agent="grid", input=ContingencyInput, needs_model=True, long=True,
       patterns=(r"n[ -]?1\b", r"contingenc(y|ies)", r"security analysis", r"(loss|outage|trip) of (a|any|one|each|every)( single)? (line|circuit|transformer|generator|unit)", r"(lose|losing|loses|without) (any|one|each|every|a single|a)( single| one)? (line|circuit|branch|transformer|generator|unit|element)"), examples=("Run an N-1 security analysis",))  # fmt: skip
def contingency(ctx: Context, p: ContingencyInput) -> StudyResult:
    """Takes out each circuit, transformer and unit in turn and solves the full AC power flow. An outage that isolates busbars or does not converge is reported, never skipped."""
    system = ctx.model
    op = point_for(ctx, p)
    eng = engine("pandapower", "Full AC power flow for each outage", "pandapower")
    # Taps are set before the fault and stay there: tap changers are slower than the period this study is about.
    base_grid = build(system, op, tap_control=True)
    base = solve(base_grid, tap_control=True)
    if not base.converged:
        return StudyResult(
            status="not_converged",
            engine=eng,
            summary="The intact network has no solution at this operating point, so outages were not studied",
        )
    grid = build(system, op)
    net = grid.net
    for id_, tap in base.taps.items():
        net.trafo.loc[grid.trafo[id_], "tap_pos"] = tap
    _, base_issues = severity(system, base, p.post_fault_rating_percent)

    cases: list[tuple[str, str, str]] = []
    if p.element and p.element not in system.components:
        raise StudyError(f"There is no '{p.element}' in the model")
    if p.lines or p.element:
        for ln in system.of(Line):
            if ln.id in base.branches:
                cases.append((ln.id, "circuit", f"{ln.name}, one circuit" if ln.circuits > 1 else ln.name))
                if p.whole_double_circuits and ln.circuits > 1:
                    cases.append((ln.id, "all", f"{ln.name}, all circuits"))
    if p.transformers or p.element:
        cases += [
            (t.id, "circuit", f"{t.name}, one unit" if t.units > 1 else t.name)
            for t in system.of(Transformer)
            if t.id in base.branches
        ]
    if p.units or p.element:
        cases += [
            (u.id, "unit", u.name)
            for u in system.of(Generator, WindFarm, HvdcLink, Storage)
            if abs(op.p_mw.get(u.id, 0)) > 1e-6 and u.id not in grid.slack_component
        ]
    if p.element:
        cases = [x for x in cases if x[0] == p.element]
        if not cases:
            raise StudyError(f"{system.get(p.element).name} carries nothing at this operating point, or is no line, transformer or unit")
    rows: list[dict[str, Any]] = []
    for id_, kind, label in cases:
        flow = _outage(grid, id_, kind)
        base_bus = set(base.buses)
        if not flow.converged:
            rows.append(
                {
                    "id": id_,
                    "outage": label,
                    "result": "No solution",
                    "severity": 1e3,
                    "max_loading_percent": None,
                    "v_min_pu": None,
                    "detail": "The network cannot carry this operating point after the outage",
                    "lost_mw": None,
                }
            )
            continue
        lost = base_bus - set(flow.buses)
        lost_mw = sum(op.p_mw.get(i, 0) for i in grid.load if system.get(i).bus in lost)  # type: ignore[attr-defined]
        score, issues = severity(system, flow, p.post_fault_rating_percent)
        if lost:
            issues.insert(
                0,
                {
                    "id": next(iter(lost)),
                    "type": "isolated",
                    "text": f"{fmt(lost_mw)} MW of demand loses its supply"
                    if lost_mw
                    else f"{', '.join(system.get(b).name for b in sorted(lost))} isolated",
                    "excess": 1.0,
                },
            )
            score += 10 + lost_mw / 10
        rows.append({
            "id": id_, "outage": label, "severity": score, "result": "Isolates busbars" if lost else "Limits exceeded" if issues else "Secure", "lost_mw": lost_mw,
            "max_loading_percent": max((b["loading_percent"] for b in flow.branches.values()), default=0.0), "v_min_pu": min(b["vm_pu"] for b in flow.buses.values()),
            "detail": "; ".join(x["text"] for x in issues), "issues": [x["id"] for x in issues],
        })  # fmt: skip
    if not rows:
        raise StudyError("There is nothing to take out of service with these choices")
    rows.sort(key=lambda r: (-r["severity"], -(r["max_loading_percent"] or 0)))
    bad = [r for r in rows if r["result"] != "Secure"]
    checks = Checks()
    checks.add(
        "base",
        "The intact network is within limits",
        not base_issues,
        "; ".join(x["text"] for x in base_issues) or "No limit exceeded before an outage",
        bad="warning",
    )
    checks.add(
        "secure",
        "Secure for this outage" if p.element else "Secure for every single outage",
        not bad,
        f"{len(bad)} of {len(rows)} break a limit" if bad else f"{len(rows)} outages studied",
        value=len(bad),
    )
    a = cross_check(base_grid, base)
    checks.add(
        "independent",
        "An independent solver confirms the intact network",
        a.solved and a.voltage_difference_pu < 1e-6,
        f"Voltage difference {a.voltage_difference_pu:.1e} pu",
    )
    worst = rows[0]
    text = f"{len(rows)} outages were solved. " + (
        f"{len(bad)} {'breaks' if len(bad) == 1 else 'break'} a limit. The most severe is {worst['outage']}: {worst['detail'] or worst['result'].lower()}."
        if bad
        else f"All stay within limits. The highest loading is {fmt(max(r['max_loading_percent'] for r in rows))} %."
    )
    if p.element:
        text = f"{worst['outage']} was taken out of service. " + (f"This breaks a limit: {worst['detail'] or worst['result'].lower()}." if bad else f"The network stays within limits: the highest loading is {fmt(worst['max_loading_percent'])} % and the lowest voltage {worst['v_min_pu']:.3f} pu.")
    critical = {i for r in bad for i in r.get("issues", [])}
    shown = rows[:25]
    return StudyResult(
        engine=eng, summary=text,
        kpis=[Kpi(key="outages", label="Outages studied", value=len(rows)), Kpi(key="insecure", label="Outages that break a limit", value=len(bad), tone="critical" if bad else "good"), Kpi(key="worst_loading_percent", label="Highest loading after an outage", value=max(r["max_loading_percent"] or 0 for r in rows), unit="%")],
        tables=[Table(key="outages", title="Outages by severity", columns=cols(("outage", "Outage"), ("result", "Result"), ("max_loading_percent", "Highest loading", "%", p.post_fault_rating_percent), ("v_min_pu", "Lowest voltage", "pu"), ("lost_mw", "Demand lost", "MW"), ("detail", "What happens")), rows=rows)],
        charts=[Chart(key="severity", title="Highest loading after each outage", x_label="Outage", x=[r["outage"] for r in shown], y_label="Loading", y_unit="%", traces=[Trace(key="loading", label="Highest loading", values=[r["max_loading_percent"] for r in shown], style="bar")], limits=[{"value": p.post_fault_rating_percent, "label": "Permitted"}])],
        checks=checks.items, assumptions=["Transformer taps stay where they were before the fault", "The external grid replaces lost generation", *op.notes],
        limitations=["Steady state after each outage. Whether the system reaches it is a question for the stability studies"], data={"critical": sorted(critical), "buses": base.buses, "branches": base.branches},
    )  # fmt: skip


def _outage(grid, id_: str, kind: str) -> Flow:
    """Solve with one element out, then put it back."""
    net = grid.net
    if kind == "unit":
        changes = []
        for table, index in (("gen", grid.gen), ("sgen", grid.sgen)):
            for key in (id_, id_ + "#to"):
                if key in index:
                    changes.append((net[table], index[key]))
        if id_ + "#to" in grid.ext:  # A link that holds the voltage of an island.
            changes.append((net.ext_grid, grid.ext[id_ + "#to"]))
        for df, i in changes:
            df.loc[i, "in_service"] = False
        flow = solve(grid)
        for df, i in changes:
            df.loc[i, "in_service"] = True
        return flow
    df, i = (net.line, grid.line[id_]) if id_ in grid.line else (net.trafo, grid.trafo[id_])
    parallel = int(df.parallel.at[i])
    if kind == "all" or parallel == 1:
        df.loc[i, "in_service"] = False
    else:
        df.loc[i, "parallel"] = parallel - 1
    flow = solve(grid)
    df.loc[i, "in_service"], df.loc[i, "parallel"] = True, parallel
    return flow


class VoltageStabilityInput(OperatingInput):
    bus: str | None = P(None, "Raise demand only at this busbar (all demand when empty)")
    steps: int = P(24, "Points on the curve", ge=8, le=80, advanced=True)
    margin_percent: float = Q(5.0, "%", "Margin wanted before collapse", ge=0, le=100, hints=("margin",))


@study("grid.voltage_stability", "Voltage stability", agent="grid", input=VoltageStabilityInput, needs_model=True, long=True,
       patterns=(r"voltage (stability|collapse)", r"\bpv curve", r"loadability", r"how much (more )?(load|demand)"), examples=("How close is this network to voltage collapse?",))  # fmt: skip
def voltage_stability(ctx: Context, p: VoltageStabilityInput) -> StudyResult:
    """Raises demand until the power flow has no solution, and finds that point by bisection. Generators stop holding voltage at their reactive limits; the external grid supplies the added demand."""
    system = ctx.model
    op = point_for(ctx, p)
    eng = engine("pandapower", "Load scaling to the last solution, bisection", "pandapower")
    grid = build(system, op, tap_control=True)
    first = solve(grid, tap_control=True)
    if not first.converged:
        return StudyResult(
            status="not_converged",
            engine=eng,
            summary="There is no solution at the present demand, so there is no margin to measure",
        )
    loads = [i for i in grid.load if p.bus is None or system.get(i).bus == p.bus]  # type: ignore[attr-defined]
    p0 = grid.net.load.p_mw.copy()
    q0 = grid.net.load.q_mvar.copy()
    rows = [grid.load[i] for i in loads]
    base = float(p0.loc[rows].sum()) if rows else 0.0
    if base <= 0:
        raise StudyError("There is no demand to raise at this busbar" if p.bus else "There is no demand to raise")

    def at(scale: float) -> Flow:
        grid.net.load["p_mw"], grid.net.load["q_mvar"] = p0.copy(), q0.copy()
        grid.net.load.loc[rows, "p_mw"] = p0.loc[rows] * scale
        grid.net.load.loc[rows, "q_mvar"] = q0.loc[rows] * scale
        return solve(grid)

    lo, hi, flows = 1.0, 2.0, {1.0: first}
    while (f := at(hi)).converged and hi < 64:
        flows[hi], lo, hi = f, hi, hi * 1.6
    for _ in range(16):
        mid = (lo + hi) / 2
        f = at(mid)
        if f.converged:
            flows[mid], lo = f, mid
        else:
            hi = mid
        if hi - lo < 5e-4 * lo:
            break
    for scale in np.linspace(1, lo, p.steps)[1:-1]:
        if (f := at(float(scale))).converged:
            flows[float(scale)] = f
    scales = sorted(flows)
    last = flows[lo]
    weak = min(
        last.buses, key=lambda b: last.buses[b]["vm_pu"] / max(first.buses[b]["vm_pu"], 0.1) if b in first.buses else 9
    )
    # The first point where a voltage leaves its limits is usually reached before collapse.
    secure = next((s for s in scales if severity(system, flows[s], 100)[0] > 0), None)
    margin = 100 * (lo - 1)
    watch = sorted(last.buses, key=lambda b: last.buses[b]["vm_pu"])[:4]
    checks = Checks()
    checks.add(
        "margin",
        f"Margin of at least {p.margin_percent:g} %",
        margin >= p.margin_percent,
        f"{margin:.1f} % more demand before collapse",
        value=margin,
    )
    where = system.get(p.bus).name if p.bus else "all busbars"
    text = f"Demand at {where} can rise from {fmt(base)} MW to {fmt(base * lo)} MW, {margin:.0f} % more, before the voltage collapses. {system.get(weak).name} is the weakest busbar, at {last.buses[weak]['vm_pu']:.2f} pu there."
    if secure is not None and secure < lo:
        text += (
            f" A voltage or loading limit is broken much earlier, at {fmt(base * secure)} MW."
            if secure > 1
            else " A limit is already broken at the present demand."
        )
    return StudyResult(
        engine=eng, summary=text,
        kpis=[Kpi(key="margin_percent", label="Margin to collapse", value=margin, unit="%"), Kpi(key="p_max_mw", label="Demand at the last solution", value=base * lo, unit="MW"), Kpi(key="p_secure_mw", label="Demand where a limit is first broken", value=base * secure if secure else None, unit="MW")],
        charts=[Chart(key="pv", title="Voltage against demand", x_label="Demand", x_unit="MW", x=[base * s for s in scales], y_label="Voltage", y_unit="pu", traces=[Trace(key=b, label=system.get(b).name, values=[flows[s].buses.get(b, {}).get("vm_pu") for s in scales]) for b in watch])],
        checks=checks.items, assumptions=["Demand rises at constant power factor", "Taps stay where they are at the first point"],
        limitations=["The last converged solution is close to the nose of the curve, not a proof of it. Load dynamics and tap action are not in the model"], data={"weakest": weak, "buses": last.buses},
    )  # fmt: skip


class HostingInput(StudyInput):
    bus: str | None = P(None, "Busbar (every busbar when empty)")
    kind: Literal["generation", "demand"] = P("generation", "What is connected")
    load_percent: float = Q(40.0, "%", "Demand at the time, share of peak", ge=0, le=200)
    wind_percent: float = Q(80.0, "%", "Wind output at the time", ge=0, le=100)
    solar_percent: float = Q(0.0, "%", "Solar output at the time", ge=0, le=100)
    ceiling_mw: float = Q(3000.0, "MW", "Stop at", gt=0)


@study("planning.hosting_capacity", "Connection capacity at each busbar", agent="planning", input=HostingInput, needs_model=True, long=True,
       patterns=(r"(hosting|connection|spare|available|headroom)\s*capacity", r"headroom", r"where (can|could|should) (i|we) connect"), examples=("Where can we connect more generation?",))  # fmt: skip
def hosting_capacity(ctx: Context, p: HostingInput) -> StudyResult:
    """The largest generation or demand each busbar takes before a rating or voltage limit is broken in the intact network, from the AC power flow by bisection."""
    system = ctx.model
    from genii_energy.engines.grid.operating_point import operating_point

    op = operating_point(system, load=p.load_percent / 100, wind=p.wind_percent / 100, solar=p.solar_percent / 100)
    import pandapower as pp

    grid = build(system, op, tap_control=True)
    base = solve(grid, tap_control=True)
    eng = engine("pandapower", "AC power flow with bisection at each busbar", "pandapower")
    if not base.converged:
        return StudyResult(
            status="not_converged", engine=eng, summary=base.message or "The network has no solution at this operating point"
        )
    _, base_issues = severity(system, base, 100)
    known = {x["id"] for x in base_issues}
    targets = [p.bus] if p.bus else list(base.buses)
    sign = 1 if p.kind == "generation" else -1
    rows = []
    limits_ext = sum(x.export_max_mw if sign > 0 else x.import_max_mw for x in system.of(ExternalGrid)) or p.ceiling_mw
    probe = pp.create_sgen(grid.net, 0, 0.0)
    alone = not system.of(ExternalGrid)
    plant = {c.id: op.p_mw.get(c.id, 0.0) for c in (*system.of(Generator), *system.of(WindFarm), *system.of(SolarFarm))}
    total = sum(plant.values())
    spare = sum(g.p_max_mw - op.p_mw.get(g.id, 0.0) for g in system.of(Generator) if not g.condenser)
    for b in targets:
        grid.net.sgen.loc[probe, "bus"] = grid.bus[b]

        def limiting(mw: float) -> str | None:
            grid.net.sgen.loc[probe, "p_mw"] = sign * mw
            if alone:  # Without a grid outside, the other plant gives way or makes the difference.
                if sign > 0 and mw > total:
                    return "Demand of the whole system"
                if sign < 0 and mw > spare:
                    return "Generation that is left"
                for name, table in (("gen", grid.gen), ("sgen", grid.sgen)):
                    for i, n in table.items():
                        if i in plant:
                            grid.net[name].loc[n, "p_mw"] = plant[i] * (1 - sign * mw / total)
            f = solve(grid)
            if not f.converged:
                return "No power-flow solution"
            if sign * -f.external_mw > limits_ext:
                return "Transfer limit of the external grid"
            fresh = [x for x in severity(system, f, 100)[1] if x["id"] not in known]
            return fresh[0]["text"] if fresh else None

        why = limiting(p.ceiling_mw)
        lo, hi = (p.ceiling_mw, p.ceiling_mw) if why is None else (0.0, p.ceiling_mw)
        while hi - lo > max(1.0, 0.01 * hi):
            mid = (lo + hi) / 2
            reason = limiting(mid)
            if reason:
                hi, why = mid, reason
            else:
                lo = mid
        rows.append(
            {
                "id": b,
                "name": system.get(b).name,
                "v_nom_kv": system.get(b, Bus).v_nom_kv,
                "capacity_mw": lo,
                "limit": why or f"None up to {p.ceiling_mw:,.0f} MW",
            }
        )
    rows.sort(key=lambda r: -r["capacity_mw"])
    checks = Checks()
    checks.add(
        "base",
        "The network is within limits before the connection",
        not base_issues,
        "; ".join(x["text"] for x in base_issues) or "No limit exceeded",
        bad="warning",
    )
    best = rows[0]
    free = best["capacity_mw"] == p.ceiling_mw
    why = best["limit"][0].lower() + best["limit"][1:]
    if best["capacity_mw"] == 0:
        text = f"No more {p.kind} fits at {'any busbar' if len(rows) > 1 else best['name']} at this operating point. The limit that is reached already: {why}."
    elif rows[-1]["capacity_mw"] == p.ceiling_mw:
        text = f"{'Every busbar' if len(rows) > 1 else best['name']} takes {fmt(p.ceiling_mw)} MW of new {p.kind}, the most this study tries, without reaching a limit."
    elif len(rows) > 1:
        text = f"{best['name']} takes the most new {p.kind}: {fmt(best['capacity_mw'])} MW, {'the most this study tries' if free else f'limited by {why}'}. The least is {fmt(rows[-1]['capacity_mw'])} MW at {rows[-1]['name']}."
    else:
        text = f"{best['name']} takes {fmt(best['capacity_mw'])} MW of new {p.kind}. The limit is: {best['limit']}."
    return StudyResult(
        engine=eng, summary=text,
        kpis=[Kpi(key="best_mw", label="Highest connection capacity", value=best["capacity_mw"], unit="MW", note=best["name"])],
        tables=[Table(key="capacity", title="Connection capacity", columns=cols(("name", "Busbar"), ("v_nom_kv", "Voltage", "kV"), ("capacity_mw", "Capacity", "MW"), ("limit", "What limits it")), rows=rows)],
        charts=[Chart(key="capacity", title=f"New {p.kind} each busbar can take", x_label="Busbar", x=[r["name"] for r in rows], y_label="Capacity", y_unit="MW", traces=[Trace(key="capacity", label="Capacity", values=[r["capacity_mw"] for r in rows], style="bar")])],
        checks=checks.items, assumptions=["New plant runs at unity power factor", "One connection at a time", *(["Without a grid outside the model, the plant that runs changes its output in proportion to make room"] if alone else []), *op.notes], limitations=["Intact network only. N-1, fault level, stability and protection can lower these figures"],
        data={"capacity": {r["id"]: r["capacity_mw"] for r in rows}},
    )  # fmt: skip
