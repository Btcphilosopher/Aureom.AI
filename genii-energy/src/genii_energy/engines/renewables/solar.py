"""Photovoltaic plants, on pvlib."""

from __future__ import annotations

import warnings

import numpy as np
import pandas as pd
import pvlib

from genii_energy.engines.renewables.weather import Weather, synthetic
from genii_energy.fields import P, Q
from genii_energy.model.components import SolarFarm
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

LINKE_TURBIDITY = 3.0


def irradiance(weather: Weather, lat: float, lon: float) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Solar position at the middle of each hour, and global, direct and diffuse irradiance under the synthetic cloud."""
    mid = weather.index + pd.Timedelta(minutes=30)
    pos = pvlib.solarposition.get_solarposition(mid, lat, lon)
    airmass = pvlib.atmosphere.get_absolute_airmass(pvlib.atmosphere.get_relative_airmass(pos.apparent_zenith))
    clear = pvlib.clearsky.ineichen(
        pos.apparent_zenith, airmass, LINKE_TURBIDITY, altitude=50, dni_extra=pvlib.irradiance.get_extra_radiation(mid)
    )
    ghi = clear["ghi"] * weather.clearness
    split = pvlib.irradiance.erbs(ghi, pos.zenith, mid)
    return pos, pd.DataFrame({"ghi": ghi, "dni": split["dni"].fillna(0), "dhi": split["dhi"].fillna(0)})


def output_per_unit(
    f: SolarFarm,
    weather: Weather,
    lat: float | None = None,
    lon: float | None = None,
    *,
    gcr: float = 0.45,
    age_years: float = 0.0,
    pos: pd.DataFrame | None = None,
    irr: pd.DataFrame | None = None,
    wind_ms: float = 3.0,
) -> dict[str, np.ndarray]:
    """Hourly AC output as a share of inverter capacity, with the losses on the way."""
    lat = lat if lat is not None else f.location.lat if f.location else 52.5
    lon = lon if lon is not None else f.location.lon if f.location else -1.5
    if pos is None or irr is None:
        pos, irr = irradiance(weather, lat, lon)
    if f.tracking:
        tr = pvlib.tracking.singleaxis(
            pos.apparent_zenith, pos.azimuth, axis_tilt=0, axis_azimuth=180, max_angle=60, backtrack=True, gcr=gcr
        )
        tilt, azimuth = tr["surface_tilt"].fillna(0), tr["surface_azimuth"].fillna(180)
        shaded = np.zeros(len(irr))
    else:
        tilt, azimuth = f.tilt_deg, f.azimuth_deg
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            shaded = pvlib.shading.shaded_fraction1d(
                pos.apparent_zenith,
                pos.azimuth,
                axis_azimuth=(f.azimuth_deg - 90) % 360,
                shaded_row_rotation=f.tilt_deg,
                collector_width=gcr,
                pitch=1.0,
            )
            shaded = np.nan_to_num(np.asarray(shaded, float))
        shaded = np.where(pos.apparent_zenith > 90, 0, np.clip(shaded, 0, 1))
    extra = pvlib.irradiance.get_extra_radiation(irr.index)
    poa = pvlib.irradiance.get_total_irradiance(
        tilt, azimuth, pos.apparent_zenith, pos.azimuth, irr.dni, irr.ghi, irr.dhi, dni_extra=extra, model="haydavies"
    ).fillna(0)
    aoi = pvlib.irradiance.aoi(tilt, azimuth, pos.apparent_zenith, pos.azimuth)
    iam = np.nan_to_num(pvlib.iam.physical(aoi))
    # A shaded string loses more than its shaded area.
    beam = poa.poa_direct.to_numpy() * iam * (1 - np.clip(1.5 * shaded, 0, 1))
    effective = beam + poa.poa_diffuse.to_numpy() * 0.95
    cell = pvlib.temperature.faiman(poa.poa_global, weather.temperature_c, wind_ms).to_numpy()
    ratio = f.p_dc_mw / f.p_ac_mw
    dc = (
        np.maximum(effective / 1000 * (1 + f.temperature_coefficient * (cell - 25)), 0)
        * ratio
        * (1 - f.system_loss)
        * (1 - f.degradation_per_year) ** age_years
    )
    # The inverter uses a fixed 0.8 % of its rating while it runs.
    ac_free = np.maximum(dc * f.inverter_efficiency - 0.008, 0)
    cap = min(1.0, (f.export_limit_mw or np.inf) / f.p_ac_mw)
    ac = np.minimum(ac_free, cap)
    return {
        "ac": ac,
        "clipped": ac_free - ac,
        "poa": poa.poa_global.to_numpy(),
        "ghi": irr.ghi.to_numpy(),
        "cell": cell,
        "shaded_loss": poa.poa_direct.to_numpy() * iam * np.clip(1.5 * shaded, 0, 1),
    }


class SolarInput(StudyInput):
    farm: str | None = P(None, "Solar farm in the model (the inputs below when empty)")
    p_ac_mw: float = Q(50.0, "MW", "Inverter capacity", gt=0, le=5000, primary=True)
    dc_ac_ratio: float = P(1.25, "DC to AC ratio", ge=0.8, le=2)
    latitude: float = Q(52.5, "deg", "Latitude", ge=-66, le=66, hints=("latitude",))
    longitude: float = Q(-1.5, "deg", "Longitude", ge=-180, le=180, hints=("longitude",))
    tilt_deg: float = Q(30.0, "deg", "Tilt", ge=0, le=90, hints=("tilt", "inclined"), primary=True)
    azimuth_deg: float = Q(180.0, "deg", "Azimuth from north", ge=0, le=360, hints=("azimuth", "facing"))
    tracking: bool = P(False, "Single-axis tracking", hints=("tracking", "tracker"))
    rooftop: bool = P(False, "On roofs: no spacing between rows and warmer modules", hints=("rooftop", "roof"))
    ground_cover: float = P(0.45, "Module area over ground area", gt=0.1, le=0.9, advanced=True)
    export_limit_mw: float | None = Q(None, "MW", "Export limit", gt=0, hints=("export", "limit", "connection"))
    seed: int = P(1, "Synthetic weather series", ge=0, advanced=True)


@study("renewables.solar_farm", "Solar farm design and yield", agent="renewables", input=SolarInput,
       patterns=(r"solar (farm|plant|park|array).*(yield|output|design|tilt|capacity factor)", r"(yield|design|output|tilt) .*(solar|pv)", r"rooftop (solar|pv)"), examples=("What does a 50 MW solar farm with 25 degree tilt yield?",))  # fmt: skip
def solar_farm(ctx: Context, p: SolarInput) -> StudyResult:
    """Energy yield of a photovoltaic plant from solar position, transposition, cell temperature, row shading, clipping and export limits, with tilt and orientation sensitivity."""
    if p.farm and ctx.system:
        f = ctx.system.get(p.farm, SolarFarm)
        lat, lon = (f.location.lat, f.location.lon) if f.location else (p.latitude, p.longitude)
    else:
        f = SolarFarm(
            id="s",
            name="Solar farm",
            bus="x",
            p_ac_mw=p.p_ac_mw,
            p_dc_mw=p.p_ac_mw * p.dc_ac_ratio,
            tilt_deg=p.tilt_deg,
            azimuth_deg=p.azimuth_deg,
            tracking=p.tracking,
            export_limit_mw=p.export_limit_mw,
        )
        lat, lon = p.latitude, p.longitude
    weather = synthetic(seed=p.seed, latitude=lat)
    pos, irr = irradiance(weather, lat, lon)
    gcr = 0.01 if p.rooftop else p.ground_cover
    kw = {"gcr": gcr, "pos": pos, "irr": irr, "wind_ms": 1.2 if p.rooftop else 3.0}
    out = output_per_unit(f, weather, lat, lon, **kw)
    ac = out["ac"] * f.p_ac_mw
    annual = ac.sum() / 1000
    cf = out["ac"].mean()
    dc_yield = annual * 1000 / f.p_dc_mw
    poa_year = out["poa"].sum() / 1000
    pr = dc_yield / poa_year
    clip = out["clipped"].sum() / (out["ac"].sum() + out["clipped"].sum())
    months = weather.index.month.to_numpy()
    monthly = [float(ac[months == m].sum() / 1000) for m in range(1, 13)]
    hours = weather.index.hour.to_numpy()
    day = lambda m: [float(ac[(months == m) & (hours == h)].mean()) for h in range(24)]  # noqa: E731
    tilts = []
    if not f.tracking:
        for tilt in (0, 10, 20, 30, 40, 50, 60, 90):
            o = output_per_unit(f.model_copy(update={"tilt_deg": float(tilt)}), weather, lat, lon, **kw)
            tilts.append(
                {
                    "case": f"Tilt {tilt}°",
                    "gwh": o["ac"].sum() * f.p_ac_mw / 1000,
                    "capacity_factor": 100 * o["ac"].mean(),
                }
            )
        for name, az in (("East", 90.0), ("West", 270.0)):
            o = output_per_unit(f.model_copy(update={"azimuth_deg": az}), weather, lat, lon, **kw)
            tilts.append(
                {
                    "case": f"Facing {name.lower()}",
                    "gwh": o["ac"].sum() * f.p_ac_mw / 1000,
                    "capacity_factor": 100 * o["ac"].mean(),
                }
            )
    old = output_per_unit(f, weather, lat, lon, age_years=25, **kw)["ac"].sum() * f.p_ac_mw / 1000
    tilts.append(
        {"case": "After 25 years of degradation", "gwh": old, "capacity_factor": 100 * old * 1000 / f.p_ac_mw / 8760}
    )
    area = f.p_dc_mw * 1e6 / 1000 / 0.21 / max(gcr, 0.3) / 1e4
    checks = Checks()
    checks.add(
        "pr", "Performance ratio in a usual range", 0.65 < pr < 0.92, f"{100 * pr:.0f} %", bad="warning", value=pr
    )
    checks.add(
        "night",
        "No output at night",
        float(ac[pos.apparent_elevation.to_numpy() < -1].sum()) < 1e-6,
        "Sun below the horizon",
    )
    names = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    return StudyResult(
        engine=engine("pvlib", "Ineichen clear sky, Erbs split, Hay-Davies transposition, Faiman cell temperature", "pvlib"),
        summary=f"The plant yields {fmt(annual)} GWh a year, {fmt(dc_yield)} kWh for each kW of modules and a capacity factor of {100 * cf:.1f} % on its AC rating. The performance ratio is {100 * pr:.0f} %; clipping and the export limit take {100 * clip:.1f} %.",
        kpis=[Kpi(key="aep_gwh", label="Energy in a year", value=annual, unit="GWh"), Kpi(key="capacity_factor", label="Capacity factor", value=100 * cf, unit="%"), Kpi(key="yield_kwh_per_kw", label="Yield", value=dc_yield, unit="kWh/kW"), Kpi(key="performance_ratio", label="Performance ratio", value=100 * pr, unit="%"), Kpi(key="clipped_percent", label="Clipped or curtailed", value=100 * clip, unit="%"), Kpi(key="area_ha", label="Module area" if p.rooftop else "Land", value=area, unit="ha")],
        charts=[
            Chart(key="monthly", title="Energy by month", x_label="Month", x=names, y_label="Energy", y_unit="GWh", traces=[Trace(key="e", label="Energy", values=monthly, style="bar")]),
            Chart(key="day", title="Average day", x_label="Hour (UTC)", x=list(range(24)), y_label="Output", y_unit="MW", traces=[Trace(key="jun", label="June", values=day(6)), Trace(key="mar", label="March", values=day(3)), Trace(key="dec", label="December", values=day(12))]),
        ],
        tables=[Table(key="sensitivity", title="Sensitivity", columns=cols(("case", "Case"), ("gwh", "Energy", "GWh"), ("capacity_factor", "Capacity factor", "%")), rows=tilts)],
        checks=checks.items, assumptions=["Cloud and temperature are synthetic, for a British climate", f"Linke turbidity {LINKE_TURBIDITY:g} for the clear sky", f"{100 * f.system_loss:.0f} % for soiling, mismatch and wiring", "Partial shading costs 1.5 times the shaded area"],
        limitations=["Use measured or satellite irradiance for an investment decision"], data={"hourly_mw": ac},
    )  # fmt: skip
