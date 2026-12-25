"""Hourly demand and renewable output of a whole system, before anything is dispatched."""

from __future__ import annotations

import numpy as np

from genii_energy.engines.profiles import moment, series
from genii_energy.fields import P, Q
from genii_energy.model.components import DistributionNetwork, Load, SolarFarm, WindFarm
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


class ProfilesInput(StudyInput):
    days: int = Q(7, "day", "Period", ge=1, le=366, primary=True)
    start: str = P("2030-01-14", "First day", pattern=r"^\d{4}-\d{2}-\d{2}")
    load_percent: float = Q(100.0, "%", "Demand, share of the model's peak", gt=0, le=300, hints=("demand", "load"))
    seed: int = P(1, "Synthetic weather series", ge=0, advanced=True)


@study("renewables.profiles", "Demand and renewable profiles", agent="renewables", input=ProfilesInput, needs_model=True,
       patterns=(r"(demand|renewable|load|generation|wind|solar) (and \w+ )?profiles?", r"residual (demand|load)", r"renewable variability|variability of (the )?(wind|solar|renewables?)"),
       examples=("Show the demand and renewable profiles of this system for two weeks", "How large is the residual demand after wind and solar?"))  # fmt: skip
def system_profiles(ctx: Context, p: ProfilesInput) -> StudyResult:
    """Hourly demand, wind and solar output of the open model, and the residual demand that other plant, storage and imports must cover."""
    s = ctx.model
    n = p.days * 24
    x = series(s, p.start, n, p.seed, load=p.load_percent / 100)
    if not x.demand and not x.wind and not x.solar:
        raise StudyError("The model has neither demand nor wind nor solar")
    groups: dict[str, np.ndarray] = {}
    rows = []

    def add(group: str, name: str, mw: np.ndarray, size: float) -> None:
        groups[group] = groups.get(group, np.zeros(n)) + mw
        rows.append({"name": name, "group": group, "size": size, "mean": float(mw.mean()), "max": float(mw.max()), "min": float(mw.min()), "use": 100 * float(mw.mean()) / size if size else None})

    for w in s.of(WindFarm):
        add("Offshore wind" if w.offshore else "Onshore wind", w.name, x.wind[w.id] * w.p_max_mw, w.p_max_mw)
    for f in s.of(SolarFarm):
        add("Solar", f.name, x.solar[f.id] * f.p_ac_mw, f.p_ac_mw)
    for ld in s.of(Load):
        add("Demand", ld.name, x.demand[ld.id], ld.p_mw * p.load_percent / 100)
    for d in s.of(DistributionNetwork):
        add("Demand", d.name, x.demand[d.id], d.p_peak_mw * p.load_percent / 100)
    demand = groups.pop("Demand", np.zeros(n))
    green = sum(groups.values(), np.zeros(n))
    residual = demand - green
    ramp = np.diff(green) if n > 1 else np.zeros(1)
    share = 100 * float(np.minimum(green, demand).sum() / demand.sum()) if demand.sum() > 0 else None
    low = np.sort(green)[: max(1, n // 20)].mean()
    iso = x.iso()
    t0 = moment(p.start)
    checks = Checks()
    cap = sum(w.p_max_mw for w in s.of(WindFarm)) + sum(f.p_ac_mw for f in s.of(SolarFarm))
    checks.limit("capacity", "Output stays within installed capacity", float(green.max()), cap * (1 + 1e-9), "MW")
    sun = groups.get("Solar")
    if sun is not None:
        night = np.array([t.hour in (0, 1, 2, 23) for t in x.index])
        checks.limit("night", "No solar output at night", float(sun[night].max()) if night.any() else 0.0, 1e-6, "MW")
    return StudyResult(
        engine=engine("GENII profiles", "Correlated synthetic wind, irradiance and temperature with turbine and module models"),
        summary=f"From {t0:%d %B %Y} over {p.days} days, demand lies between {fmt(demand.min())} and {fmt(demand.max())} MW. Wind and solar give between {fmt(green.min())} and {fmt(green.max())} MW" + (f" and could cover {fmt(share)} % of demand" if share is not None else "") + f". The residual demand reaches {fmt(residual.max())} MW.",
        kpis=[
            Kpi(key="peak_demand_mw", label="Highest demand", value=float(demand.max()), unit="MW"), Kpi(key="mean_renewable_mw", label="Mean wind and solar", value=float(green.mean()), unit="MW"),
            Kpi(key="share_percent", label="Demand wind and solar could cover", value=share, unit="%"), Kpi(key="peak_residual_mw", label="Highest residual demand", value=float(residual.max()), unit="MW"),
            Kpi(key="surplus_mwh", label="Surplus energy", value=float(np.clip(-residual, 0, None).sum()), unit="MWh"), Kpi(key="max_ramp_mw", label="Largest change in an hour", value=float(np.abs(ramp).max()), unit="MW"),
            Kpi(key="low_mw", label="Mean of the lowest 5 % of hours", value=float(low), unit="MW"),
        ],
        tables=[Table(key="assets", title="Assets", columns=cols(("name", "Asset"), ("group", "Type"), ("size", "Size", "MW"), ("mean", "Mean", "MW"), ("max", "Highest", "MW"), ("min", "Lowest", "MW"), ("use", "Mean of size", "%")), rows=rows)],
        charts=[
            Chart(key="profiles", title="Wind and solar against demand", x_label="Time", x=iso, y_label="Power", y_unit="MW", traces=[*(Trace(key=k, label=k, values=v, style="area", stack=True) for k, v in groups.items()), Trace(key="demand", label="Demand", values=demand)]),
            Chart(key="residual", title="Residual demand", x_label="Time", x=iso, y_label="Power", y_unit="MW", traces=[Trace(key="residual", label="Residual demand", values=residual, style="area")]),
            Chart(key="temperature", title="Air temperature", x_label="Time", x=iso, y_label="Temperature", y_unit="°C", traces=[Trace(key="t", label="Temperature", values=x.temperature_c)]),
        ],
        checks=checks.items, assumptions=x.notes, limitations=["Wind and solar are what is available. A dispatch decides what is used"],
        data={"index": iso, "p_mw": {**{w.id: x.wind[w.id] * w.p_max_mw for w in s.of(WindFarm)}, **{f.id: x.solar[f.id] * f.p_ac_mw for f in s.of(SolarFarm)}}, "demand_mw": demand},
    )  # fmt: skip
