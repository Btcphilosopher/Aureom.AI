"""Line parameters from geometry, power transfer over a corridor, and HVDC."""

from __future__ import annotations

import cmath
import math
from dataclasses import dataclass
from typing import Literal

import numpy as np
from scipy.optimize import brentq

from genii_energy import catalogue as cat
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
    study,
)

EPS0 = 8.8541878128e-12


@dataclass
class TwoPort:
    a: complex
    b: complex
    c: complex
    surge_impedance: float
    sil_mw: float


def two_port(r: float, x: float, c_nf: float, km: float, v_kv: float, circuits: int = 1, f_hz: float = 50.0) -> TwoPort:
    """Exact long-line constants for `circuits` in parallel. Impedance in ohm, admittance in siemens."""
    z = complex(r, x) / circuits
    y = 1j * 2 * math.pi * f_hz * c_nf * 1e-9 * circuits
    if c_nf <= 0:
        return TwoPort(1, z * km, 0, math.inf, 0)
    g = cmath.sqrt(z * y)
    zc = cmath.sqrt(z / y)
    zs = math.sqrt(z.imag / y.imag)
    return TwoPort(cmath.cosh(g * km), zc * cmath.sinh(g * km), cmath.sinh(g * km) / zc, zs, v_kv**2 / zs)


@dataclass
class Transfer:
    feasible: bool
    v_receiving_pu: float = math.nan
    p_sending_mw: float = math.nan
    q_sending_mvar: float = math.nan
    loss_mw: float = math.nan
    i_max_ka: float = math.nan
    angle_deg: float = math.nan


def transfer(tp: TwoPort, p_mw: float, power_factor: float, v_kv: float, v_send_pu: float = 1.0) -> Transfer:
    """Deliver `p_mw` at the far end with the sending voltage held. The upper of the two solutions is taken."""
    q = p_mw * math.sqrt(1 / power_factor**2 - 1)
    s = complex(p_mw, q)
    vs = v_send_pu * v_kv

    def sending(vr: float) -> tuple[complex, complex]:
        ir = (s / (math.sqrt(3) * vr)).conjugate()
        return tp.a * vr + math.sqrt(3) * tp.b * ir, tp.c * vr / math.sqrt(3) + (tp.a * ir)

    f = lambda vr: abs(sending(vr)[0]) - vs  # noqa: E731
    grid = np.linspace(1.6 * vs, 0.2 * vs, 400)
    values = [f(v) for v in grid]
    k = next((i for i in range(len(grid) - 1) if values[i] > 0 >= values[i + 1]), None)
    if k is None:
        return Transfer(False)
    vr = brentq(f, grid[k + 1], grid[k], xtol=1e-10)
    v1, i1 = sending(vr)
    s1 = math.sqrt(3) * v1 * i1.conjugate()
    return Transfer(
        True,
        vr / v_kv,
        s1.real,
        s1.imag,
        s1.real - p_mw,
        max(abs(i1), abs(s) / (math.sqrt(3) * vr)),
        math.degrees(cmath.phase(v1)),
    )


def limit_of_transfer(
    tp: TwoPort, power_factor: float, v_kv: float, v_min_pu: float, rating_ka: float
) -> tuple[float, str]:
    """Largest delivered power within the thermal rating and the lowest voltage, and which one binds."""
    lo, hi, why = 0.0, 3 * v_kv**2 / abs(tp.b), "no solution"
    for _ in range(50):
        mid = (lo + hi) / 2
        t = transfer(tp, mid, power_factor, v_kv)
        reason = (
            "voltage collapse"
            if not t.feasible
            else "thermal rating"
            if t.i_max_ka > rating_ka
            else "voltage drop"
            if t.v_receiving_pu < v_min_pu
            else None
        )
        if reason:
            hi, why = mid, reason
        else:
            lo = mid
        if hi - lo < 0.01:
            break
    return lo, why


class CorridorInput(StudyInput):
    p_mw: float = Q(500.0, "MW", "Power delivered", gt=0, le=20000, primary=True)
    v_kv: float = Q(400.0, "kV", "Voltage", ge=0.4, le=1200, primary=True)
    length_km: float = Q(100.0, "km", "Length", gt=0, le=3000, primary=True)
    construction: Literal["overhead", "cable"] = P("overhead", "Construction")
    line_type: str | None = P(None, "Conductor from the catalogue (chosen by voltage and current when empty)")
    circuits: int | None = P(
        None, "Circuits (enough for the current when empty)", ge=1, le=12, hints=("circuit", "circuits")
    )
    power_factor: float = P(0.98, "Power factor at the far end", gt=0.5, le=1)
    load_factor: float = P(0.6, "Load factor over the year", gt=0, le=1, advanced=True)
    v_min_pu: float = Q(0.95, "pu", "Lowest voltage at the far end", gt=0.5, lt=1.1, advanced=True)


@study("transmission.corridor", "Transmission losses and capability of a corridor", agent="transmission", input=CorridorInput,
       patterns=(r"transmission loss(es)?", r"(line|cable) loss(es)?", r"loss(es)? (for|of|when|over)\b.*\b(mw|gw)", r"voltage drop", r"(size|rate|design)\b.*\b(line|cable|circuit)\b", r"transmit \d", r"transfer (capacity|limit|capability) of a"), examples=("Calculate the transmission losses for 500 MW of electricity", "Voltage drop on a 40 km 132 kV line carrying 80 MW"))  # fmt: skip
def corridor(ctx: Context, p: CorridorInput) -> StudyResult:
    """Losses, voltage drop, loading, reactive power and transfer limit of an AC line or cable, from the exact long-line equations."""
    assumptions = []
    i_needed = p.p_mw / p.power_factor / (math.sqrt(3) * p.v_kv)
    if p.line_type:
        t = cat.LINE_TYPES.get(p.line_type)
        if t is None:
            from genii_energy.studies.core import StudyError

            raise StudyError(f"There is no conductor '{p.line_type}' in the catalogue")
    else:
        t = cat.line_type_for(p.v_kv, p.construction, i_needed / (p.circuits or 1))
        assumptions.append(f"Conductor: {t.label}. {t.source}")
    circuits = p.circuits or max(1, math.ceil(i_needed / (0.9 * t.max_i_ka)))
    if p.circuits is None:
        assumptions.append(f"{circuits} circuit{'s' if circuits > 1 else ''}, enough to stay below 90 % of the rating")
    if abs(t.v_kv - p.v_kv) > 0.05 * p.v_kv:
        assumptions.append(
            f"The catalogue has no {p.construction} conductor for {p.v_kv:g} kV; electrical data of the {t.v_kv:g} kV type is used"
        )
    for name in ("length_km", "v_kv"):
        if name not in p.model_fields_set:
            assumptions.append(
                f"{'Length' if name == 'length_km' else 'Voltage'} not given: {getattr(p, name):g} {'km' if name == 'length_km' else 'kV'}"
            )
    tp = two_port(t.r_ohm_per_km, t.x_ohm_per_km, t.c_nf_per_km, p.length_km, p.v_kv, circuits)
    r = transfer(tp, p.p_mw, p.power_factor, p.v_kv)
    eng = engine("genii-energy lines", "Exact long-line equations")
    rating = t.max_i_ka * circuits
    limit, why = limit_of_transfer(tp, p.power_factor, p.v_kv, p.v_min_pu, rating)
    if not r.feasible:
        return StudyResult(
            status="infeasible",
            engine=eng,
            summary=f"{fmt(p.p_mw)} MW cannot be delivered over {fmt(p.length_km)} km at {p.v_kv:g} kV with {circuits} circuit{'s' if circuits > 1 else ''}. The limit is {fmt(limit)} MW, set by {why}.",
            kpis=[Kpi(key="limit_mw", label="Transfer limit", value=limit, unit="MW")],
            assumptions=assumptions,
        )
    loading = 100 * r.i_max_ka / rating
    # Losses vary with the square of the current; the loss factor follows the load factor.
    loss_factor = 0.2 * p.load_factor + 0.8 * p.load_factor**2
    annual = r.loss_mw * loss_factor * 8760
    no_load = transfer(tp, 1e-6, 1.0, p.v_kv)
    checks = Checks()
    checks.limit("thermal", "Current within the rating", loading, 100, "%", warn=90)
    checks.add(
        "voltage",
        "Voltage at the far end",
        r.v_receiving_pu >= p.v_min_pu,
        f"{r.v_receiving_pu:.3f} pu against at least {p.v_min_pu:g} pu",
    )
    checks.add(
        "light_load",
        "Voltage with no load",
        no_load.v_receiving_pu <= 1.1,
        f"{no_load.v_receiving_pu:.3f} pu with the far end open",
        bad="warning",
    )
    # Independent estimate: 3 I^2 R with the mean of the end currents.
    i_r = p.p_mw / p.power_factor / (math.sqrt(3) * r.v_receiving_pu * p.v_kv)
    i_s = math.hypot(r.p_sending_mw, r.q_sending_mvar) / (math.sqrt(3) * p.v_kv)
    estimate = 3 * (i_r**2 + i_s**2) / 2 * t.r_ohm_per_km * p.length_km / circuits
    checks.add(
        "estimate",
        "Losses agree with 3I²R",
        abs(estimate - r.loss_mw) < 0.15 * r.loss_mw + 0.05,
        f"{fmt(estimate)} MW from the end currents against {fmt(r.loss_mw)} MW",
        bad="warning",
    )
    powers = np.linspace(0.02, 1.1, 40) * max(limit, p.p_mw)
    curve = [transfer(tp, float(x), p.power_factor, p.v_kv) for x in powers]
    lengths = np.linspace(0.05, 2, 30) * p.length_km
    by_length = [
        transfer(
            two_port(t.r_ohm_per_km, t.x_ohm_per_km, t.c_nf_per_km, float(km), p.v_kv, circuits),
            p.p_mw,
            p.power_factor,
            p.v_kv,
        )
        for km in lengths
    ]
    alternatives = []
    for v in (33, 66, 132, 275, 400):
        if v < 0.2 * p.v_kv and v != p.v_kv:
            continue
        tt = cat.line_type_for(v, p.construction, i_needed * p.v_kv / v)
        if abs(tt.v_kv - v) > 0.05 * v:
            continue
        n = max(1, math.ceil(i_needed * p.v_kv / v / (0.9 * tt.max_i_ka)))
        if n > 8:
            continue
        x = transfer(
            two_port(tt.r_ohm_per_km, tt.x_ohm_per_km, tt.c_nf_per_km, p.length_km, v, n), p.p_mw, p.power_factor, v
        )
        alternatives.append(
            {
                "v_kv": v,
                "circuits": n,
                "type": tt.label,
                "loss_mw": x.loss_mw if x.feasible else None,
                "loss_percent": 100 * x.loss_mw / p.p_mw if x.feasible else None,
                "v_pu": x.v_receiving_pu if x.feasible else None,
                "capex_m": n * tt.capex_gbp_per_km * p.length_km / 1e6,
            }
        )
    return StudyResult(
        engine=eng,
        summary=f"Delivering {fmt(p.p_mw)} MW over {fmt(p.length_km)} km at {p.v_kv:g} kV loses {fmt(r.loss_mw)} MW, {100 * r.loss_mw / p.p_mw:.2f} % of the power delivered. The voltage at the far end is {r.v_receiving_pu:.3f} pu and the conductors are at {loading:.0f} % of their rating. The corridor can deliver up to {fmt(limit)} MW, limited by {why}.",
        kpis=[Kpi(key="loss_mw", label="Losses", value=r.loss_mw, unit="MW"), Kpi(key="loss_percent", label="Losses, share of delivery", value=100 * r.loss_mw / p.p_mw, unit="%"), Kpi(key="v_pu", label="Voltage at the far end", value=r.v_receiving_pu, unit="pu"), Kpi(key="loading_percent", label="Loading", value=loading, unit="%", tone="critical" if loading > 100 else "neutral"), Kpi(key="limit_mw", label="Transfer limit", value=limit, unit="MW", note=why), Kpi(key="energy_gwh", label="Losses in a year", value=annual / 1000, unit="GWh", note=f"Load factor {p.load_factor:g}")],
        tables=[
            Table(key="result", title="Operating values", columns=cols(("item", "Quantity"), ("value", "Value"), ("unit", "Unit")), rows=[
                {"item": "Sending active power", "value": r.p_sending_mw, "unit": "MW"}, {"item": "Sending reactive power", "value": r.q_sending_mvar, "unit": "Mvar"}, {"item": "Highest current", "value": r.i_max_ka, "unit": "kA"}, {"item": "Angle across the line", "value": r.angle_deg, "unit": "deg"},
                {"item": "Series resistance", "value": t.r_ohm_per_km * p.length_km / circuits, "unit": "ohm"}, {"item": "Series reactance", "value": t.x_ohm_per_km * p.length_km / circuits, "unit": "ohm"}, {"item": "Surge impedance load", "value": tp.sil_mw, "unit": "MW"}, {"item": "Charging at no load", "value": abs(no_load.q_sending_mvar), "unit": "Mvar"}, {"item": "Circuits", "value": circuits, "unit": ""}]),
            Table(key="voltages", title="Same delivery at other voltages", columns=cols(("v_kv", "Voltage", "kV"), ("circuits", "Circuits"), ("type", "Conductor"), ("loss_mw", "Loss", "MW"), ("loss_percent", "Loss", "%"), ("v_pu", "Far-end voltage", "pu"), ("capex_m", "Build cost", "£m")), rows=alternatives, note="Costs are illustrative planning assumptions"),
        ],
        charts=[
            Chart(key="losses", title="Losses against power", x_label="Power delivered", x_unit="MW", x=powers.tolist(), y_label="Losses", y_unit="MW", traces=[Trace(key="loss", label="Losses", values=[c.loss_mw if c.feasible else None for c in curve])]),
            Chart(key="voltage", title="Far-end voltage against length", x_label="Length", x_unit="km", x=lengths.tolist(), y_label="Voltage", y_unit="pu", traces=[Trace(key="v", label="Voltage", values=[c.v_receiving_pu if c.feasible else None for c in by_length])], limits=[{"value": p.v_min_pu, "label": "Lowest permitted"}]),
        ],
        checks=checks.items, assumptions=[*assumptions, "Sending voltage held at 1.0 pu", "Yearly losses use a loss factor of 0.2 LF + 0.8 LF²"], limitations=["Balanced line without series or shunt compensation. Corona, sheath and dielectric losses are not included"],
    )  # fmt: skip


class GeometryInput(StudyInput):
    v_kv: float = Q(400.0, "kV", "Voltage", gt=0, primary=True)
    phase_spacing_m: float = Q(
        10.0, "m", "Mean distance between phases (GMD)", gt=0.1, hints=("spacing", "gmd", "phases"), primary=True
    )
    conductor_diameter_mm: float = Q(
        28.6, "mm", "Conductor diameter", gt=2, le=80, primary=True, hints=("diameter", "conductor")
    )
    r_dc20_ohm_per_km: float = Q(0.0674, "ohm/km", "DC resistance at 20 °C", gt=0, primary=True)
    subconductors: int = P(4, "Conductors in the bundle", ge=1, le=8, hints=("bundle",))
    bundle_spacing_m: float = Q(0.5, "m", "Bundle spacing", gt=0.05, le=1, hints=("bundle",))
    temperature_c: float = Q(75.0, "degC", "Conductor temperature", ge=-20, le=200, primary=True)
    current_per_conductor_a: float = Q(800.0, "A", "Rating of one conductor", gt=0, primary=True)


@study("transmission.line_parameters", "Line parameters from geometry", agent="transmission", input=GeometryInput,
       patterns=(r"line (impedance|parameters|constants)", r"surge impedance", r"bundle"), examples=("Calculate the impedance of a 400 kV line with a quad bundle",))  # fmt: skip
def line_parameters(ctx: Context, p: GeometryInput) -> StudyResult:
    """Positive-sequence resistance, reactance and capacitance of a transposed overhead line from conductor data, bundle and spacing."""
    r_cond = p.conductor_diameter_mm / 2000
    n, d = p.subconductors, p.bundle_spacing_m
    # Mean distance in a regular polygon bundle: (n r A^(n-1))^(1/n), with A the circle's radius.
    big = d / (2 * math.sin(math.pi / n)) if n > 1 else 0.0
    gmr = r_cond * math.exp(-0.25)
    gmr_l = (n * gmr * big ** (n - 1)) ** (1 / n) if n > 1 else gmr
    gmr_c = (n * r_cond * big ** (n - 1)) ** (1 / n) if n > 1 else r_cond
    x = 2 * math.pi * 50 * 2e-7 * math.log(p.phase_spacing_m / gmr_l) * 1000
    c = 2 * math.pi * EPS0 / math.log(p.phase_spacing_m / gmr_c) * 1e12
    r = p.r_dc20_ohm_per_km * (1 + 0.00403 * (p.temperature_c - 20)) / n
    zs = math.sqrt(x / (2 * math.pi * 50 * c * 1e-9))
    rating = math.sqrt(3) * p.v_kv * n * p.current_per_conductor_a / 1000
    checks = Checks()
    speed = 1 / math.sqrt(x / (2 * math.pi * 50) / 1000 * c * 1e-12)
    checks.add(
        "speed",
        "Waves travel slightly slower than light",
        0.9 < speed / 299792458 < 1.0,
        f"{speed / 299792458:.3f} of the speed of light",
    )
    rows = [
        {"item": "Resistance", "value": r, "unit": "ohm/km"},
        {"item": "Reactance", "value": x, "unit": "ohm/km"},
        {"item": "Capacitance", "value": c, "unit": "nF/km"},
        {"item": "Surge impedance", "value": zs, "unit": "ohm"},
        {"item": "Surge impedance load", "value": p.v_kv**2 / zs, "unit": "MW"},
        {"item": "Thermal rating", "value": rating, "unit": "MVA"},
        {"item": "Bundle GMR", "value": gmr_l * 1000, "unit": "mm"},
    ]
    return StudyResult(
        engine=engine("genii-energy lines", "GMD and GMR of a transposed line"), summary=f"The line has {r:.4f} ohm/km of resistance, {x:.3f} ohm/km of reactance and {c:.1f} nF/km of capacitance. Its surge impedance load is {fmt(p.v_kv**2 / zs)} MW and its thermal rating {fmt(rating)} MVA.",
        kpis=[Kpi(key="r", label="Resistance", value=r, unit="ohm/km"), Kpi(key="x", label="Reactance", value=x, unit="ohm/km"), Kpi(key="c", label="Capacitance", value=c, unit="nF/km"), Kpi(key="sil_mw", label="Surge impedance load", value=p.v_kv**2 / zs, unit="MW")],
        tables=[Table(key="parameters", title="Parameters per circuit", columns=cols(("item", "Quantity"), ("value", "Value"), ("unit", "Unit")), rows=rows)],
        checks=checks.items, assumptions=["Fully transposed line, solid round conductors", "Aluminium temperature coefficient 0.00403 per degree"], limitations=["Skin effect and the influence of the ground on capacitance are left out"],
    )  # fmt: skip


class HvdcInput(StudyInput):
    p_mw: float = Q(1000.0, "MW", "Power delivered", gt=0, le=12000, primary=True)
    length_km: float = Q(250.0, "km", "Length", gt=0, le=5000, primary=True)
    construction: Literal["overhead", "cable"] = P("cable", "Construction")
    v_dc_kv: float = Q(525.0, "kV", "DC voltage, pole to ground", gt=50, le=1100, primary=True)
    v_ac_kv: float = Q(400.0, "kV", "Voltage of the AC alternative", gt=50, le=1200, hints=("ac",))
    converter: Literal["vsc", "lcc"] = P("vsc", "Converter")
    r_ohm_per_km: float = Q(0.0072, "ohm/km", "Resistance of one pole", gt=0)
    dc_cost_m_per_km: float | None = P(
        None, "HVDC route cost, £m per km (2.0 for cable, 0.9 overhead when empty)", gt=0, advanced=True
    )
    ac_cost_m_per_km: float | None = P(
        None, "AC route cost of one circuit, £m per km (3.3 for cable, 1.5 overhead when empty)", gt=0, advanced=True
    )


@study("transmission.hvdc", "HVDC compared with AC", agent="transmission", input=HvdcInput,
       patterns=(r"\bhvdc\b", r"\bhvac\b", r"\bdc (link|cable|line|transmission)", r"interconnector (loss|design)"), examples=("Compare HVDC and AC for 1 GW over 250 km of subsea cable",))  # fmt: skip
def hvdc(ctx: Context, p: HvdcInput) -> StudyResult:
    """Losses, charging and cost of an HVDC bipole against an AC line or cable, over a range of distance."""
    station = {"vsc": 0.9, "lcc": 0.7}[p.converter]
    ac_type = cat.line_type_for(p.v_ac_kv, p.construction)
    i_ac = p.p_mw / 0.98 / (math.sqrt(3) * p.v_ac_kv)
    circuits = max(1, math.ceil(i_ac / (0.8 * ac_type.max_i_ka)))
    cable = p.construction == "cable"
    dc_km_cost = 1e6 * (p.dc_cost_m_per_km or (2.0 if cable else 0.9))
    ac_km_cost = 1e6 * (p.ac_cost_m_per_km or (3.3 if cable else 1.5))
    station_cost = {"vsc": 210, "lcc": 170}[p.converter] * 1000 * p.p_mw  # each

    def dc(km: float) -> tuple[float, float]:
        i = p.p_mw / (2 * p.v_dc_kv)
        return 2 * station / 100 * p.p_mw + 2 * i**2 * p.r_ohm_per_km * km, 2 * station_cost + dc_km_cost * km

    def ac(km: float) -> tuple[float | None, float, float]:
        tp = two_port(ac_type.r_ohm_per_km, ac_type.x_ohm_per_km, ac_type.c_nf_per_km, km, p.v_ac_kv, circuits)
        r = transfer(tp, p.p_mw, 1.0, p.v_ac_kv)
        charge = 2 * math.pi * 50 * ac_type.c_nf_per_km * 1e-9 * km * p.v_ac_kv / math.sqrt(3)  # kA per circuit
        room = charge / 2 < ac_type.max_i_ka
        loss = r.loss_mw if r.feasible and room and r.i_max_ka <= ac_type.max_i_ka * circuits else None
        # Shunt reactors for the charging power.
        return loss, circuits * ac_km_cost * km + 20e6 + 25_000 * circuits * math.sqrt(3) * p.v_ac_kv * charge, charge

    d_loss, d_cost = dc(p.length_km)
    a_loss, a_cost, charge = ac(p.length_km)
    kms = np.linspace(10, max(800, 1.5 * p.length_km), 60)
    dcs, acs = [dc(k) for k in kms], [ac(k) for k in kms]
    even = next((float(k) for k, x, y in zip(kms, dcs, acs, strict=True) if x[1] < y[1]), None)
    checks = Checks()
    checks.add(
        "ac_possible",
        f"AC can deliver over {p.length_km:g} km without compensation along the route",
        a_loss is not None,
        f"Charging current {charge:.2f} kA per circuit against a rating of {ac_type.max_i_ka:g} kA",
        bad="warning",
    )
    better = "HVDC" if a_loss is None or d_cost < a_cost else "AC"
    return StudyResult(
        engine=engine("genii-energy lines", "DC ohmic and converter losses; exact AC line"),
        summary=f"HVDC loses {fmt(d_loss)} MW ({100 * d_loss / p.p_mw:.2f} %) over {fmt(p.length_km)} km. " + (f"AC at {p.v_ac_kv:g} kV loses {fmt(a_loss)} MW. " if a_loss is not None else f"AC at {p.v_ac_kv:g} kV cannot do it without compensation along the route. ") + (f"On these costs HVDC is cheaper beyond about {fmt(even)} km." if even else "On these costs AC is cheaper over the whole range."),
        kpis=[Kpi(key="dc_loss_mw", label="HVDC losses", value=d_loss, unit="MW"), Kpi(key="ac_loss_mw", label="AC losses", value=a_loss, unit="MW", note="" if a_loss is not None else "Not possible"), Kpi(key="break_even_km", label="Distance where HVDC is cheaper", value=even, unit="km"), Kpi(key="choice", label="Lower cost at this length", value=better)],
        tables=[Table(key="compare", title="Comparison", columns=cols(("item", "Quantity"), ("hvdc", "HVDC"), ("ac", "AC"), ("unit", "Unit")), rows=[{"item": "Losses", "hvdc": d_loss, "ac": a_loss, "unit": "MW"}, {"item": "Build cost", "hvdc": d_cost / 1e6, "ac": a_cost / 1e6, "unit": "£m"}, {"item": "Circuits or poles", "hvdc": 2, "ac": circuits, "unit": ""}])],
        charts=[Chart(key="cost", title="Build cost against length", x_label="Length", x_unit="km", x=kms.tolist(), y_label="Cost", y_unit="£m", traces=[Trace(key="dc", label="HVDC", values=[x[1] / 1e6 for x in dcs]), Trace(key="ac", label="AC", values=[x[1] / 1e6 for x in acs])]),
                Chart(key="loss", title="Losses against length", x_label="Length", x_unit="km", x=kms.tolist(), y_label="Losses", y_unit="MW", traces=[Trace(key="dc", label="HVDC", values=[x[0] for x in dcs]), Trace(key="ac", label="AC, where possible", values=[x[0] for x in acs])])],
        checks=checks.items, assumptions=[f"{station:g} % loss in each {p.converter.upper()} converter station", f"AC: {circuits} x {ac_type.label}", "Costs are illustrative planning assumptions"], limitations=["Reliability, spare capacity and harmonic filters are not priced"],
    )  # fmt: skip
