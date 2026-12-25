"""System frequency after a sudden loss: the swing equation with governors, batteries and load."""

from __future__ import annotations

from typing import Literal

import numpy as np

from genii_energy import catalogue as cat
from genii_energy.engines.grid.operating_point import operating_point
from genii_energy.fields import P, Q
from genii_energy.model.components import ExternalGrid, Generator, HvdcLink, SolarFarm, Storage, WindFarm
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

LFDD_HZ = 48.8
"""First stage of automatic demand disconnection in Great Britain."""


def simulate(
    *,
    demand_mw: float,
    loss_mw: float,
    energy_mws: float,
    governors: list[dict],
    fast: list[dict],
    load_damping: float = 0.01,
    f0: float = 50.0,
    seconds: float = 60.0,
    dt: float = 0.01,
) -> dict:
    """Integrate the frequency of one mass by the midpoint method.

    `governors`: droop units with p_mw, room_mw, size_mw, droop, delay_s (turbine). `fast`: units with full response at
    `full_hz` deviation after `delay_s`, starting outside a deadband. Demand falls by `load_damping` per hertz and share.
    Disconnection stages remove demand below 48.8 Hz.
    """
    n = int(seconds / dt) + 1
    t = np.linspace(0, seconds, n)
    f = np.empty(n)
    f[0] = f0
    gov = np.zeros((len(governors), 2))  # valve, turbine
    bat = np.zeros(len(fast))
    size = np.array([g["size_mw"] for g in governors])
    room = np.array([g["room_mw"] for g in governors])
    droop = np.array([g["droop"] for g in governors])
    t_g = np.array([g["delay_s"] for g in governors])
    b_room = np.array([b["room_mw"] for b in fast])
    b_full = np.array([b["full_hz"] for b in fast])
    b_time = np.array([b["delay_s"] for b in fast])
    band = np.array([b["deadband_hz"] for b in fast])
    trace_g, trace_b, shed_trace = np.zeros(n), np.zeros(n), np.zeros(n)
    shed = 0.0
    stages = [
        (48.8, 0.05),
        (48.75, 0.05),
        (48.7, 0.10),
        (48.6, 0.075),
        (48.5, 0.075),
        (48.4, 0.075),
        (48.2, 0.075),
        (48.0, 0.05),
        (47.8, 0.05),
    ]
    armed = [True] * len(stages)

    def slope(freq: float, g: np.ndarray, b: np.ndarray) -> tuple[float, np.ndarray, np.ndarray]:
        dev = f0 - freq
        want = (
            np.clip((np.sign(dev) * max(abs(dev) - 0.015, 0) / f0) / droop * size, -0.2 * size, room)
            if len(size)
            else np.zeros(0)
        )
        dg = np.stack([(want - g[:, 0]) / 0.2, (g[:, 0] - g[:, 1]) / t_g], axis=1) if len(size) else g
        goal = (
            np.clip(np.sign(dev) * np.maximum(np.abs(dev) - band, 0) / b_full, -1, 1) * b_room
            if len(b_room)
            else np.zeros(0)
        )
        db = (goal - b) / b_time if len(b_room) else b
        served = demand_mw * (1 - shed)
        unbalance = -loss_mw + g[:, 1].sum() + b.sum() + served * load_damping * dev * 2.5 + demand_mw * shed
        return unbalance * f0 / (2 * energy_mws), dg, db

    for i in range(1, n):
        k1, g1, b1 = slope(f[i - 1], gov, bat)
        k2, g2, b2 = slope(f[i - 1] + dt / 2 * k1, gov + dt / 2 * g1, bat + dt / 2 * b1)
        f[i] = f[i - 1] + dt * k2
        gov, bat = gov + dt * g2, bat + dt * b2
        for s, (level, part) in enumerate(stages):
            if armed[s] and f[i] < level:
                armed[s] = False
                shed += part
        trace_g[i], trace_b[i], shed_trace[i] = gov[:, 1].sum(), bat.sum(), shed * demand_mw
        if f[i] < 45 or f[i] > 55:
            f[i:] = f[i]
            break
    half = int(0.5 / dt)
    rocof = float(np.abs((f[half:] - f[:-half]) / 0.5).max())
    return {
        "t": t,
        "f": f,
        "governor": trace_g,
        "battery": trace_b,
        "shed": shed_trace,
        "rocof": rocof,
        "initial_rocof": loss_mw * f0 / (2 * energy_mws),
    }


class FrequencyInput(StudyInput):
    loss_mw: float | None = Q(
        None,
        "MW",
        "Power lost (the largest unit when empty)",
        gt=0,
        primary=True,
        hints=("loss", "lose", "trip", "outage"),
    )
    unit: str | None = P(None, "Generator, link or wind farm that trips")
    demand_mw: float = Q(1000.0, "MW", "Demand, without a model", gt=0, hints=("demand", "load"))
    inertia_gws: float | None = P(None, "Stored energy after the loss, GW s (from the model when empty)", gt=0)
    load_percent: float = Q(100.0, "%", "Demand, share of peak", gt=0, le=300, hints=("load", "demand"), primary=True)
    wind_percent: float = Q(60.0, "%", "Wind output, share of capacity", ge=0, le=100, hints=("wind",))
    solar_percent: float = Q(0.0, "%", "Solar output, share of capacity", ge=0, le=100, hints=("solar",))
    battery_mw: float | None = Q(
        None,
        "MW",
        "Battery power for frequency response (from the model when empty)",
        ge=0,
        hints=("battery", "storage", "response"),
    )
    grid_strength_gws: float = P(120.0, "Stored energy of the external grid when connected, GW s", ge=0, advanced=True)
    islanded: bool = P(False, "Without the external grid", hints=("islanded", "isolated"))
    scenario: Literal["loss", "surge"] = P("loss", "Event: loss of generation or surge of demand")


@study("balance.frequency_response", "Frequency response", agent="balance", input=FrequencyInput,
       patterns=(r"what( happens)? (if|when) .*(trips?|fails|is lost|disconnects)\b", r"(trips?|fails) (suddenly|unexpectedly)", r"\bfrequency\b(?!.*(battery|market))", r"(lose|losing|lost|trip\w*) (the |a )?(largest |biggest )?(unit|generator|infeed|\d+)", r"frequency (response|stability|nadir|after|drop)", r"(loss|trip) of (the |a )?(largest )?(generator|generation|unit|nuclear|interconnector|\d+ ?mw)", r"\brocof\b", r"\binertia\b", r"demand surge"),
       examples=("What happens to frequency if we lose 150 MW?", "Simulate frequency after losing the largest unit without the external grid"))  # fmt: skip
def frequency_response(ctx: Context, p: FrequencyInput) -> StudyResult:
    """Frequency over a minute after a sudden loss of generation or surge of demand, with inertia, governors, batteries, load damping and automatic demand disconnection."""
    f0 = ctx.system.frequency_hz if ctx.system else 50.0
    governors: list[dict] = []
    fast: list[dict] = []
    parts: list[dict] = []
    assumptions: list[str] = []
    energy, demand, loss, name = 0.0, p.demand_mw, p.loss_mw, "the loss"
    if ctx.system and ctx.system.components:
        system = ctx.system
        op = operating_point(system, load=p.load_percent / 100, wind=p.wind_percent / 100, solar=p.solar_percent / 100)
        demand = op.demand_mw
        candidates = {c.id: op.p_mw.get(c.id, 0.0) for c in system.of(Generator, HvdcLink, WindFarm, SolarFarm)}
        lost = p.unit
        if lost and lost not in candidates:
            raise StudyError(f"'{lost}' is not a generator, link, wind farm or solar farm of the model")
        if loss is None and p.scenario == "loss":
            if not candidates or max(candidates.values()) <= 0:
                raise StudyError("Nothing in the model generates at this operating point")
            lost = lost or max(candidates, key=lambda i: candidates[i])
            loss = candidates[lost]
            name = system.get(lost).name
        grid = [x for x in system.of(ExternalGrid)] if not p.islanded else []
        for g in system.of(Generator):
            on = g.condenser or op.p_mw.get(g.id, 0.0) > 0
            if not on or g.id == lost:
                continue
            e = g.inertia_h_s * g.sn_mva
            energy += e
            parts.append({"name": g.name, "energy_gws": e / 1000, "room_mw": 0.0})
            t = cat.GENERATION[g.technology]
            if not g.condenser and t.dispatchable and g.technology != "nuclear":
                room = max(g.p_max_mw - op.p_mw[g.id], 0)
                parts[-1]["room_mw"] = room
                governors.append(
                    {
                        "size_mw": g.p_max_mw,
                        "room_mw": room,
                        "droop": 0.04,
                        "delay_s": 0.5
                        if g.technology in ("diesel", "gas_engine", "hydro")
                        else 6.0
                        if g.technology in ("coal", "biomass")
                        else 2.5,
                    }
                )
        for s in system.of(Storage):
            room = s.p_discharge_mw - op.p_mw.get(s.id, 0.0)
            if s.technology == "pumped_hydro":
                governors.append({"size_mw": s.p_discharge_mw, "room_mw": 0.5 * room, "droop": 0.04, "delay_s": 6.0})
            elif p.battery_mw is None:
                fast.append({"room_mw": room, "full_hz": 0.5, "delay_s": 0.25, "deadband_hz": 0.015})
            parts.append({"name": s.name, "energy_gws": 0.0, "room_mw": room})
        for x in grid:
            energy += p.grid_strength_gws * 1000
            parts.append({"name": x.name, "energy_gws": p.grid_strength_gws, "room_mw": max(0.05 * x.import_max_mw, 0)})
            # The rest of the interconnected system answers with its own governors.
            governors.append(
                {
                    "size_mw": p.grid_strength_gws * 1000 / 5,
                    "room_mw": p.grid_strength_gws * 1000 / 5 * 0.06,
                    "droop": 0.05,
                    "delay_s": 4.0,
                }
            )
            demand += p.grid_strength_gws * 1000 / 5
        if grid:
            assumptions.append(
                f"The external grid adds {p.grid_strength_gws:g} GW s of stored energy and its own response"
            )
    else:
        loss = loss or 0.1 * demand
        energy = 1000 * (p.inertia_gws or 4.0 * demand / 1000)
        governors.append({"size_mw": 0.4 * demand, "room_mw": 0.1 * demand, "droop": 0.04, "delay_s": 2.5})
        assumptions.append("Without a model: conventional units of 40 % of demand carry 10 % of demand as headroom")
    if p.inertia_gws:
        energy = p.inertia_gws * 1000
    if loss is None:
        loss = 0.1 * demand
        assumptions.append("The size of the surge was not given: 10 % of demand")
    if p.battery_mw is not None:
        fast.append({"room_mw": p.battery_mw, "full_hz": 0.5, "delay_s": 0.25, "deadband_hz": 0.015})
    if energy <= 0:
        raise StudyError(
            "Nothing with inertia is running. Add synchronous plant, a condenser or a grid connection, or give the stored energy"
        )
    if p.scenario == "surge":
        name = "a surge of demand"
    r = simulate(demand_mw=demand, loss_mw=loss, energy_mws=energy, governors=governors, fast=fast, f0=f0)
    without = (
        simulate(demand_mw=demand, loss_mw=loss, energy_mws=energy, governors=governors, fast=[], f0=f0)
        if fast
        else None
    )
    f = r["f"]
    nadir, when = float(f.min()), float(r["t"][int(f.argmin())])
    settled = float(f[-200:].mean())
    shed = float(r["shed"][-1])
    checks = Checks()
    checks.limit("rocof", "Rate of change of frequency", r["rocof"], 1.0, "Hz/s", warn=0.5)
    checks.add(
        "nadir",
        "Frequency stays above 49.2 Hz",
        nadir >= f0 - 0.8,
        f"Lowest {nadir:.2f} Hz after {when:.1f} s",
        value=nadir,
    )
    checks.add(
        "lfdd",
        "No automatic disconnection of demand",
        shed == 0,
        f"{fmt(shed)} MW disconnected below {LFDD_HZ} Hz" if shed else f"Above {LFDD_HZ} Hz",
    )
    checks.add(
        "settled",
        "Frequency settles above 49.5 Hz",
        settled >= f0 - 0.5,
        f"{settled:.2f} Hz after a minute",
        bad="warning",
    )
    expected = loss * f0 / (2 * energy)
    early = abs((f[10] - f[0]) / (r["t"][10])) if len(f) > 10 else expected
    checks.add(
        "swing",
        "First slope follows the swing equation",
        abs(early / expected - 1) < 0.1,
        f"{early:.3f} against {expected:.3f} Hz/s",
    )
    step = slice(None, None, 20)
    traces = [Trace(key="f", label="With batteries" if fast else "Frequency", values=f[step])]
    if without:
        traces.append(Trace(key="without", label="Without batteries", values=without["f"][step]))
    text = (
        f"Losing {fmt(loss)} MW ({name}) drops the frequency to {nadir:.2f} Hz after {when:.1f} s, falling at up to {r['rocof']:.2f} Hz/s. "
        if p.scenario == "loss"
        else f"A surge of {fmt(loss)} MW drops the frequency to {nadir:.2f} Hz after {when:.1f} s. "
    )
    if shed:
        text += f"{fmt(shed)} MW of demand is disconnected automatically. "
    if without:
        bare = float(without["f"].min())
        text += f"Without the batteries it would fall to {bare:.2f} Hz." if nadir - bare >= 0.01 else "The batteries hardly change that: so small a deviation calls on little of their power."
    return StudyResult(
        engine=engine("genii-energy", "Swing equation of one equivalent mass, midpoint method at 10 ms"), summary=text,
        kpis=[Kpi(key="nadir_hz", label="Lowest frequency", value=nadir, unit="Hz", tone="critical" if nadir < f0 - 0.8 else "neutral"), Kpi(key="nadir_s", label="Time of the lowest point", value=when, unit="s"), Kpi(key="rocof", label="Rate of change over half a second", value=r["rocof"], unit="Hz/s"), Kpi(key="settled_hz", label="Frequency after a minute", value=settled, unit="Hz"), Kpi(key="inertia_gws", label="Stored energy after the loss", value=energy / 1000, unit="GW s"), Kpi(key="shed_mw", label="Demand disconnected", value=shed, unit="MW")],
        tables=[Table(key="sources", title="Inertia and headroom", columns=cols(("name", "Source"), ("energy_gws", "Stored energy", "GW s"), ("room_mw", "Headroom", "MW")), rows=parts)] if parts else [],
        charts=[Chart(key="frequency", title="Frequency", x_label="Time", x_unit="s", x=r["t"][step], y_label="Frequency", y_unit="Hz", traces=traces, limits=[{"value": f0 - 0.8, "label": "Statutory containment"}, {"value": LFDD_HZ, "label": "Demand disconnection"}]),
                Chart(key="response", title="Response", x_label="Time", x_unit="s", x=r["t"][step], y_label="Power", y_unit="MW", traces=[Trace(key="governor", label="Governors", values=r["governor"][step]), Trace(key="battery", label="Batteries", values=r["battery"][step])])],
        checks=checks.items, assumptions=[*assumptions, "Governor droop 4 %, dead band 15 mHz; batteries give full power at a deviation of 0.5 Hz within a quarter of a second", "Demand falls by 2.5 % for each hertz"], limitations=["One frequency for the whole system", "Secondary response and dispatch by the operator are left out"],
    )  # fmt: skip
