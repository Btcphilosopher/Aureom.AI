"""Power-flow study."""

from __future__ import annotations

from typing import Literal

from genii_energy.engines.grid.network import Flow, Grid, build, cross_check, solve
from genii_energy.engines.grid.operating_point import operating_point
from genii_energy.fields import P, Q
from genii_energy.model.components import Bus, DistributionNetwork, Electrolyser, ExternalGrid, Line, Load
from genii_energy.studies.core import (
    Chart,
    Checks,
    Context,
    Kpi,
    StudyInput,
    StudyResult,
    Table,
    Trace,
    cols,
    engine,
    fmt,
    study,
)


class OperatingInput(StudyInput):
    load_percent: float = Q(100.0, "%", "Demand, share of peak", ge=0, le=300, hints=("load", "demand"), primary=True)
    wind_percent: float = Q(60.0, "%", "Wind output, share of capacity", ge=0, le=100, hints=("wind",))
    solar_percent: float = Q(0.0, "%", "Solar output, share of capacity", ge=0, le=100, hints=("solar", "sun"))
    storage_percent: float = Q(
        0.0,
        "%",
        "Storage discharge, share of rated power (negative charges)",
        ge=-100,
        le=100,
        hints=("battery", "storage", "discharge"),
    )


class PowerFlowInput(OperatingInput):
    method: Literal["newton", "fast_decoupled", "dc"] = P("newton", "Method")
    q_limits: bool = P(True, "Keep generators within their reactive limits", advanced=True)
    tap_control: bool = P(True, "Let transformer taps regulate voltage", advanced=True)


LIMITATIONS = [
    "Balanced three-phase steady state. Transformer vector-group angle shifts are left out of the angles.",
    "Loads take constant power at every voltage.",
]


def point_for(ctx: Context, p: OperatingInput, **kw):
    return operating_point(
        ctx.model,
        load=p.load_percent / 100,
        wind=p.wind_percent / 100,
        solar=p.solar_percent / 100,
        storage=p.storage_percent / 100,
        **kw,
    )


def network_checks(system, flow: Flow, checks: Checks, *, prefix: str = "") -> tuple[list[str], list[str]]:
    """Voltage and loading against the limits in the model. Returns the components outside them."""
    low_high = [
        b
        for b, r in flow.buses.items()
        if not system.get(b, Bus).v_min_pu - 1e-9 <= r["vm_pu"] <= system.get(b, Bus).v_max_pu + 1e-9
    ]
    over = [i for i, r in flow.branches.items() if r["loading_percent"] > 100]
    near = [i for i, r in flow.branches.items() if 90 < r["loading_percent"] <= 100]
    name = lambda i: system.get(i).name  # noqa: E731
    checks.add(
        prefix + "voltage",
        "Voltages within limits",
        not low_high,
        ", ".join(f"{name(b)} {flow.buses[b]['vm_pu']:.3f} pu" for b in low_high)
        or f"Busbars checked: {len(flow.buses)}",
    )
    if over:
        checks.add(
            prefix + "loading",
            "Thermal loading within ratings",
            False,
            ", ".join(f"{name(i)} {flow.branches[i]['loading_percent']:.0f} %" for i in over),
        )
    else:
        checks.add(
            prefix + "loading",
            "Thermal loading within ratings",
            not near,
            ", ".join(f"{name(i)} {flow.branches[i]['loading_percent']:.0f} %" for i in near)
            or f"Branches checked: {len(flow.branches)}",
            bad="warning",
        )
    return low_high, over


def flow_tables(system, flow: Flow, taps: bool = True) -> list[Table]:
    dc = flow.method == "dc"
    buses = Table(
        key="buses", title="Busbars", columns=cols(("name", "Busbar"), ("v_nom_kv", "Nominal", "kV"), ("vm_pu", "Voltage", "pu"), ("v_kv", "Voltage", "kV"), ("va_deg", "Angle", "deg"), ("p_mw", "Net injection", "MW"), ("q_mvar", "Net injection", "Mvar")),
        rows=[{"id": b, "name": system.get(b).name, "v_nom_kv": system.get(b, Bus).v_nom_kv, "v_kv": r["vm_pu"] * system.get(b, Bus).v_nom_kv, **r} for b, r in flow.buses.items()],
    )  # fmt: skip
    rows = []
    for i, r in flow.branches.items():
        c = system.get(i)
        a, b = (c.bus_from, c.bus_to) if isinstance(c, Line) else (c.bus_hv, c.bus_lv)
        rows.append(
            {
                "id": i,
                "name": c.name,
                "type": "Line" if isinstance(c, Line) else "Transformer",
                "from": system.get(a).name,
                "to": system.get(b).name,
                "tap": flow.taps.get(i),
                **r,
            }
        )
    columns = [
        ("name", "Branch"),
        ("from", "From"),
        ("to", "To"),
        ("p_from_mw", "Active power", "MW"),
        ("q_from_mvar", "Reactive power", "Mvar"),
        ("i_ka", "Current", "kA"),
        ("loading_percent", "Loading", "%", 100),
        ("loss_mw", "Loss", "MW"),
    ]
    if taps and flow.taps and not dc:
        columns.append(("tap", "Tap"))
    return [
        buses,
        Table(
            key="branches",
            title="Lines and transformers",
            columns=cols(*columns),
            rows=sorted(rows, key=lambda x: -x["loading_percent"]),
        ),
    ]


def flow_charts(system, flow: Flow) -> list[Chart]:
    order = sorted(flow.buses, key=lambda b: (-system.get(b, Bus).v_nom_kv, system.get(b).name))
    out = []
    if flow.method != "dc":
        out.append(Chart(
            key="voltage_profile", title="Voltage profile", x_label="Busbar", x=[system.get(b).name for b in order], y_label="Voltage", y_unit="pu",
            traces=[Trace(key="vm", label="Voltage", values=[flow.buses[b]["vm_pu"] for b in order], style="points"),
                    Trace(key="low", label="Lowest permitted", values=[system.get(b, Bus).v_min_pu for b in order], style="limit"),
                    Trace(key="high", label="Highest permitted", values=[system.get(b, Bus).v_max_pu for b in order], style="limit")],
        ))  # fmt: skip
    rank = sorted(flow.branches, key=lambda i: -flow.branches[i]["loading_percent"])[:30]
    out.append(
        Chart(
            key="loading",
            title="Loading of lines and transformers",
            x_label="Branch",
            x=[system.get(i).name for i in rank],
            y_label="Loading",
            y_unit="%",
            traces=[
                Trace(
                    key="loading",
                    label="Loading",
                    values=[flow.branches[i]["loading_percent"] for i in rank],
                    style="bar",
                )
            ],
            limits=[{"value": 100, "label": "Rating"}],
        )
    )
    return out


def losses_by_voltage(system, flow: Flow) -> Table:
    groups: dict[str, list[float]] = {}
    for i, r in flow.branches.items():
        c = system.get(i)
        key = (
            f"{system.get(c.bus_from, Bus).v_nom_kv:g} kV lines"
            if isinstance(c, Line)
            else f"{system.get(c.bus_hv, Bus).v_nom_kv:g}/{system.get(c.bus_lv, Bus).v_nom_kv:g} kV transformers"
        )
        groups.setdefault(key, []).append(r["loss_mw"])
    return Table(
        key="losses",
        title="Losses by equipment",
        columns=cols(("group", "Equipment"), ("count", "Number"), ("loss_mw", "Loss", "MW")),
        rows=[
            {"group": k, "count": len(v), "loss_mw": sum(v)}
            for k, v in sorted(groups.items(), key=lambda x: -sum(x[1]))
        ],
    )


@study("grid.power_flow", "Power flow", agent="grid", input=PowerFlowInput, needs_model=True,
       patterns=(r"power[- ]?flow", r"load[- ]?flow", r"voltage profile", r"(simulate|analyse|run|solve)\b.*\b(network|grid)\b", r"line loadings?", r"loss(es)? (in|across|on) (the|this|our) (network|grid|system)", r"voltages? (across|in|on|of)", r"(line|circuit|branch|transformer)e?s? .*(overloaded|most loaded|heavily loaded|highest load\w*)", r"overload(s|ed|ing)?"),
       examples=("Show the voltage profile across this electricity network", "Run a DC power flow at 80% demand"))  # fmt: skip
def power_flow(ctx: Context, p: PowerFlowInput) -> StudyResult:
    """Steady-state voltages, flows, loading and losses at one operating point, by Newton-Raphson, fast decoupled or DC power flow. AC results are solved again by an independent solver."""
    system = ctx.model
    op = point_for(ctx, p)
    grid: Grid = build(system, op, tap_control=p.tap_control and p.method != "dc")
    flow = solve(grid, p.method, q_limits=p.q_limits, tap_control=p.tap_control and p.method != "dc")
    name = {"newton": "AC Newton-Raphson", "fast_decoupled": "AC fast decoupled (BX)", "dc": "DC approximation"}[
        p.method
    ]
    eng = engine("pandapower", name, "pandapower")
    if not flow.converged:
        return StudyResult(status="not_converged", engine=eng, summary=flow.message, limitations=LIMITATIONS)
    checks = Checks()
    network_checks(system, flow, checks)
    if flow.unsupplied:
        checks.add(
            "supplied",
            "Every busbar has a supply",
            False,
            "Without a voltage source: " + ", ".join(system.get(b).name for b in flow.unsupplied),
        )
    if p.method != "dc":
        balance = flow.generation_mw + flow.external_mw - flow.load_mw - flow.losses_mw
        checks.add(
            "balance",
            "Generation equals demand and losses",
            abs(balance) < 1e-3 * max(1, flow.load_mw),
            f"Difference {balance:.2e} MW",
            value=abs(balance),
        )
        a = cross_check(grid, flow)
        ok = a.solved and a.mismatch_mva < 1e-3 and a.voltage_difference_pu < 1e-6
        checks.add(
            "independent",
            "An independent solver finds the same voltages",
            ok,
            f"Largest nodal mismatch {a.mismatch_mva:.1e} MVA, voltage difference {a.voltage_difference_pu:.1e} pu, angle {a.angle_difference_deg:.1e} deg",
            value=a.mismatch_mva,
        )
        if flow.q_limited:
            checks.add(
                "q_limits",
                "Generators hold their voltage",
                False,
                "At a reactive limit: " + ", ".join(system.get(i).name for i in flow.q_limited),
                bad="warning",
            )
    for x in system.of(ExternalGrid):
        mw = flow.units.get(x.id, {}).get("p_mw", 0.0)
        checks.limit(
            f"import.{x.id}",
            f"{x.name} within its transfer limit",
            abs(mw),
            x.import_max_mw if mw >= 0 else x.export_max_mw,
            "MW",
        )
    dc = p.method == "dc"
    lowest = min(flow.buses, key=lambda b: flow.buses[b]["vm_pu"])
    highest = max(flow.buses, key=lambda b: flow.buses[b]["vm_pu"])
    busiest = max(flow.branches, key=lambda i: flow.branches[i]["loading_percent"], default=None)
    load = flow.load_mw
    kpis = [
        Kpi(key="demand_mw", label="Demand", value=load, unit="MW"),
        Kpi(key="generation_mw", label="Local generation", value=flow.generation_mw, unit="MW"),
        Kpi(
            key="external_mw",
            label="Import from the external grid" if flow.external_mw >= 0 else "Export to the external grid",
            value=abs(flow.external_mw),
            unit="MW",
        ),
    ]
    if load == 0:
        text = f"The plant generates {fmt(flow.generation_mw)} MW, of which {fmt(abs(flow.external_mw))} MW reaches the grid. " if flow.external_mw < 0 else f"The network carries no demand and takes {fmt(flow.external_mw)} MW from the grid. "
    elif flow.external_mw >= 0:
        text = f"{fmt(load)} MW of demand is supplied by {fmt(flow.generation_mw)} MW of local generation and {fmt(flow.external_mw)} MW of import. "
    else:
        text = f"Local generation of {fmt(flow.generation_mw)} MW supplies {fmt(load)} MW of demand and exports {fmt(-flow.external_mw)} MW. "
    if flow.unsupplied:
        dark = set(flow.unsupplied)
        lost = sum(op.p_mw.get(c.id, 0.0) for c in system.of(Load, DistributionNetwork, Electrolyser) if c.bus in dark)
        kpis.insert(1, Kpi(key="lost_mw", label="Demand without supply", value=abs(lost), unit="MW", tone="critical" if lost else "warning"))
        text += f"{', '.join(system.get(b).name for b in flow.unsupplied)} {'has' if len(dark) == 1 else 'have'} no supply, so {fmt(abs(lost))} MW of demand there is not served. "
    if not dc:
        kpis += [
            Kpi(
                key="losses_mw",
                label="Losses",
                value=flow.losses_mw,
                unit="MW",
                note=f"{100 * flow.losses_mw / load:.2f} % of demand" if load else "",
            ),
            Kpi(
                key="v_min_pu",
                label="Lowest voltage",
                value=flow.buses[lowest]["vm_pu"],
                unit="pu",
                note=system.get(lowest).name,
            ),
            Kpi(
                key="v_max_pu",
                label="Highest voltage",
                value=flow.buses[highest]["vm_pu"],
                unit="pu",
                note=system.get(highest).name,
            ),
        ]
        text += f"Losses are {fmt(flow.losses_mw)} MW. Voltages lie between {flow.buses[lowest]['vm_pu']:.3f} pu ({system.get(lowest).name}) and {flow.buses[highest]['vm_pu']:.3f} pu ({system.get(highest).name}). "
    if busiest:
        top = flow.branches[busiest]["loading_percent"]
        kpis.append(
            Kpi(
                key="max_loading_percent",
                label="Highest loading",
                value=top,
                unit="%",
                note=system.get(busiest).name,
                tone="critical" if top > 100 else "warning" if top > 90 else "neutral",
            )
        )
        text += f"The most loaded branch is {system.get(busiest).name} at {top:.0f} %."
    tables = flow_tables(system, flow) + ([] if dc else [losses_by_voltage(system, flow)])
    return StudyResult(
        engine=eng, summary=text, kpis=kpis, tables=tables, charts=flow_charts(system, flow), checks=checks.items, assumptions=op.notes, limitations=LIMITATIONS + (["The DC approximation ignores losses, reactive power and voltage."] if dc else []),
        data={"buses": flow.buses, "branches": flow.branches, "units": flow.units, "taps": flow.taps, "iterations": flow.iterations, "wind_share": p.wind_percent / 100},
    )  # fmt: skip
