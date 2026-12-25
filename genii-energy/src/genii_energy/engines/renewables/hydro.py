"""Hydropower with a reservoir, and screening models of tidal, wave, geothermal, concentrated solar and biomass plants."""

from __future__ import annotations

import math
from typing import Literal

import numpy as np
from scipy.optimize import linprog
from scipy.sparse import coo_matrix

from genii_energy import catalogue as cat
from genii_energy.engines.renewables.weather import _ar1
from genii_energy.fields import P, Q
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
    low,
    study,
)

G = 9.80665


def hydro_power_mw(flow_m3s: float | np.ndarray, head_m: float, efficiency: float) -> float | np.ndarray:
    return 999.7 * G * flow_m3s * head_m * efficiency / 1e6


class HydroInput(StudyInput):
    head_m: float = Q(180.0, "m", "Gross head", gt=1, le=2000, hints=("head", "height"), primary=True)
    flow_m3s: float = Q(
        60.0, "m3/s", "Rated discharge", gt=0, le=20000, primary=True, hints=("discharge", "turbine", "rated")
    )
    inflow_m3s: float = Q(24.0, "m3/s", "Mean inflow", gt=0, le=20000, hints=("inflow", "river"))
    storage_million_m3: float = P(
        60.0, "Usable reservoir volume, million m³", ge=0, le=100000, hints=("reservoir", "volume")
    )
    efficiency: float = P(0.90, "Turbine and generator efficiency", gt=0.4, le=0.96)
    head_loss_percent: float = Q(4.0, "%", "Head loss in the waterway at rated flow", ge=0, le=30, hints=("loss",))
    minimum_flow_m3s: float = Q(
        3.0, "m3/s", "Compensation flow past the turbines", ge=0, hints=("compensation", "ecological", "minimum")
    )
    winter_share: float = P(0.45, "Strength of the winter peak in inflow", ge=0, le=0.95, advanced=True)
    seed: int = P(1, "Synthetic inflow series", ge=0, advanced=True)


@study("renewables.hydro", "Hydroelectric plant", agent="renewables", input=HydroInput,
       patterns=(r"hydro(electric|power)? (plant|scheme|station|power)", r"hydroelectric", r"reservoir"), examples=("Model a hydroelectric plant with 200 m of head and 50 m3/s discharge",))  # fmt: skip
def hydro(ctx: Context, p: HydroInput) -> StudyResult:
    """Output, reservoir level, spill and capacity factor over a year of daily inflows, with the release planned by linear programme to earn most from seasonal prices."""
    rng = np.random.default_rng(p.seed)
    d = np.arange(365)
    season = 1 + p.winter_share * np.cos(2 * np.pi * (d - 15) / 365)
    noise = np.exp(0.6 * _ar1(rng, 365, 0.85) - 0.18)
    inflow = p.inflow_m3s * season * noise
    inflow *= p.inflow_m3s / inflow.mean()
    usable = np.maximum(inflow - p.minimum_flow_m3s, 0)
    net_head = p.head_m * (1 - p.head_loss_percent / 100)
    price = 70 * (1 + 0.18 * np.cos(2 * np.pi * (d - 20) / 365))
    day = 86400 / 1e6  # m3/s to million m3 a day
    n, vmax = 365, p.storage_million_m3
    # Release, spill, volume; the volume returns to its start.
    c = np.concatenate([-price, np.full(n, 1e-3), np.zeros(n)])
    rows, colsx, vals = [], [], []
    for t in range(n):
        for col, v in ((t, day), (n + t, day), (2 * n + t, 1.0), (2 * n + (t - 1) % n, -1.0)):
            rows.append(t)
            colsx.append(col)
            vals.append(v)
    a = coo_matrix((vals, (rows, colsx)), shape=(n, 3 * n)).tocsr()
    r = linprog(
        c, A_eq=a, b_eq=usable * day, bounds=[(0, p.flow_m3s)] * n + [(0, None)] * n + [(0, vmax)] * n, method="highs"
    )
    eng = engine("HiGHS", "Linear programme for the release, daily steps", "highspy")
    if r.status != 0:
        return StudyResult(status="infeasible", engine=eng, summary=f"The release plan has no solution: {r.message}")
    release, spill, volume = r.x[:n], r.x[n : 2 * n], r.x[2 * n :]
    # Friction falls with the square of the flow.
    head = p.head_m * (1 - p.head_loss_percent / 100 * (release / p.flow_m3s) ** 2)
    power = hydro_power_mw(release, 1.0, p.efficiency) * head
    rated = float(hydro_power_mw(p.flow_m3s, net_head, p.efficiency))
    energy = power.sum() * 24 / 1000
    balance = float(np.abs(volume - np.roll(volume, 1) - (usable - release - spill) * day).max())
    checks = Checks()
    checks.add(
        "water", "Water is conserved", balance < 1e-6 * max(1, vmax), f"Largest daily error {balance:.1e} million m³"
    )
    checks.add(
        "spill",
        "Little water is spilled",
        spill.sum() < 0.1 * usable.sum(),
        f"{100 * spill.sum() / usable.sum():.1f} % of the usable inflow",
        bad="warning",
    )
    volume_hours = vmax * 1e6 / (p.flow_m3s * 3600)
    return StudyResult(
        engine=eng, summary=f"The plant is rated at {fmt(rated)} MW and yields {fmt(energy)} GWh a year, a capacity factor of {100 * energy * 1000 / rated / 8760:.0f} %. The reservoir holds {fmt(volume_hours / 24)} days at full output and {100 * spill.sum() / usable.sum():.1f} % of the usable inflow is spilled.",
        kpis=[Kpi(key="p_mw", label="Rated output", value=rated, unit="MW"), Kpi(key="aep_gwh", label="Energy in a year", value=energy, unit="GWh"), Kpi(key="capacity_factor", label="Capacity factor", value=100 * energy * 1000 / rated / 8760, unit="%"), Kpi(key="storage_gwh", label="Energy in a full reservoir", value=volume_hours * rated / 1000, unit="GWh"), Kpi(key="spill_percent", label="Water spilled", value=100 * spill.sum() / usable.sum(), unit="%")],
        charts=[
            Chart(key="flow", title="Inflow and release", x_label="Day of the year", x=d.tolist(), y_label="Flow", y_unit="m³/s", traces=[Trace(key="inflow", label="Inflow", values=inflow.tolist()), Trace(key="release", label="Through the turbines", values=release.tolist()), Trace(key="spill", label="Spilled", values=spill.tolist())]),
            Chart(key="volume", title="Reservoir", x_label="Day of the year", x=d.tolist(), y_label="Usable volume", y_unit="million m³", traces=[Trace(key="v", label="Volume", values=volume.tolist(), style="area")], limits=[{"value": vmax, "label": "Full"}]),
            Chart(key="power", title="Output", x_label="Day of the year", x=d.tolist(), y_label="Output", y_unit="MW", traces=[Trace(key="p", label="Output", values=power.tolist(), style="area")]),
        ],
        checks=checks.items, assumptions=["Synthetic daily inflow with a winter peak", "Prices are 18 % higher in winter and lower in summer", "The plan knows the inflow in advance, which gives an upper bound"], limitations=["Constant gross head: the level of the reservoir does not change it"], data={"rated_mw": rated},
    )  # fmt: skip


class OtherInput(StudyInput):
    technology: Literal["tidal", "wave", "geothermal", "csp", "biomass", "waste_to_energy"] = P("tidal", "Technology")
    p_max_mw: float = Q(50.0, "MW", "Installed capacity", gt=0, le=5000, primary=True)
    current_ms: float = Q(2.8, "m/s", "Tidal: peak spring current", gt=0.5, le=6, hints=("current", "tidal", "stream"))
    wave_height_m: float = Q(2.6, "m", "Wave: mean significant wave height", gt=0.3, le=8, hints=("height", "wave"))
    wave_period_s: float = Q(9.0, "s", "Wave: energy period", gt=3, le=18, hints=("period",))
    reservoir_c: float = Q(
        170.0,
        "degC",
        "Geothermal: reservoir temperature",
        gt=70,
        le=400,
        hints=("reservoir", "temperature"),
        primary=True,
    )
    brine_kg_s: float = Q(80.0, "kg/s", "Geothermal: flow of one well", gt=5, le=400, hints=("well", "brine"))
    dni_kwh_m2_year: float = P(
        2000.0, "Concentrated solar: direct irradiation, kWh/m² a year", gt=300, le=3200, hints=("irradiation", "dni")
    )
    storage_h: float = Q(8.0, "h", "Concentrated solar: thermal storage", ge=0, le=20, hints=("storage",))


@study("renewables.other", "Tidal, wave, geothermal, concentrated solar and biomass", agent="renewables", input=OtherInput,
       patterns=(r"\btidal\b", r"\bwave (energy|power|farm)", r"geothermal", r"concentrated solar|\bcsp\b", r"biomass (plant|power)", r"waste[- ]to[- ]energy"), examples=("Model a 100 MW tidal stream array with 3 m/s currents",))  # fmt: skip
def other(ctx: Context, p: OtherInput) -> StudyResult:
    """Screening models from physical first principles: resource, number of devices, output and capacity factor."""
    t = cat.GENERATION[p.technology]
    size = p.p_max_mw
    rows: list[dict] = []
    charts: list[Chart] = []
    notes: list[str] = []
    checks = Checks()
    if p.technology == "tidal":
        h = np.arange(0, 24 * 29.53, 0.25)
        spring = 1 + 0.30 * np.cos(2 * np.pi * h / (14.765 * 24))
        v = p.current_ms / 1.30 * spring * np.abs(np.sin(2 * np.pi * h / 12.42))
        d, cp, rated_v = 20.0, 0.41, 0.75 * p.current_ms
        area = math.pi * d**2 / 4
        rated = 0.5 * 1025 * area * cp * rated_v**3 / 1e6
        out = np.where(v < 0.7, 0, np.minimum(0.5 * 1025 * area * cp * v**3 / 1e6, rated)) / rated
        cf = out.mean() * t.availability
        n = math.ceil(size / rated)
        rows += [
            {"item": "Turbines of 20 m", "value": n, "unit": ""},
            {"item": "Rating of one turbine", "value": rated, "unit": "MW"},
            {"item": "Rated current", "value": rated_v, "unit": "m/s"},
            {"item": "Mean power density", "value": 0.5 * 1025 * float((v**3).mean()) / 1000, "unit": "kW/m²"},
        ]
        charts.append(
            Chart(
                key="output",
                title="Output over a spring-neap cycle",
                x_label="Day",
                x=(h[::4][:360] / 24).tolist(),
                y_label="Output",
                y_unit="MW",
                traces=[Trace(key="p", label="Output", values=(out[::4][:360] * size).tolist(), style="area")],
            )
        )
        checks.add("betz", "Power coefficient below the Betz limit", cp < 0.593, f"{cp}")
        notes.append("Currents follow the principal lunar tide with a 30 % spring-neap range")
    elif p.technology == "wave":
        flux = 1025 * G**2 * p.wave_height_m**2 * p.wave_period_s / (64 * math.pi) / 1000
        capture, width = 0.22, 20.0
        rng = np.random.default_rng(1)
        hs = p.wave_height_m * np.exp(0.45 * _ar1(rng, 8760, 0.985) - 0.10)
        te = p.wave_period_s * (hs / p.wave_height_m) ** 0.35
        kw = 1025 * G**2 * hs**2 * te / (64 * math.pi) / 1000 * capture * width
        rated = 2.6 * float(np.median(kw)) / 1000
        out = np.minimum(kw / 1000 / rated, 1) * (hs < 8)
        cf = out.mean() * t.availability
        n = math.ceil(size / rated)
        rows += [
            {"item": "Wave power", "value": flux, "unit": "kW/m"},
            {"item": "Devices of 20 m", "value": n, "unit": ""},
            {"item": "Rating of one device", "value": rated, "unit": "MW"},
            {"item": "Capture width", "value": 100 * capture, "unit": "%"},
        ]
        charts.append(
            Chart(
                key="output",
                title="Output over 30 days",
                x_label="Day",
                x=(np.arange(0, 720, 3) / 24).tolist(),
                y_label="Output",
                y_unit="MW",
                traces=[Trace(key="p", label="Output", values=(out[:720:3] * size).tolist(), style="area")],
            )
        )
        notes.append("Deep water; capture width of 22 %, typical of present devices")
    elif p.technology == "geothermal":
        from CoolProp.CoolProp import PropsSI

        t0, tr, reject = 283.15, p.reservoir_c + 273.15, 343.15
        ps = PropsSI("P", "T", tr, "Q", 0, "Water") * 1.1
        h1, s1 = PropsSI("H", "T", tr, "P", ps, "Water"), PropsSI("S", "T", tr, "P", ps, "Water")
        h2, h0, s0 = (
            PropsSI("H", "T", reject, "P", ps, "Water"),
            PropsSI("H", "T", t0, "P", ps, "Water"),
            PropsSI("S", "T", t0, "P", ps, "Water"),
        )
        exergy = (h1 - h0 - t0 * (s1 - s0)) / 1000
        net = 0.42 * exergy * p.brine_kg_s / 1000 * 0.85
        heat = p.brine_kg_s * (h1 - h2) / 1e6
        wells = math.ceil(size / net)
        cf = t.capacity_factor
        carnot = 1 - t0 / tr
        rows += [
            {"item": "Output of one production well", "value": net, "unit": "MW"},
            {"item": "Production wells", "value": wells, "unit": ""},
            {"item": "Heat taken from one well", "value": heat, "unit": "MW"},
            {"item": "Conversion efficiency", "value": 100 * net / heat, "unit": "%"},
            {"item": "Carnot efficiency", "value": 100 * carnot, "unit": "%"},
        ]
        checks.add(
            "carnot",
            "Efficiency below Carnot",
            net / heat < carnot,
            f"{100 * net / heat:.1f} % against {100 * carnot:.1f} %",
        )
        notes.append("Binary plant at 42 % exergy efficiency, 15 % for pumps and cooling")
    elif p.technology == "csp":
        optical, receiver, cycle = 0.52, 0.85, t.efficiency
        hours_full = p.dni_kwh_m2_year * optical * receiver * cycle
        multiple = 1.2 + 0.14 * p.storage_h
        # Mirror area that gives the chosen solar multiple at 850 W/m2.
        aperture = multiple * size * 1000 / cycle / (0.85 * optical * receiver)
        use = max(0.6, 0.97 - 0.02 * max(0, multiple - 1.2 - 0.14 * p.storage_h) * 10)
        energy = aperture * hours_full * use / 1e6
        cf = min(energy * 1000 / size / 8760, 0.8) * t.availability
        rows += [
            {"item": "Mirror area", "value": aperture / 1e6, "unit": "km²"},
            {"item": "Solar multiple", "value": multiple, "unit": ""},
            {"item": "Thermal storage", "value": p.storage_h * size / cycle, "unit": "MWh thermal"},
        ]
        checks.add(
            "resource",
            "Enough direct sun",
            p.dni_kwh_m2_year >= 1700,
            f"{p.dni_kwh_m2_year:g} kWh/m² a year. Concentrated solar is rarely economic below about 1,800",
            bad="warning",
        )
        notes.append("Britain receives about 900 kWh/m² a year of direct irradiation, too little for this technology")
    else:
        fuel = cat.FUELS[t.fuel]
        cf = t.capacity_factor
        fuel_mwh = size * cf * 8760 / t.efficiency
        heat_value = 4.8 if p.technology == "biomass" else 2.8
        rows += [
            {"item": "Fuel energy in a year", "value": fuel_mwh / 1000, "unit": "GWh"},
            {"item": "Fuel mass in a year", "value": fuel_mwh / heat_value / 1000, "unit": "kt"},
            {"item": "Electrical efficiency", "value": 100 * t.efficiency, "unit": "%"},
        ]
        if fuel.emission_t_per_mwh:
            rows.append(
                {"item": "Fossil CO2 in a year", "value": fuel_mwh * fuel.emission_t_per_mwh / 1000, "unit": "ktCO2e"}
            )
        else:
            rows.append(
                {
                    "item": "Biogenic CO2 in a year, outside the scopes",
                    "value": fuel_mwh * cat.EMISSION_FACTORS["biomass_biogenic"].value / 1000,
                    "unit": "ktCO2",
                }
            )
        notes.append(f"Heating value of {heat_value} MWh/t")
    energy = size * cf * 8.76
    rows.insert(0, {"item": "Energy in a year", "value": energy, "unit": "GWh"})
    return StudyResult(
        title=f"{t.label} plant", engine=engine("genii-energy screening", f"{t.label}: physical screening model"), summary=f"{fmt(size)} MW of {low(t.label)} yields {fmt(energy)} GWh a year at a capacity factor of {100 * cf:.0f} %.",
        kpis=[Kpi(key="aep_gwh", label="Energy in a year", value=energy, unit="GWh"), Kpi(key="capacity_factor", label="Capacity factor", value=100 * cf, unit="%")],
        tables=[Table(key="values", title="Main values", columns=cols(("item", "Quantity"), ("value", "Value"), ("unit", "Unit")), rows=rows)], charts=charts, checks=checks.items, assumptions=notes, limitations=["A screening model for early comparison. A project needs a measured resource"],
    )  # fmt: skip
