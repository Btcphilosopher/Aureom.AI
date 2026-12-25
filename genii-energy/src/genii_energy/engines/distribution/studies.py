"""Distribution studies."""

from __future__ import annotations

import math
from dataclasses import replace
from typing import Any, Literal

import numpy as np

from genii_energy import catalogue as cat
from genii_energy.engines.distribution.feeder import (
    PHASES,
    FeederFlow,
    FeederSpec,
    Limits,
    from_component,
    judge,
    lv_feeders_per_section,
    problems,
    solve,
    transformers_per_section,
)
from genii_energy.fields import P, Q
from genii_energy.model.components import DistributionNetwork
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
    gbp,
    study,
)

LIMITATIONS = [
    "One feeder is modelled in full and stands for all of them; the others load the primary transformer",
    "Low-voltage networks of a secondary substation are one equivalent feeder with demand at the middle and the end",
]
ASSUMPTIONS = [
    "Secondary transformers give 433 V with no load",
    "Voltage limits: ±6 % at the feeder, +10/−6 % of 230 V at the customer",
    "Four-wire low-voltage cable with a full-size neutral",
]
WORDS = {
    "feeder": "feeder cable above its rating", "transformer": "secondary transformers above their rating", "lv": "low-voltage cable above its rating", "primary": "primary transformers above their rating",
    "low_voltage": "voltage too low", "high_voltage": "voltage too high", "unbalance": "voltage unbalance above 2 %",
}  # fmt: skip

KEPT = {
    "feeder": "Feeder cable within its rating", "transformer": "Secondary transformers within their rating", "lv": "Low-voltage cable within its rating", "primary": "Primary transformers within their rating",
    "low_voltage": "Voltage above the lowest limit", "high_voltage": "Voltage below the highest limit", "unbalance": "Voltage unbalance below 2 %",
}  # fmt: skip


class DistributionInput(StudyInput):
    network: str | None = P(None, "Distribution network in the model (the first one when empty)")
    peak_mw: float = Q(
        30.0, "MW", "Peak demand of one primary substation, when the model has no network", gt=0, le=200, primary=True
    )
    feeders: int = P(6, "Feeders", ge=1, le=60, hints=("feeders", "feeder"))
    feeder_length_km: float = Q(4.0, "km", "Feeder length", gt=0, le=80, primary=True)
    phase_a_percent: float = Q(36.0, "%", "Demand on phase A", ge=20, le=60, hints=("phase", "imbalance"))
    phase_b_percent: float = Q(33.0, "%", "Demand on phase B", ge=20, le=60, hints=("phase",))
    load_percent: float = Q(100.0, "%", "Demand, share of peak", ge=1, le=300, hints=("load", "demand"), primary=True)
    pv_mw: float = Q(0.0, "MW", "Embedded solar output", ge=0, hints=("solar", "pv"))
    ev_chargers: int = P(0, "Electric vehicle chargers", ge=0, le=500000, hints=("chargers", "vehicles", "evs"))
    ev_kw: float = Q(7.4, "kW", "Power of a charger", gt=0, le=350, hints=("charger", "charging"), advanced=True)
    ev_coincidence_percent: float = Q(
        30.0, "%", "Chargers in use at the same time", gt=0, le=100, hints=("coincidence", "same time"), advanced=True
    )
    battery_mw: float = Q(0.0, "MW", "Local battery discharge (negative charges)", hints=("battery",))


def spec_for(ctx: Context, p: DistributionInput) -> tuple[FeederSpec, DistributionNetwork | None, int]:
    """Network data from the model when it has one, with what the inputs name explicitly on top."""
    given = p.model_fields_set
    d = None
    if (s := ctx.open_model) is not None:
        found = [s.get(p.network, DistributionNetwork)] if p.network else list(s.of(DistributionNetwork))
        d = found[0] if found and "peak_mw" not in given else None
    if d:
        ctx.uses(ctx.open_model)
        spec, n = from_component(d), d.primary_substations
        if "feeders" in given:
            spec = replace(spec, feeders=p.feeders)
        if "feeder_length_km" in given:
            spec = replace(spec, feeder_km=p.feeder_length_km)
    else:
        spec, n = FeederSpec(peak_kw=1000 * p.peak_mw, feeders=p.feeders, feeder_km=p.feeder_length_km), 1
    if {"phase_a_percent", "phase_b_percent"} & given or not d:
        a, b = p.phase_a_percent / 100, p.phase_b_percent / 100
        if a + b >= 0.95:
            raise StudyError("Phases A and B leave less than 5 % for phase C")
        spec = replace(spec, phase_split=(a, b, 1 - a - b))
    chargers = p.ev_chargers if "ev_chargers" in given or not d else d.ev_chargers
    pv = p.pv_mw if "pv_mw" in given or not d else 0.0
    return (
        replace(
            spec,
            ev_kw=chargers * p.ev_kw * p.ev_coincidence_percent / 100 / n,
            pv_kw=1000 * pv / n,
            battery_kw=1000 * p.battery_mw / n,
        ),
        d,
        n,
    )


def limit_checks(j: dict[str, float], checks: Checks) -> None:
    lim = Limits()
    checks.add(
        "hv_voltage",
        "Feeder voltage within ±6 %",
        lim.hv_low <= j["hv_min"] and j["hv_max"] <= lim.hv_high,
        f"{j['hv_min']:.3f} to {j['hv_max']:.3f} pu",
    )
    checks.add(
        "lv_voltage",
        "Customer voltage within +10/−6 % of 230 V",
        lim.lv_low <= j["lv_min"] and j["lv_max"] <= lim.lv_high,
        f"{j['lv_min'] * 230.94:.0f} to {j['lv_max'] * 230.94:.0f} V",
    )
    checks.limit("feeder", "Feeder cable", j["feeder_loading"], 100, "%", warn=85)
    checks.limit("transformers", "Secondary transformers", j["transformer_loading"], 100, "%", warn=90)
    checks.limit("lv", "Low-voltage cable", j["lv_loading"], 100, "%", warn=90)
    checks.limit("primary", "Primary transformers", j["primary_loading"], 100, "%", warn=90)
    checks.limit("unbalance", "Voltage unbalance", j["unbalance"], lim.unbalance, "%", warn=1.3)


def dss_engine(method: str = "Three-phase unbalanced, fixed-point iteration"):
    return engine("OpenDSS", method, "OpenDSSDirect.py")


def voltage_chart(flow: FeederFlow) -> list[Chart]:
    hv = sorted((n for n in flow.nodes if n["level"] in ("primary", "feeder")), key=lambda n: n["km"])
    ends = sorted((n for n in flow.nodes if n["level"] == "lv_end"), key=lambda n: n["km"])
    return [
        Chart(key="feeder_voltage", title="Voltage along the feeder", x_label="Distance", x_unit="km", x=[n["km"] for n in hv], y_label="Voltage", y_unit="pu", traces=[Trace(key=ph, label=f"Phase {ph}", values=[n[ph.lower()] for n in hv]) for ph in PHASES], limits=[{"value": 0.94, "label": "Lowest permitted"}, {"value": 1.06, "label": "Highest permitted"}]),
        Chart(key="customer_voltage", title="Voltage at the last customer of each substation", x_label="Secondary substation", x=[n["section"] for n in ends], y_label="Voltage", y_unit="V", traces=[Trace(key=ph, label=f"Phase {ph}", values=[n[ph.lower()] * 400 / math.sqrt(3) for n in ends]) for ph in PHASES], limits=[{"value": 216.2, "label": "Lowest permitted"}, {"value": 253, "label": "Highest permitted"}]),
    ]  # fmt: skip


@study("distribution.three_phase_flow", "Three-phase distribution power flow", agent="distribution", input=DistributionInput,
       patterns=(r"distribution (network|feeder|power|load)", r"three[- ]phase", r"phase (im|un)balance", r"\blv network", r"\b(11|33|6\.6) ?kv (feeder|network)", r"local (electricity )?network"), examples=("Run a three-phase load flow on the distribution network", "Model a distribution feeder with 25 MW peak and 2000 EV chargers"))  # fmt: skip
def three_phase_flow(ctx: Context, p: DistributionInput) -> StudyResult:
    """Unbalanced power flow from the 33 kV supply to the last customer: phase voltages, unbalance, loading and losses."""
    spec, d, n = spec_for(ctx, p)
    flow = solve(spec, p.load_percent / 100)
    if not flow.converged:
        return StudyResult(
            status="not_converged",
            engine=dss_engine(),
            summary="The distribution power flow did not converge: the demand is beyond what the network can carry",
            assumptions=ASSUMPTIONS,
        )
    j = judge(flow)
    checks = Checks()
    limit_checks(j, checks)
    checks.add(
        "balance",
        "Power entering equals demand and losses",
        abs(flow.imbalance_kw) < 1e-3 * abs(flow.source_kw) + 0.5,
        f"Difference {flow.imbalance_kw:.2f} kW",
        value=abs(flow.imbalance_kw),
    )
    found = problems(j)
    share = 100 * flow.losses_kw / max(flow.load_kw, 1e-6)
    v_drop = 100 * (j["hv_max"] - j["hv_min"])
    subject = f"{d.name}, each of {n} primary substations" if d and n > 1 else d.name if d else "The network"
    rows = [{**x, "name": x["node"]} for x in sorted(flow.nodes, key=lambda x: (x["section"], x["km"]))]
    return StudyResult(
        engine=dss_engine(),
        summary=f"{subject} supplies {fmt(flow.load_kw / 1000)} MW with {fmt(flow.losses_kw)} kW of losses ({share:.1f} %). Customer voltage lies between {j['lv_min'] * 230.94:.0f} and {j['lv_max'] * 230.94:.0f} V and unbalance reaches {j['unbalance']:.2f} %. " + ("All limits are kept." if not found else "Outside limits: " + ", ".join(WORDS[f] for f in found) + "."),
        kpis=[Kpi(key="load_mw", label="Net demand", value=flow.load_kw / 1000, unit="MW"), Kpi(key="losses_mw", label="Losses", value=flow.losses_kw / 1000, unit="MW", note=f"{share:.1f} % of demand"), Kpi(key="v_drop_percent", label="Voltage drop along the feeder", value=v_drop, unit="%"), Kpi(key="lv_min_v", label="Lowest customer voltage", value=j["lv_min"] * 230.94, unit="V", tone="critical" if j["low_voltage"] else "neutral"), Kpi(key="unbalance_percent", label="Highest voltage unbalance", value=j["unbalance"], unit="%"), Kpi(key="feeder_loading_percent", label="Feeder loading", value=j["feeder_loading"], unit="%", tone="critical" if j["feeder_loading"] > 100 else "neutral")],
        tables=[
            Table(key="nodes", title="Busbars", columns=cols(("name", "Busbar"), ("level", "Level"), ("km", "Distance", "km"), ("a", "Phase A", "pu"), ("b", "Phase B", "pu"), ("c", "Phase C", "pu"), ("unbalance_percent", "Unbalance", "%")), rows=rows),
            Table(key="lines", title="Cables", columns=cols(("line", "Section"), ("ia", "Phase A", "A"), ("ib", "Phase B", "A"), ("ic", "Phase C", "A"), ("loading_percent", "Loading", "%", 100), ("loss_kw", "Loss", "kW")), rows=flow.lines),
            Table(key="transformers", title="Transformers", columns=cols(("transformer", "Transformer"), ("kva", "Power", "kVA"), ("rating_kva", "Rating", "kVA"), ("loading_percent", "Loading", "%", 100), ("loss_kw", "Loss", "kW")), rows=flow.transformers),
        ],
        charts=voltage_chart(flow), checks=checks.items,
        assumptions=[*ASSUMPTIONS, f"{transformers_per_section(spec)} x {spec.transformer_kva:g} kVA at each secondary substation, {lv_feeders_per_section(spec)} low-voltage feeders each"], limitations=LIMITATIONS, data={"extremes": j, "network": d.id if d else None},
    )  # fmt: skip


# Shares of peak by hour: residential-heavy winter day, uncontrolled evening charging, overnight charging, winter and summer sun.
DAY = np.array(
    [
        0.50,
        0.46,
        0.44,
        0.43,
        0.44,
        0.48,
        0.58,
        0.72,
        0.76,
        0.74,
        0.72,
        0.72,
        0.73,
        0.71,
        0.70,
        0.74,
        0.86,
        0.98,
        1.00,
        0.97,
        0.90,
        0.80,
        0.68,
        0.57,
    ]
)
EV_EVENING = np.array(
    [
        0.30,
        0.16,
        0.08,
        0.04,
        0.03,
        0.03,
        0.04,
        0.06,
        0.08,
        0.10,
        0.12,
        0.13,
        0.14,
        0.15,
        0.20,
        0.32,
        0.55,
        0.80,
        0.97,
        1.00,
        0.92,
        0.78,
        0.60,
        0.44,
    ]
)
SUN = np.array(
    [
        0,
        0,
        0,
        0,
        0.02,
        0.08,
        0.18,
        0.32,
        0.48,
        0.63,
        0.75,
        0.83,
        0.86,
        0.83,
        0.75,
        0.63,
        0.48,
        0.32,
        0.18,
        0.08,
        0.02,
        0,
        0,
        0,
    ]
)


class DailyInput(DistributionInput):
    ev_chargers: int = P(4000, "Electric vehicle chargers", ge=0, le=500000, hints=("chargers", "vehicles", "evs"))
    pv_mw: float = Q(5.0, "MW", "Installed embedded solar", ge=0, hints=("solar", "pv"))
    charging: Literal["evening", "managed"] = P(
        "evening", "Charging: as people arrive, or managed", hints=("managed", "smart")
    )
    battery_mw: float = Q(0.0, "MW", "Local battery power", ge=0, hints=("battery",))
    battery_mwh: float = Q(0.0, "MWh", "Local battery energy", ge=0, primary=True)
    flexible_percent: float = Q(
        0.0, "%", "Demand that can move out of the peak", ge=0, le=40, hints=("flexible", "flexibility", "response")
    )


def managed_profile(base: np.ndarray, energy: float, cap: float) -> np.ndarray:
    """Fill the valley of `base` with `energy`, at most `cap` in each hour."""
    lo, hi = float(base.min()), float(base.max() + cap)
    for _ in range(60):
        level = (lo + hi) / 2
        if np.clip(level - base, 0, cap).sum() < energy:
            lo = level
        else:
            hi = level
    return np.clip(hi - base, 0, cap)


def peak_shave(net: np.ndarray, power: float, energy: float, efficiency: float = 0.88) -> np.ndarray:
    """Battery schedule (discharge positive) with the lowest peak, by linear programme."""
    from scipy.optimize import linprog

    n = len(net)
    if power <= 0 or energy <= 0:
        return np.zeros(n)
    # Variables: charge, discharge, state of charge, peak.
    c = np.concatenate([np.full(n, 1e-4), np.full(n, 1e-4), np.zeros(n), [1.0]])
    a_eq, b_eq = np.zeros((n, 3 * n + 1)), np.zeros(n)
    e = math.sqrt(efficiency)
    for t in range(n):
        a_eq[t, 2 * n + t] = 1
        a_eq[t, 2 * n + (t - 1) % n] = -1
        a_eq[t, t] = -e
        a_eq[t, n + t] = 1 / e
    a_ub = np.zeros((n, 3 * n + 1))
    a_ub[np.arange(n), np.arange(n)] = 1
    a_ub[np.arange(n), n + np.arange(n)] = -1
    a_ub[:, -1] = -1
    r = linprog(
        c,
        A_ub=a_ub,
        b_ub=-net,
        A_eq=a_eq,
        b_eq=b_eq,
        bounds=[(0, power)] * (2 * n) + [(0, energy)] * n + [(None, None)],
        method="highs",
    )
    if r.status != 0:
        raise StudyError(f"The battery schedule has no solution: {r.message}")
    return r.x[n : 2 * n] - r.x[:n]


@study("distribution.daily", "Distribution network over a day", agent="distribution", input=DailyInput, long=True,
       patterns=(r"(\d|many|more|new) ?(evs?|ev chargers|electric vehicles?|heat pumps?)\b.*(network|grid|feeder)", r"(ev|electric vehicle) charging", r"smart charging", r"flexible demand", r"(local|community) battery"), examples=("What do 5000 EV chargers do to the local network?",))  # fmt: skip
def daily(ctx: Context, p: DailyInput) -> StudyResult:
    """24 three-phase power flows over a day with vehicle charging, solar, a local battery and flexible demand. Managed charging fills the valley; the battery lowers the peak."""
    spec, d, n = spec_for(
        ctx,
        DistributionInput(
            **{
                k: getattr(p, k)
                for k in p.model_fields_set
                if k in DistributionInput.model_fields and k not in ("ev_chargers", "pv_mw", "battery_mw")
            }
        ),
    )
    if d:  # What the network in the model already has counts unless the inputs say otherwise.
        known = {
            "ev_chargers": d.ev_chargers,
            "pv_mw": d.pv_mw,
            "battery_mw": d.battery_mw,
            "battery_mwh": d.battery_mwh,
        }
        p = p.model_copy(update={k: v for k, v in known.items() if v and k not in p.model_fields_set})
    peak = spec.peak_kw
    demand = peak * DAY * p.load_percent / 100
    if p.flexible_percent:
        moved = np.clip(demand - np.quantile(demand, 0.75), 0, p.flexible_percent / 100 * demand)
        demand = demand - moved + managed_profile(demand, float(moved.sum()), 0.25 * peak)
    ev_full = p.ev_chargers * p.ev_kw * p.ev_coincidence_percent / 100 / n
    ev_energy = float((ev_full * EV_EVENING).sum())
    ev = (
        ev_full * EV_EVENING
        if p.charging == "evening"
        else managed_profile(demand, ev_energy, max(ev_full, ev_energy / 12))
        if ev_energy
        else np.zeros(24)
    )
    pv = 1000 * p.pv_mw / n * SUN
    battery = peak_shave(demand + ev - pv, 1000 * p.battery_mw / n, 1000 * p.battery_mwh / n)
    rows: list[dict[str, Any]] = []
    for h in range(24):
        f = solve(
            replace(spec, ev_kw=float(ev[h]), pv_kw=float(pv[h]), battery_kw=float(battery[h])), float(demand[h] / peak)
        )
        if not f.converged:
            rows.append({"hour": h, "converged": False})
            continue
        j = judge(f)
        rows.append(
            {
                "hour": h,
                "converged": True,
                "net_mw": f.load_kw / 1000,
                "losses_kw": f.losses_kw,
                "lv_min_v": j["lv_min"] * 230.94,
                "lv_max_v": j["lv_max"] * 230.94,
                "feeder_loading": j["feeder_loading"],
                "transformer_loading": j["transformer_loading"],
                "primary_loading": j["primary_loading"],
                "problems": problems(j),
            }
        )
    lost = [r["hour"] for r in rows if not r["converged"]]
    ok = [r for r in rows if r["converged"]]
    checks = Checks()
    checks.add(
        "solved",
        "All hours have a solution",
        not lost,
        f"No solution in hours {', '.join(map(str, lost))}" if lost else "24 hours solved",
    )
    bad = {k: [r["hour"] for r in ok if k in r["problems"]] for k in WORDS}
    for k, hours in bad.items():
        checks.add(
            k,
            KEPT[k],
            not hours,
            f"Not in {len(hours)} hours, first at {hours[0]:02d}:00"
            if hours
            else "In the hours that have a solution"
            if lost
            else "All day",
        )
    if not ok:
        return StudyResult(status="not_converged", engine=dss_engine(), summary="No hour of the day has a solution")
    top = max(ok, key=lambda r: r["net_mw"])
    hours = list(range(24))
    get = lambda key: [r.get(key) for r in rows]  # noqa: E731
    energy, loss = sum(r["net_mw"] for r in ok), sum(r["losses_kw"] for r in ok) / 1000
    any_bad = ([f"no solution in {len(lost)} hours"] if lost else []) + [WORDS[k] for k, h in bad.items() if h]
    return StudyResult(
        engine=dss_engine("Three-phase power flow for each hour"), summary=f"The peak is {fmt(top['net_mw'])} MW at {top['hour']:02d}:00 with {p.ev_chargers:,} chargers on {'managed' if p.charging == 'managed' else 'evening'} charging. Losses take {100 * loss / energy:.1f} % of the energy. " + ("All limits are kept all day." if not any_bad else "Outside limits at some hours: " + ", ".join(any_bad) + "."),
        kpis=[Kpi(key="peak_mw", label="Peak net demand", value=top["net_mw"], unit="MW", note=f"at {top['hour']:02d}:00"), Kpi(key="energy_mwh", label="Energy in the day", value=energy, unit="MWh"), Kpi(key="ev_mwh", label="Vehicle charging", value=float(ev.sum()) / 1000, unit="MWh"), Kpi(key="losses_percent", label="Losses", value=100 * loss / energy if energy else 0.0, unit="%"), Kpi(key="lv_min_v", label="Lowest customer voltage", value=min(r["lv_min_v"] for r in ok), unit="V"), Kpi(key="transformer_loading_percent", label="Highest transformer loading", value=max(r["transformer_loading"] for r in ok), unit="%")],
        charts=[
            Chart(key="demand", title="Demand by hour", x_label="Hour", x=hours, y_label="Power", y_unit="MW", traces=[Trace(key="demand", label="Demand", values=(demand / 1000).tolist(), style="area", stack=True), Trace(key="ev", label="Vehicle charging", values=(ev / 1000).tolist(), style="area", stack=True), Trace(key="net", label="Net of solar and battery", values=get("net_mw"))]),
            Chart(key="voltage", title="Customer voltage", x_label="Hour", x=hours, y_label="Voltage", y_unit="V", traces=[Trace(key="min", label="Lowest", values=get("lv_min_v")), Trace(key="max", label="Highest", values=get("lv_max_v"))], limits=[{"value": 216.2, "label": "Lowest permitted"}, {"value": 253, "label": "Highest permitted"}]),
            Chart(key="loading", title="Loading", x_label="Hour", x=hours, y_label="Loading", y_unit="%", traces=[Trace(key=k, label=lab, values=get(f"{k}_loading")) for k, lab in (("feeder", "Feeder cable"), ("transformer", "Secondary transformers"), ("primary", "Primary transformers"))], limits=[{"value": 100, "label": "Rating"}]),
        ],
        tables=[Table(key="hours", title="Hours", columns=cols(("hour", "Hour"), ("net_mw", "Net demand", "MW"), ("losses_kw", "Losses", "kW"), ("lv_min_v", "Lowest voltage", "V"), ("lv_max_v", "Highest voltage", "V"), ("feeder_loading", "Feeder", "%", 100), ("transformer_loading", "Transformers", "%", 100), ("primary_loading", "Primary", "%", 100)), rows=[{k: v for k, v in r.items() if k not in ("problems", "converged")} for r in rows])],
        checks=checks.items, assumptions=[*ASSUMPTIONS, "Demand, charging and solar follow representative daily shapes"], limitations=LIMITATIONS,
    )  # fmt: skip


class ReinforcementInput(DistributionInput):
    growth_percent: float = Q(
        40.0, "%", "Growth in peak demand", ge=0, le=300, hints=("growth", "increase", "grows", "rises")
    )
    max_steps: int = P(20, "Most upgrades to try", ge=1, le=60, advanced=True)


CABLES_11 = ["cable_11_95", "cable_11_185", "cable_11_300"]
CABLES_LV = ["cable_04_95", "cable_04_185", "cable_04_300"]


def upgrades(s: FeederSpec, found: list[str]) -> list[tuple[str, FeederSpec, float]]:
    """Possible next upgrades for these problems, with the cost for all feeders."""
    out: list[tuple[str, FeederSpec, float]] = []
    n_sub = s.feeders * s.sections
    tx_cost = {500.0: 22_000, 1000.0: 32_000, 315.0: 18_000}.get(s.transformer_kva, 45 * s.transformer_kva)
    if {"feeder", "low_voltage"} & set(found):
        if s.feeder_type in CABLES_11[:-1]:
            t = CABLES_11[CABLES_11.index(s.feeder_type) + 1]
            out.append(
                (
                    f"Feeders to {cat.LINE_TYPES[t].label}",
                    replace(s, feeder_type=t),
                    s.feeders * s.feeder_km * cat.LINE_TYPES[t].capex_gbp_per_km,
                )
            )
        if s.extra_feeders < 3:
            out.append(
                (
                    "Second circuit on the feeders" if not s.extra_feeders else "One more circuit on the feeders",
                    replace(s, extra_feeders=s.extra_feeders + 1),
                    s.feeders * s.feeder_km * cat.LINE_TYPES[s.feeder_type].capex_gbp_per_km,
                )
            )
        if s.v_target_pu < 1.045:
            out.append(
                (
                    "Raise the primary voltage target by 1 %",
                    replace(s, v_target_pu=round(s.v_target_pu + 0.01, 3)),
                    10_000,
                )
            )
    if {"transformer", "low_voltage"} & set(found) and s.extra_transformers < 6:
        out.append(
            (
                f"One more {s.transformer_kva:g} kVA transformer at each secondary substation",
                replace(s, extra_transformers=s.extra_transformers + 1),
                n_sub * (tx_cost + 25_000),
            )
        )
    if {"lv", "low_voltage", "unbalance"} & set(found) and s.lv_type in CABLES_LV[:-1]:
        t = CABLES_LV[CABLES_LV.index(s.lv_type) + 1]
        out.append(
            (
                f"Low-voltage cable to {cat.LINE_TYPES[t].label}",
                replace(s, lv_type=t),
                n_sub * lv_feeders_per_section(s) * s.lv_m / 1000 * cat.LINE_TYPES[t].capex_gbp_per_km,
            )
        )
    if "unbalance" in found:
        out.append(
            (
                "Move single-phase customers between phases",
                replace(s, phase_split=tuple(1 / 3 + (x - 1 / 3) / 2 for x in s.phase_split)),
                n_sub * 8_000,
            )
        )
    if "primary" in found:
        out.append(("One more 24 MVA primary transformer", replace(s, primary_mva=s.primary_mva + 24), 1_800_000))
    if "high_voltage" in found:
        out.append(
            ("Lower the primary voltage target by 1 %", replace(s, v_target_pu=round(s.v_target_pu - 0.01, 3)), 10_000)
        )
    return out


def excess(j: dict[str, float]) -> float:
    lim = Limits()
    over = sum(
        max(0.0, j[k] / lim.loading - 1)
        for k in ("feeder_loading", "transformer_loading", "lv_loading", "primary_loading")
    )
    return over + 8 * (j["low_voltage"] + j["high_voltage"]) + max(0.0, j["unbalance"] / lim.unbalance - 1)


@study("distribution.reinforcement", "Distribution reinforcement plan", agent="distribution", input=ReinforcementInput, long=True,
       patterns=(r"distribution .*reinforc", r"reinforc.* (distribution|feeder|local)", r"upgrade.*(feeder|distribution)"), examples=("Plan distribution reinforcement for 40% demand growth",))  # fmt: skip
def reinforcement(ctx: Context, p: ReinforcementInput) -> StudyResult:
    """Finds upgrades that bring the network within limits after growth. Each step takes the upgrade that removes most violation for its cost, and the network is solved again after each."""
    spec, _, n = spec_for(ctx, p)
    scale = p.load_percent / 100 * (1 + p.growth_percent / 100)
    # Growth uses the present plant: the number of transformers and feeders is fixed by today's peak.
    flow = solve(spec, scale)
    steps: list[dict[str, Any]] = []
    j = judge(flow) if flow.converged else None
    start, found = j, problems(j) if j else ["low_voltage", "feeder", "transformer"]
    initial = list(found)
    total, current = 0.0, spec
    while found and len(steps) < p.max_steps:
        best = None
        now = excess(j) if j else 100.0
        for label, option, cost in upgrades(current, found):
            f = solve(option, scale)
            if not f.converged:
                continue
            jj = judge(f)
            gain = (now - excess(jj)) / max(cost, 1.0)
            if now - excess(jj) > 1e-6 and (best is None or gain > best[0]):
                best = (gain, label, option, cost, jj)
        if best is None:
            break
        _, label, current, cost, j = best
        found = problems(j)
        total += cost
        steps.append(
            {
                "step": len(steps) + 1,
                "upgrade": label,
                "cost_m": cost * n / 1e6,
                "total_m": total * n / 1e6,
                "feeder_loading": j["feeder_loading"],
                "transformer_loading": j["transformer_loading"],
                "primary_loading": j["primary_loading"],
                "lv_min_v": j["lv_min"] * 230.94,
                "left": ", ".join(WORDS[x] for x in found) or "None",
            }
        )
    checks = Checks()
    if j:
        limit_checks(j, checks)
    peak = spec.peak_kw * scale * n / 1000
    if not initial:
        text = f"The network carries {fmt(peak)} MW after {p.growth_percent:g} % growth without reinforcement."
    elif not found:
        text = f"For {fmt(peak)} MW after {p.growth_percent:g} % growth, {len(steps)} upgrade{'s' if len(steps) != 1 else ''} at {gbp(total * n / 1e6)} million bring{'s' if len(steps) == 1 else ''} the network within limits."
    else:
        text = f"The upgrades considered do not bring the network within limits at {fmt(peak)} MW. What remains: {', '.join(WORDS[x] for x in found)}. A new primary substation or feeder route is needed."
    before = [
        {"item": lab, "before": start[k] * m if start else None, "after": j[k] * m if j else None, "unit": u}
        for lab, k, m, u in (
            ("Feeder loading", "feeder_loading", 1, "%"),
            ("Transformer loading", "transformer_loading", 1, "%"),
            ("Low-voltage cable loading", "lv_loading", 1, "%"),
            ("Primary loading", "primary_loading", 1, "%"),
            ("Lowest customer voltage", "lv_min", 230.94, "V"),
            ("Voltage unbalance", "unbalance", 1, "%"),
        )
    ]
    return StudyResult(
        status="ok", engine=dss_engine("Greedy upgrades, each solved as a three-phase power flow"), summary=text,
        kpis=[Kpi(key="capex_m", label="Reinforcement cost", value=total * n / 1e6, unit="£m"), Kpi(key="steps", label="Upgrades", value=len(steps)), Kpi(key="cost_per_kw", label="Cost of added capacity", value=total * n / max(peak * 1000 - spec.peak_kw * n, 1.0), unit="GBP/kW")],
        tables=[Table(key="steps", title="Upgrades in order", columns=cols(("step", "Step"), ("upgrade", "Upgrade"), ("cost_m", "Cost", "£m"), ("total_m", "Total", "£m"), ("feeder_loading", "Feeder", "%", 100), ("transformer_loading", "Transformers", "%", 100), ("lv_min_v", "Lowest voltage", "V"), ("left", "Problems left")), rows=steps), Table(key="before", title="Before and after", columns=cols(("item", "Quantity"), ("before", "Before"), ("after", "After"), ("unit", "Unit")), rows=before)],
        checks=checks.items, assumptions=[*ASSUMPTIONS, "Unit costs are illustrative planning assumptions"], limitations=[*LIMITATIONS, "Each step is the best next one. A different set of upgrades can be cheaper overall"],
    )  # fmt: skip


class DesignInput(StudyInput):
    customers: int = P(
        5000, "Homes", ge=20, le=200000, hints=("homes", "customers", "houses", "households", "dwellings")
    )
    admd_kw: float = Q(
        2.0, "kW", "Peak demand of a home after diversity", gt=0.2, le=15, hints=("home", "each", "admd")
    )
    commercial_mw: float = Q(
        2.0, "MW", "Commercial and industrial peak", ge=0, hints=("commercial", "industrial", "business"), primary=True
    )
    radius_km: float = Q(3.0, "km", "Distance from the primary substation to the edge", gt=0.2, le=40, primary=True)
    ev_share_percent: float = Q(
        30.0, "%", "Homes with a vehicle charger", ge=0, le=100, hints=("ev", "vehicle", "charger")
    )
    heat_pump_share_percent: float = Q(20.0, "%", "Homes with a heat pump", ge=0, le=100, hints=("heat", "pump"))
    margin_percent: float = Q(20.0, "%", "Spare capacity", ge=0, le=100, hints=("spare", "margin"))


@study("distribution.design", "Design a local distribution network", agent="distribution", input=DesignInput, long=True,
       patterns=(r"design .*(local|distribution|town|village|estate|housing)", r"(network|supply) for [\d,]+ (homes|houses|customers|households)"), examples=("Design a distribution network for 8000 homes",))  # fmt: skip
def design(ctx: Context, p: DesignInput) -> StudyResult:
    """Sizes the primary substation, feeders, secondary substations and cables for a district, then solves the design with OpenDSS and corrects it until all limits are kept."""
    ev_kw = p.customers * p.ev_share_percent / 100 * 7.4 * 0.20
    hp_kw = p.customers * p.heat_pump_share_percent / 100 * 1.7
    base = p.customers * p.admd_kw + 1000 * p.commercial_mw
    peak = (base + ev_kw + hp_kw) * (1 + p.margin_percent / 100)
    pf = 0.97
    cable = cat.LINE_TYPES["cable_11_300"]
    per_feeder = (
        math.sqrt(3) * 11 * cable.max_i_ka * 1000 * pf * 0.5
    )  # Half the rating, so that a neighbour can be picked up.
    feeders = max(2, math.ceil(peak / per_feeder))
    units = max(2, math.ceil(peak / pf / 24000) + 1)  # One transformer can be out.
    kva = 1000.0 if peak / feeders > 3000 else 500.0
    sections = min(20, max(3, math.ceil(peak / feeders / pf / (0.7 * kva))))
    s = FeederSpec(
        peak_kw=peak,
        power_factor=pf,
        primary_mva=24.0 * units,
        feeders=feeders,
        feeder_km=p.radius_km * 1.3,
        sections=sections,
        transformer_kva=kva,
        lv_type="cable_04_185",
        lv_m=180,
    )
    f = solve(s)
    changes = []
    for _ in range(25):
        j = judge(f) if f.converged else None
        found = problems(j) if j else ["low_voltage", "feeder"]
        if not found:
            break
        options = []
        for label, o, cost in upgrades(s, found):
            g = solve(o)
            if g.converged:
                options.append(((excess(j) if j else 100) - excess(judge(g)), -cost, label, o, g))
        options = [o for o in options if o[0] > 1e-6]
        if not options:
            break
        _, _, label, s, f = max(options, key=lambda o: o[0] / max(-o[1], 1))
        changes.append(label)
    if not f.converged:
        return StudyResult(
            status="not_converged",
            engine=dss_engine(),
            summary="No design of this kind carries the demand over this distance. A higher feeder voltage or more primary substations are needed",
        )
    j = judge(f)
    checks = Checks()
    limit_checks(j, checks)
    firm = 24.0 * (units - 1)
    checks.limit("firm", "Peak within firm capacity with one primary transformer out", peak / pf / 1000, firm, "MVA")
    n_tx = transformers_per_section(s) * s.sections * feeders
    n_lv = lv_feeders_per_section(s) * s.sections * feeders
    lv_t, tx_cost = cat.LINE_TYPES[s.lv_type], {500.0: 22_000, 1000.0: 32_000}[kva]
    bill = [
        {"item": "24 MVA 33/11 kV transformers with switchgear", "quantity": units, "unit": "", "cost_m": units * 1.8},
        {"item": f"11 kV feeders, {cable.label}", "quantity": feeders * (1 + s.extra_feeders) * s.feeder_km, "unit": "km", "cost_m": feeders * (1 + s.extra_feeders) * s.feeder_km * cable.capex_gbp_per_km / 1e6},
        {"item": f"Secondary transformers, {kva:g} kVA, with switchgear", "quantity": n_tx, "unit": "", "cost_m": n_tx * (tx_cost + 25_000) / 1e6},
        {"item": f"Low-voltage feeders, {lv_t.label}", "quantity": n_lv * s.lv_m / 1000, "unit": "km", "cost_m": n_lv * s.lv_m / 1000 * lv_t.capex_gbp_per_km / 1e6},
    ]  # fmt: skip
    capex = sum(b["cost_m"] for b in bill)
    found = problems(j)
    spec = {
        "p_peak_mw": peak / 1000,
        "primary_mva": s.primary_mva,
        "feeders": feeders * (1 + s.extra_feeders),
        "feeder_length_km": s.feeder_km,
        "substations_per_feeder": s.sections,
        "feeder_type": s.feeder_type,
        "transformer_kva": kva,
        "lv_type": s.lv_type,
        "lv_length_m": s.lv_m,
        "customers": p.customers,
        "power_factor": pf,
    }
    return StudyResult(
        engine=dss_engine("Sizing rules, then three-phase power flow with corrections"),
        summary=f"{p.customers:,} homes and {fmt(p.commercial_mw)} MW of business need {fmt(peak / 1000)} MW at peak. The design has a primary substation with {units} x 24 MVA, {feeders} feeders of {fmt(s.feeder_km)} km and {n_tx} secondary transformers, for about {gbp(capex)} million. " + ("It keeps all limits." if not found else "It does not keep all limits: " + ", ".join(WORDS[x] for x in found) + "."),
        kpis=[Kpi(key="peak_mw", label="Peak demand with spare capacity", value=peak / 1000, unit="MW"), Kpi(key="capex_m", label="Build cost", value=capex, unit="£m"), Kpi(key="cost_per_home", label="Cost for each home", value=1e6 * capex / p.customers, unit="GBP"), Kpi(key="losses_mw", label="Losses at peak", value=f.losses_kw / 1000, unit="MW"), Kpi(key="feeders", label="Feeders", value=feeders)],
        tables=[Table(key="bill", title="Main equipment", columns=cols(("item", "Equipment"), ("quantity", "Quantity"), ("unit", "Unit"), ("cost_m", "Cost", "£m")), rows=bill), Table(key="demand", title="Peak demand", columns=cols(("item", "Part"), ("mw", "Peak", "MW")), rows=[{"item": "Homes", "mw": p.customers * p.admd_kw / 1000}, {"item": "Business", "mw": p.commercial_mw}, {"item": "Vehicle charging", "mw": ev_kw / 1000}, {"item": "Heat pumps", "mw": hp_kw / 1000}, {"item": "Spare capacity", "mw": peak * p.margin_percent / (100 + p.margin_percent) / 1000}])],
        charts=voltage_chart(f), checks=checks.items,
        assumptions=[*ASSUMPTIONS, "Vehicle chargers of 7.4 kW, 20 % in use at the peak", "Heat pumps add 1.7 kW after diversity", "Feeders are planned to half their rating so that a neighbour can be picked up", "Unit costs are illustrative planning assumptions", *(f"Corrected after solving: {c}" for c in changes)],
        limitations=[*LIMITATIONS, "A concept for costing. Routes, earthing, protection and connections need detailed design by a qualified engineer"],
        data={"component": {"kind": "distribution_network", "values": spec}},
    )  # fmt: skip
