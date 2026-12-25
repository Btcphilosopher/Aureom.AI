"""Wind farms: power curve, layout, wakes and yield."""

from __future__ import annotations

import math
from functools import lru_cache
from typing import Literal

import numpy as np

from genii_energy import catalogue as cat
from genii_energy.engines.renewables.weather import lull, synthetic, wind_speed
from genii_energy.fields import P, Q
from genii_energy.model.components import WindFarm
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

RHO = 1.225
SPEEDS = np.arange(0.0, 35.01, 0.25)


@lru_cache(maxsize=64)
def power_curve(key: str, turbulence: float = 0.08) -> np.ndarray:
    """Electrical output in MW at each of SPEEDS, averaged over turbulence."""
    t = cat.TURBINES[key]
    area = math.pi * t.rotor_m**2 / 4
    fine = np.arange(0, 45, 0.05)
    p = np.minimum(0.5 * RHO * area * t.cp_max * fine**3 / 1e6, t.rated_mw)
    p[(fine < t.cut_in) | (fine > t.cut_out)] = 0
    out = []
    for u in SPEEDS:
        sigma = max(turbulence * u, 1e-3)
        w = np.exp(-0.5 * ((fine - u) / sigma) ** 2)
        # Turbulence smooths the knee, not the storm cut-out, which acts on ten-minute means.
        out.append(
            0.0
            if u > t.cut_out or u < t.cut_in * 0.8
            else float((p * w)[fine <= t.cut_out].sum() / w[fine <= t.cut_out].sum())
        )
    return np.array(out)


@lru_cache(maxsize=64)
def thrust_curve(key: str) -> np.ndarray:
    """Thrust coefficient from the power coefficient by one-dimensional momentum theory."""
    t = cat.TURBINES[key]
    area = math.pi * t.rotor_m**2 / 4
    p = power_curve(key)
    cp = np.where(SPEEDS > 0, p * 1e6 / (0.5 * RHO * area * np.maximum(SPEEDS, 0.1) ** 3) / 0.94, 0)
    a_grid = np.linspace(0, 1 / 3, 400)
    a = np.interp(np.clip(cp, 0, 0.592), 4 * a_grid * (1 - a_grid) ** 2, a_grid)
    return np.where(p > 0, 4 * a * (1 - a), 0.0)


def layout(n: int, spacing_m: float) -> np.ndarray:
    """Staggered rows, filled towards a square."""
    columns = math.ceil(math.sqrt(n))
    xy = [((k % columns + 0.5 * ((k // columns) % 2)) * spacing_m, (k // columns) * spacing_m * 0.95) for k in range(n)]
    out = np.array(xy, float)
    return out - out.mean(axis=0)


def wake_field(
    xy: np.ndarray, d: float, u: np.ndarray, ct_of, direction_deg: float, model: str, k: float
) -> np.ndarray:
    """Wind speed at each turbine (turbines x speeds) for wind from `direction_deg`."""
    th = math.radians(direction_deg)
    along = -(xy[:, 0] * math.sin(th) + xy[:, 1] * math.cos(th))
    across = xy[:, 0] * math.cos(th) - xy[:, 1] * math.sin(th)
    order = np.argsort(along)
    local = np.tile(u, (len(xy), 1))
    ct = np.zeros_like(local)
    for pos, i in enumerate(order):
        up = order[:pos]
        x = along[i] - along[up]
        keep = x > 0.5 * d
        up, x = up[keep], x[keep]
        if up.size:
            r = across[i] - across[up]
            c = np.clip(ct[up], 0, 0.96)
            if model == "jensen":
                radius = d / 2 + k * x
                deficit = np.where(
                    (np.abs(r) < radius)[:, None], (1 - np.sqrt(1 - c)) / (1 + 2 * k * x / d)[:, None] ** 2, 0.0
                )
            else:
                beta = 0.5 * (1 + np.sqrt(1 - c)) / np.sqrt(1 - c)
                sigma = (k * x / d)[:, None] + 0.2 * np.sqrt(beta)
                inside = np.clip(1 - c / (8 * sigma**2), 0, 1)
                deficit = (1 - np.sqrt(inside)) * np.exp(-0.5 * (r[:, None] / d) ** 2 / sigma**2)
            local[i] = u * np.clip(1 - np.sqrt((deficit**2).sum(axis=0)), 0.05, 1)
        ct[i] = ct_of(local[i])
    return local


ROSE = np.array([0.055, 0.050, 0.050, 0.055, 0.060, 0.070, 0.095, 0.145, 0.150, 0.115, 0.085, 0.070])
"""Share of time by 30-degree sector from north: prevailing south-westerly, as over Britain."""


@lru_cache(maxsize=128)
def farm_curve(
    turbine: str, n: int, spacing_d: float, offshore: bool, model: str = "gaussian"
) -> tuple[np.ndarray, np.ndarray]:
    """Farm output per turbine in MW with wakes at each speed, averaged over direction; and by sector."""
    t = cat.TURBINES[turbine]
    pc, tc = power_curve(turbine), thrust_curve(turbine)
    if n == 1:
        return pc, np.tile(pc, (12, 1))
    xy = layout(n, spacing_d * t.rotor_m)
    u = SPEEDS[::4]
    k = (0.05 if offshore else 0.075) if model == "jensen" else (0.025 if offshore else 0.040)
    ct_of = lambda v: np.interp(v, SPEEDS, tc)  # noqa: E731
    sectors = []
    for s in range(12):
        total = np.zeros(len(u))
        for shift in (-10, 0, 10):
            local = wake_field(xy, t.rotor_m, u, ct_of, 30 * s + shift, model, k)
            total += np.interp(local, SPEEDS, pc).mean(axis=0) / 3
        sectors.append(np.interp(SPEEDS, u, total))
    by_sector = np.minimum(np.array(sectors), pc)
    return ROSE @ by_sector, by_sector


def output_per_unit(w: WindFarm, speeds: np.ndarray, model: str = "gaussian") -> np.ndarray:
    """Hourly output as a share of installed capacity, after wakes, electrical losses and availability."""
    t = cat.TURBINES[w.turbine]
    curve, _ = farm_curve(w.turbine, min(w.turbines, 150), w.spacing_d, w.offshore, model)
    pu = np.interp(speeds, SPEEDS, curve) / t.rated_mw * (1 - w.electrical_loss) * w.availability
    if w.export_limit_mw:
        pu = np.minimum(pu, w.export_limit_mw / w.p_max_mw)
    return np.clip(pu, 0, 1)


def weibull_pdf(mean: float, k: float) -> np.ndarray:
    a = mean / math.gamma(1 + 1 / k)
    s = np.maximum(SPEEDS, 1e-9)
    f = k / a * (s / a) ** (k - 1) * np.exp(-((s / a) ** k))
    return f / (f.sum() * 0.25)


class WindInput(StudyInput):
    farm: str | None = P(None, "Wind farm in the model (the inputs below when empty)")
    p_max_mw: float = Q(400.0, "MW", "Installed capacity", gt=0, le=10000, primary=True)
    offshore: bool = P(True, "Offshore", hints=("offshore",))
    turbine: str | None = P(None, "Turbine from the catalogue")
    mean_wind_ms: float | None = Q(None, "m/s", "Mean wind at hub height", gt=2, lt=16, primary=True)
    weibull_k: float = P(2.1, "Weibull shape", gt=1, lt=4, advanced=True)
    spacing_d: float = P(8.0, "Spacing in rotor diameters", ge=3, le=16, hints=("spacing", "diameters"))
    wake_model: Literal["gaussian", "jensen"] = P("gaussian", "Wake model", advanced=True)
    export_limit_mw: float | None = Q(None, "MW", "Export limit", gt=0, hints=("export", "limit", "connection"))
    availability: float = P(0.95, "Availability", gt=0.5, le=1, advanced=True)
    seed: int = P(1, "Synthetic weather series", ge=0, advanced=True)


@study("renewables.wind_farm", "Wind farm design and yield", agent="renewables", input=WindInput,
       patterns=(r"wind farm.*(yield|layout|wake|output|design|capacity factor)", r"(yield|layout|wake|design|output) .*wind farm", r"\bwakes?\b", r"wind (yield|resource)"), examples=("Design a 400 MW offshore wind farm with 7 rotor diameter spacing",))  # fmt: skip
def wind_farm(ctx: Context, p: WindInput) -> StudyResult:
    """Layout, wake losses by direction, energy yield, capacity factor, curtailment and sensitivity of a wind farm, with an hourly synthetic year."""
    from genii_energy.model import build as make
    from genii_energy.model.components import WindFarm as WF

    assumptions: list[str] = []
    if p.farm and ctx.system:
        w = ctx.system.get(p.farm, WF)
    else:
        op = make.wind_farm(
            None,
            bus="x",
            p_max_mw=p.p_max_mw,
            offshore=p.offshore,
            turbine=p.turbine,
            spacing_d=p.spacing_d,
            weibull_k=p.weibull_k,
            availability=p.availability,
            export_limit_mw=p.export_limit_mw,
            **({"mean_wind_ms": p.mean_wind_ms} if p.mean_wind_ms else {}),
        )
        w = WF.model_validate(op.values | {"kind": "wind_farm"})
        assumptions += [
            f"{WF.model_fields[k].title or k}: {getattr(w, k)}. {v}"
            for k, v in w.assumed.items()
            if k in ("turbine", "turbines", "mean_wind_ms")
        ]
    t = cat.TURBINES[w.turbine]
    n = min(w.turbines, 150)
    if w.turbines > 150:
        assumptions.append("Wakes are calculated for 150 turbines and applied to the whole farm")
    curve, by_sector = farm_curve(w.turbine, n, w.spacing_d, w.offshore, p.wake_model)
    free = power_curve(w.turbine)
    pdf = weibull_pdf(w.mean_wind_ms, w.weibull_k)
    gross = float((free * pdf).sum() * 0.25)
    waked = float((curve * pdf).sum() * 0.25)
    limit = (w.export_limit_mw or math.inf) / w.turbines
    after = curve * (1 - w.electrical_loss) * w.availability
    net = float((np.minimum(after, limit) * pdf).sum() * 0.25)
    curtailed = float((after * pdf).sum() * 0.25) - net
    size = w.turbines * t.rated_mw
    scale = w.p_max_mw / size
    aep = net * w.turbines * 8760 * scale / 1000
    cf = net / t.rated_mw
    wake_loss = 1 - waked / gross
    weather = synthetic(seed=p.seed)
    speeds = wind_speed(weather, w.mean_wind_ms, w.weibull_k, 1)
    hourly = output_per_unit(w, speeds, p.wake_model) * w.p_max_mw
    monthly = np.array([hourly[weather.index.month == m].mean() for m in range(1, 13)])
    sector_loss = [float(100 * (1 - (by_sector[s] * pdf).sum() / (free * pdf).sum())) for s in range(12)]
    sens = []
    for d in (4, 5, 6, 7, 8, 10, 12):
        c, _ = farm_curve(w.turbine, n, float(d), w.offshore, p.wake_model)
        sens.append(
            {
                "case": f"Spacing {d} D",
                "wake_loss_percent": 100 * (1 - float((c * pdf).sum()) / float((free * pdf).sum())),
                "capacity_factor": 100
                * float((c * pdf).sum() * 0.25)
                * (1 - w.electrical_loss)
                * w.availability
                / t.rated_mw,
            }
        )
    for dv in (-1.0, -0.5, 0.5, 1.0):
        f = weibull_pdf(w.mean_wind_ms + dv, w.weibull_k)
        sens.append(
            {
                "case": f"Mean wind {w.mean_wind_ms + dv:g} m/s",
                "wake_loss_percent": 100 * (1 - float((curve * f).sum()) / float((free * f).sum())),
                "capacity_factor": 100 * float((after * f).sum() * 0.25) / t.rated_mw,
            }
        )
    checks = Checks()
    checks.add("betz", "Power coefficient below the Betz limit", t.cp_max < 0.593, f"{t.cp_max:.2f} against 0.593")
    checks.add(
        "series",
        "The hourly year agrees with the wind distribution",
        abs(hourly.mean() / w.p_max_mw - cf) < 0.05,
        f"Capacity factor {100 * hourly.mean() / w.p_max_mw:.1f} % against {100 * cf:.1f} %",
        bad="warning",
    )
    checks.add(
        "wake",
        "Wake loss in a usual range",
        wake_loss < 0.20,
        f"{100 * wake_loss:.1f} %",
        bad="warning",
        value=wake_loss,
    )
    xy = layout(n, w.spacing_d * t.rotor_m)
    area = (
        (np.ptp(xy[:, 0]) + w.spacing_d * t.rotor_m)
        * (np.ptp(xy[:, 1]) + w.spacing_d * t.rotor_m)
        / 1e6
        * w.turbines
        / n
    )
    local = wake_field(
        xy,
        t.rotor_m,
        np.array([9.0]),
        lambda v: np.interp(v, SPEEDS, thrust_curve(w.turbine)),
        240,
        p.wake_model,
        0.025 if w.offshore else 0.04,
    )[:, 0]
    show = slice(0, 14 * 24)
    return StudyResult(
        engine=engine("genii-energy wind", f"{'Bastankhah-Gaussian' if p.wake_model == 'gaussian' else 'Jensen'} wakes over 36 directions, Weibull wind"),
        summary=f"{w.turbines} turbines of {t.rated_mw:g} MW yield {fmt(aep)} GWh a year, a capacity factor of {100 * cf:.1f} %. Wakes take {100 * wake_loss:.1f} % of the gross yield." + (f" The export limit of {fmt(w.export_limit_mw)} MW costs {100 * curtailed / (net + curtailed):.1f} % of the yield." if w.export_limit_mw else ""),
        kpis=[Kpi(key="aep_gwh", label="Energy in a year", value=aep, unit="GWh"), Kpi(key="capacity_factor", label="Capacity factor", value=100 * cf, unit="%"), Kpi(key="wake_loss_percent", label="Wake loss", value=100 * wake_loss, unit="%"), Kpi(key="turbines", label="Turbines", value=w.turbines), Kpi(key="area_km2", label="Area", value=area, unit="km²"), Kpi(key="curtailed_gwh", label="Curtailed at the export limit", value=curtailed * w.turbines * 8.76 * scale, unit="GWh")],
        charts=[
            Chart(key="output", title="Hourly output, first two weeks of the synthetic year", x_label="Time", x=[x.isoformat() for x in weather.index[show]], y_label="Output", y_unit="MW", traces=[Trace(key="p", label="Output", values=hourly[show].tolist(), style="area")]),
            Chart(key="monthly", title="Mean output by month", x_label="Month", x=["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], y_label="Output", y_unit="MW", traces=[Trace(key="p", label="Mean output", values=monthly.tolist(), style="bar")]),
            Chart(key="curve", title="Power curve of a turbine", x_label="Wind speed", x_unit="m/s", x=SPEEDS[:121].tolist(), y_label="Output", y_unit="MW", traces=[Trace(key="free", label="Free turbine", values=free[:121].tolist()), Trace(key="farm", label="Average in the farm", values=curve[:121].tolist())]),
            Chart(key="sectors", title="Wake loss by wind direction", x_label="Wind from", x_unit="deg", x=[30 * s for s in range(12)], y_label="Loss", y_unit="%", traces=[Trace(key="loss", label="Wake loss", values=sector_loss, style="bar")]),
        ],
        tables=[Table(key="sensitivity", title="Sensitivity", columns=cols(("case", "Case"), ("wake_loss_percent", "Wake loss", "%"), ("capacity_factor", "Capacity factor", "%")), rows=sens)],
        checks=checks.items, assumptions=[*assumptions, "Wind rose with a prevailing south-westerly, typical of Britain", "Hourly wind is synthetic, with the statistics given"],
        limitations=["Generic turbine and idealised layout. Site layout needs a measured wind climate, terrain and a blockage model"],
        data={"layout": {"xy_m": xy, "rotor_m": t.rotor_m, "hub_m": t.hub_m, "speed_ms": local, "free_ms": 9.0, "direction_deg": 240}, "hourly_mw": hourly},
    )  # fmt: skip


__all__ = ["farm_curve", "lull", "output_per_unit", "power_curve", "wake_field", "wind_farm"]
