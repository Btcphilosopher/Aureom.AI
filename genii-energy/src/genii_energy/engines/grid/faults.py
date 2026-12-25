"""Short-circuit study to IEC 60909."""

from __future__ import annotations

import math
import warnings
from typing import Literal

import numpy as np

from genii_energy.engines.grid.network import build
from genii_energy.engines.grid.power_flow import OperatingInput, point_for
from genii_energy.fields import P
from genii_energy.model.components import Bus, Switch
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

with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    import pandapower.shortcircuit as sc


class FaultInput(OperatingInput):
    case: Literal["max", "min"] = P("max", "Case: highest or lowest fault current")
    faults: list[Literal["3ph", "2ph", "1ph"]] = P(["3ph", "2ph", "1ph"], "Fault types", min_length=1)
    bus: str | None = P(None, "Busbar (all when empty)")


@study("grid.short_circuit", "Short-circuit currents", agent="grid", input=FaultInput, needs_model=True,
       patterns=(r"short[- ]?circuit", r"fault (level|current|analysis|calculation|stud)", r"fault levels?"), examples=("Calculate the fault levels",))  # fmt: skip
def short_circuit(ctx: Context, p: FaultInput) -> StudyResult:
    """Initial symmetrical, peak and earth-fault currents at every busbar to IEC 60909, with synchronous machines and the current-limited contribution of inverters. Compared with switchgear ratings where the model has them."""
    system = ctx.model
    if p.bus:
        system.get(p.bus, Bus)
    op = point_for(ctx, p)
    # A machine that is off gives no fault current; the highest case has all of them running.
    if p.case == "max":
        for g in system.components.values():
            if g.kind == "generator" and g.active:
                op.p_mw[g.id] = max(op.p_mw.get(g.id, 0), g.p_min_mw, 0.01 * g.p_max_mw)  # type: ignore[union-attr]
    values: dict[str, dict[str, float]] = {}
    skipped: list[str] = []
    for fault in p.faults:
        grid = build(system, op, short_circuit=True)
        net = grid.net
        if net.ext_grid.empty and net.gen.empty:
            raise StudyError(
                "Nothing in the model supplies fault current: add an external grid or a synchronous machine"
            )
        if p.case == "min":
            net.line["endtemp_degree"] = 80.0
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            try:
                sc.calc_sc(net, case=p.case, fault=fault, ip=fault != "1ph", branch_results=False)
            except (NotImplementedError, ValueError, KeyError, UserWarning) as e:
                skipped.append(f"{fault}: {e}")
                continue
        for id_, i in grid.bus.items():
            r = net.res_bus_sc.loc[i]
            if np.isfinite(r.ikss_ka):
                v = values.setdefault(id_, {})
                v[f"ik_{fault}"] = float(r.ikss_ka)
                if "ip_ka" in r and np.isfinite(r.ip_ka):
                    v[f"ip_{fault}"] = float(r.ip_ka)
                if fault == "3ph":
                    v["sk_mva"] = math.sqrt(3) * system.get(id_, Bus).v_nom_kv * float(r.ikss_ka)
    if p.bus:
        values = {p.bus: values[p.bus]}
    checks = Checks()
    breakers: dict[str, float] = {}
    for sw in system.of(Switch):
        if sw.breaking_ka:
            breakers[sw.bus] = min(breakers.get(sw.bus, math.inf), sw.breaking_ka)
    rated = 0
    rows = []
    for b, v in values.items():
        bus = system.get(b, Bus)
        rating = min(x for x in (bus.fault_rating_ka or math.inf, breakers.get(b, math.inf)))
        worst = max((v.get(f"ik_{f}", 0.0) for f in p.faults), default=0.0)
        rows.append(
            {
                "id": b,
                "name": bus.name,
                "v_nom_kv": bus.v_nom_kv,
                **v,
                "rating_ka": rating if math.isfinite(rating) else None,
                "duty_percent": 100 * worst / rating if math.isfinite(rating) else None,
            }
        )
        if math.isfinite(rating):
            rated += 1
            checks.limit(
                f"duty.{b}",
                f"Fault current within the switchgear rating at {bus.name}",
                worst,
                rating,
                "kA",
                warn=0.9 * rating,
            )
    if not rated:
        checks.add(
            "duty",
            "Fault current within switchgear ratings",
            None,
            "No busbar in the model has a fault rating, so duty was not checked",
        )
    for s in skipped:
        checks.add("skipped", "All fault types calculated", False, s, bad="warning")
    if not values:
        return StudyResult(
            status="failed",
            engine=engine("pandapower", "IEC 60909", "pandapower"),
            summary="No fault current could be calculated. " + "; ".join(skipped),
        )
    first = p.faults[0]
    top = max(values, key=lambda b: values[b].get(f"ik_{first}", 0))
    low = min(values, key=lambda b: values[b].get("sk_mva", math.inf))
    order = sorted(values, key=lambda b: -values[b].get(f"ik_{first}", 0))
    label = {"3ph": "Three-phase", "2ph": "Phase to phase", "1ph": "Phase to earth"}
    kpis = [
        Kpi(
            key="ik_max_ka",
            label=f"Highest {label[first].lower()} current",
            value=values[top].get(f"ik_{first}"),
            unit="kA",
            note=system.get(top).name,
        )
    ]
    text = f"The highest {label[first].lower()} fault current is {fmt(values[top].get(f'ik_{first}'))} kA at {system.get(top).name}"
    if "sk_mva" in values[low]:
        kpis.append(
            Kpi(
                key="sk_min_mva",
                label="Lowest fault level",
                value=values[low]["sk_mva"],
                unit="MVA",
                note=system.get(low).name,
            )
        )
        text += f". The weakest busbar is {system.get(low).name} with {fmt(values[low]['sk_mva'])} MVA"
    columns = (
        [("name", "Busbar"), ("v_nom_kv", "Nominal", "kV")]
        + [(f"ik_{f}", f"{label[f]} Ik''", "kA") for f in p.faults]
        + [
            ("ip_3ph", "Peak ip", "kA"),
            ("sk_mva", "Fault level", "MVA"),
            ("rating_ka", "Rating", "kA"),
            ("duty_percent", "Duty", "%", 100),
        ]
    )
    return StudyResult(
        engine=engine("pandapower", f"IEC 60909, {p.case}imum short-circuit current", "pandapower"), summary=text + ".", kpis=kpis,
        tables=[Table(key="faults", title="Fault currents", columns=cols(*columns), rows=sorted(rows, key=lambda r: -(r.get(f"ik_{first}") or 0)))],
        charts=[Chart(key="faults", title="Initial short-circuit current", x_label="Busbar", x=[system.get(b).name for b in order], y_label="Current", y_unit="kA", traces=[Trace(key=f, label=label[f], values=[values[b].get(f"ik_{f}") for b in order], style="bar") for f in p.faults])],
        checks=checks.items,
        assumptions=["Inverters give 1.1 times their rated current", "Zero-sequence data comes from the model, or is estimated from the positive sequence where the model has none", "All synchronous machines run" if p.case == "max" else "Machines run as dispatched"],
        limitations=["Autotransformers are treated as star-star without a delta tertiary in earth faults, which understates earth-fault current", "Switchgear selection and protection settings need a detailed study by a qualified engineer"],
        data={"buses": values},
    )  # fmt: skip
