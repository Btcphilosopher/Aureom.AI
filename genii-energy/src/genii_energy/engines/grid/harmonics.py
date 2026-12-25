"""Harmonic penetration and protection grading."""

from __future__ import annotations

import math
from typing import Literal

import numpy as np

from genii_energy.engines.grid.network import build, solve
from genii_energy.engines.grid.power_flow import OperatingInput, point_for
from genii_energy.fields import P, Q
from genii_energy.model.components import (
    Bus,
    ExternalGrid,
    Generator,
    HvdcLink,
    Line,
    Shunt,
    SolarFarm,
    Storage,
    Transformer,
    WindFarm,
)
from genii_energy.model.system import EnergySystem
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

# Harmonic currents as a share of the fundamental.
SPECTRA: dict[str, dict[int, float]] = {
    "vsc": {5: 0.010, 7: 0.008, 11: 0.005, 13: 0.004, 17: 0.003, 19: 0.003, 23: 0.002, 25: 0.002},
    "six_pulse": {5: 0.20, 7: 0.143, 11: 0.091, 13: 0.077, 17: 0.059, 19: 0.053, 23: 0.043, 25: 0.040},
    "twelve_pulse": {11: 0.091, 13: 0.077, 23: 0.043, 25: 0.040, 5: 0.01, 7: 0.008},
}


def thd_limit(v_kv: float) -> float:
    """Planning level for total harmonic distortion by voltage, percent."""
    return 5.0 if v_kv <= 0.4 else 4.0 if v_kv <= 20 else 3.0


def harmonic_admittance(
    system: EnergySystem, index: dict[str, int], h: float, loads: dict[str, complex], taps: dict[str, int]
) -> np.ndarray:
    """Nodal admittance at harmonic `h`, per unit on the system base."""
    n, base = len(index), system.base_mva
    y = np.zeros((n, n), complex)
    w = 2 * math.pi * system.frequency_hz

    def series(f: int, t: int, ys: complex, sh: complex = 0) -> None:
        y[f, f] += ys + sh
        y[t, t] += ys + sh
        y[f, t] -= ys
        y[t, f] -= ys

    skin = lambda r: r * (1 + 0.646 * h**2 / (192 + 0.518 * h**2))  # noqa: E731 - overhead line resistance, CIGRE
    for ln in system.of(Line):
        if ln.bus_from in index and ln.bus_to in index:
            zb = system.get(ln.bus_from, Bus).v_nom_kv ** 2 / base
            z = complex(skin(ln.r_ohm_per_km), h * ln.x_ohm_per_km) * ln.length_km / ln.circuits / zb
            yc = 1j * h * w * ln.c_nf_per_km * 1e-9 * ln.length_km * ln.circuits * zb
            g = np.sqrt(z * yc)
            if abs(g) > 1e-6:  # Exact long-line equivalent.
                z, yc = z * np.sinh(g) / g, yc * np.tanh(g / 2) / (g / 2)
            series(index[ln.bus_from], index[ln.bus_to], 1 / z, yc / 2)
    for t in system.of(Transformer):
        if t.bus_hv in index and t.bus_lv in index:
            zk, rk = t.vk_percent / 100 * base / t.sn_mva / t.units, t.vkr_percent / 100 * base / t.sn_mva / t.units
            series(index[t.bus_hv], index[t.bus_lv], 1 / complex(rk * math.sqrt(h), h * math.sqrt(zk**2 - rk**2)))
    for x in system.of(ExternalGrid):
        z = base / x.s_sc_max_mva
        y[index[x.bus], index[x.bus]] += 1 / complex(z * x.rx_max, h * z)
    for g in system.of(Generator):
        if g.inertia_h_s > 0 and g.bus in index:
            y[index[g.bus], index[g.bus]] += 1 / complex(
                0.01 * base / g.sn_mva * math.sqrt(h), h * g.xdss_pu * base / g.sn_mva
            )
    for sh in system.of(Shunt):
        if sh.bus in index:
            q = sh.q_mvar * sh.steps / base
            y[index[sh.bus], index[sh.bus]] += 1j * h * q if q > 0 else 1j * q / h
    for b, s in loads.items():  # Resistance in parallel with inductance.
        if b in index:
            y[index[b], index[b]] += s.real / base - 1j * s.imag / base / h
    return y


class HarmonicInput(OperatingInput):
    bus: str | None = P(None, "Busbar where harmonic current enters (every inverter when empty)")
    source_mva: float | None = Q(None, "MVA", "Size of the source", gt=0)
    spectrum: Literal["vsc", "six_pulse", "twelve_pulse"] = P("vsc", "Spectrum")


@study("grid.harmonics", "Harmonic distortion", agent="grid", input=HarmonicInput, needs_model=True,
       patterns=(r"harmonics? .*(network|grid|busbar)", r"harmonic", r"power quality", r"\bthd\b", r"resonance"), examples=("Analyse the harmonics on this network",))  # fmt: skip
def harmonics(ctx: Context, p: HarmonicInput) -> StudyResult:
    """Harmonic voltages from converter currents, by nodal analysis at each harmonic, with total distortion and the impedance scan that shows resonances."""
    system = ctx.model
    op = point_for(ctx, p)
    grid = build(system, op)
    flow = solve(grid)
    eng = engine("genii-energy harmonics", "Nodal admittance at each harmonic, long-line model")
    if not flow.converged:
        return StudyResult(
            status="not_converged",
            engine=eng,
            summary="The fundamental has no solution, so harmonics cannot be referred to it",
        )
    index = {b: i for i, b in enumerate(flow.buses)}
    loads: dict[str, complex] = {}
    for i in grid.load:
        b = system.get(i).bus  # type: ignore[attr-defined]
        loads[b] = loads.get(b, 0) + complex(flow.units[i]["p_mw"], flow.units[i]["q_mvar"])
    sources: dict[str, float] = {}
    if p.bus:
        system.get(p.bus, Bus)
        sources[p.bus] = p.source_mva or 50.0
    else:
        for c in system.of(WindFarm, SolarFarm, Storage, HvdcLink):
            b = c.bus_from if isinstance(c, HvdcLink) else c.bus  # type: ignore[union-attr]
            s = abs(op.p_mw.get(c.id, 0.0))
            if s > 0:
                sources[b] = sources.get(b, 0) + s
    sources = {b: s for b, s in sources.items() if b in index}
    if not sources:
        raise StudyError("No converter is running in the model. Name a busbar and the size of the source")
    orders = sorted(SPECTRA[p.spectrum])
    vh: dict[int, np.ndarray] = {}
    for h in orders:
        y = harmonic_admittance(system, index, h, loads, flow.taps)
        # Sources are taken in phase, which gives the highest distortion.
        inj = np.zeros(len(index), complex)
        for b, s in sources.items():
            inj[index[b]] += SPECTRA[p.spectrum][h] * s / system.base_mva
        vh[h] = np.abs(np.linalg.solve(y, inj))
    thd = {b: 100 * math.sqrt(sum(vh[h][i] ** 2 for h in orders)) / flow.buses[b]["vm_pu"] for b, i in index.items()}
    worst = max(thd, key=lambda b: thd[b] / thd_limit(system.get(b, Bus).v_nom_kv))
    scan_h = np.arange(1, 40.01, 0.25)
    scan = []
    for h in scan_h:
        y = harmonic_admittance(system, index, float(h), loads, flow.taps)
        e = np.zeros(len(index), complex)
        e[index[worst]] = 1
        scan.append(abs(np.linalg.solve(y, e)[index[worst]]) * system.get(worst, Bus).v_nom_kv ** 2 / system.base_mva)
    peaks = [
        float(scan_h[k])
        for k in range(1, len(scan) - 1)
        if scan[k] > scan[k - 1] and scan[k] > scan[k + 1] and scan[k] > 1.5 * scan_h[k] * scan[0]
    ]
    checks = Checks()
    for b in sorted(thd, key=lambda b: -thd[b] / thd_limit(system.get(b, Bus).v_nom_kv))[:6]:
        lim = thd_limit(system.get(b, Bus).v_nom_kv)
        checks.limit(f"thd.{b}", f"Distortion at {system.get(b).name}", thd[b], lim, "%", warn=0.8 * lim)
    lim = thd_limit(system.get(worst, Bus).v_nom_kv)
    rows = [
        {
            "id": b,
            "name": system.get(b).name,
            "v_nom_kv": system.get(b, Bus).v_nom_kv,
            "thd_percent": thd[b],
            "limit_percent": thd_limit(system.get(b, Bus).v_nom_kv),
            **{f"h{h}": 100 * vh[h][i] for h in orders},
        }
        for b, i in index.items()
    ]
    names = [system.get(b).name for b in index]
    return StudyResult(
        engine=eng, summary=f"The highest distortion against its limit is {fmt(thd[worst])} % at {system.get(worst).name}, where the planning level is {lim:g} %. " + (f"The impedance there has resonances near harmonic {', '.join(fmt(x) for x in peaks[:3])}." if peaks else "The impedance there shows no marked resonance below the 40th harmonic."),
        kpis=[Kpi(key="thd_max_percent", label="Highest total distortion", value=thd[worst], unit="%", note=system.get(worst).name, tone="critical" if thd[worst] > lim else "neutral"), Kpi(key="sources_mva", label="Converter output", value=sum(sources.values()), unit="MVA")],
        tables=[Table(key="thd", title="Harmonic voltages", columns=cols(("name", "Busbar"), ("thd_percent", "Total", "%"), ("limit_percent", "Limit", "%"), *[(f"h{h}", f"Harmonic {h}", "%") for h in orders]), rows=sorted(rows, key=lambda r: -r["thd_percent"]))],
        charts=[Chart(key="thd", title="Total harmonic distortion", x_label="Busbar", x=names, y_label="Distortion", y_unit="%", traces=[Trace(key="thd", label="Distortion", values=[thd[b] for b in index], style="bar"), Trace(key="limit", label="Planning level", values=[thd_limit(system.get(b, Bus).v_nom_kv) for b in index], style="step")]),
                Chart(key="scan", title=f"Impedance seen from {system.get(worst).name}", x_label="Harmonic order", x=scan_h.tolist(), y_label="Impedance", y_unit="ohm", traces=[Trace(key="z", label="Impedance", values=scan)])],
        checks=checks.items, assumptions=[f"Typical {p.spectrum.replace('_', '-')} spectrum; replace with the manufacturer's data", "All sources in phase, which gives the highest values", "Planning levels for total distortion follow ENA EREC G5; confirm individual harmonics there"],
        limitations=["Background distortion is not included", "Balanced harmonics only"], data={"thd": thd, "sources": sources},
    )  # fmt: skip


CURVES = {
    "standard_inverse": (0.14, 0.02),
    "very_inverse": (13.5, 1.0),
    "extremely_inverse": (80.0, 2.0),
    "long_time_inverse": (120.0, 1.0),
}


def operating_time(curve: str, tms: float, multiple: float) -> float:
    """IEC 60255-151 inverse time, seconds, for a current of `multiple` times the setting."""
    k, a = CURVES[curve]
    return math.inf if multiple <= 1 else tms * k / (multiple**a - 1)


class GradingInput(StudyInput):
    fault_currents_ka: list[float] = P(
        [13.0, 8.0, 4.5, 2.2],
        "Largest fault current at each relay, from the source outwards, kA",
        min_length=2,
        max_length=12,
    )
    load_currents_a: list[float] = P(
        [800.0, 500.0, 300.0, 150.0], "Largest load current at each relay, A", min_length=2, max_length=12
    )
    curve: Literal["standard_inverse", "very_inverse", "extremely_inverse", "long_time_inverse"] = P(
        "standard_inverse", "Curve"
    )
    margin_s: float = Q(0.3, "s", "Grading margin", ge=0.1, le=1.0, primary=True, hints=("margin", "grading"))
    pickup: float = P(1.3, "Setting over load current", ge=1.05, le=3)


@study("grid.protection_grading", "Overcurrent protection grading", agent="grid", input=GradingInput,
       patterns=(r"protection (coordination|grading|setting)", r"relay (coordination|grading|setting)", r"\bidmt\b", r"discrimination"), examples=("Check the protection grading of a radial feeder",))  # fmt: skip
def protection_grading(ctx: Context, p: GradingInput) -> StudyResult:
    """Time multipliers for inverse-time overcurrent relays on a radial circuit, so that each one leaves the next time to clear the fault. Inputs come from the fault and power-flow studies."""
    n = len(p.fault_currents_ka)
    if len(p.load_currents_a) != n:
        raise StudyError("Give one fault current and one load current for each relay")
    if any(b > a for a, b in zip(p.fault_currents_ka, p.fault_currents_ka[1:], strict=False)):
        raise StudyError("Fault currents must fall from the source outwards")
    pickup = [p.pickup * i for i in p.load_currents_a]
    tms = [0.0] * n
    tms[-1] = 0.05
    rows = []
    for k in range(n - 2, -1, -1):
        # Both relays see the fault just beyond the downstream one.
        i = p.fault_currents_ka[k + 1] * 1000
        need = operating_time(p.curve, tms[k + 1], i / pickup[k + 1]) + p.margin_s
        tms[k] = max(0.05, math.ceil(100 * need / operating_time(p.curve, 1.0, i / pickup[k])) / 100)
    checks = Checks()
    for k in range(n):
        own = operating_time(p.curve, tms[k], p.fault_currents_ka[k] * 1000 / pickup[k])
        backup = operating_time(p.curve, tms[k - 1], p.fault_currents_ka[k] * 1000 / pickup[k - 1]) if k else None
        rows.append(
            {
                "relay": f"Relay {k + 1}",
                "load_a": p.load_currents_a[k],
                "pickup_a": pickup[k],
                "fault_ka": p.fault_currents_ka[k],
                "tms": tms[k],
                "time_s": own,
                "backup_s": backup,
                "margin_s": backup - own if backup else None,
            }
        )
        if backup:
            checks.add(
                f"margin.{k}",
                f"Relay {k} waits for relay {k + 1}",
                backup - own >= p.margin_s - 1e-6,
                f"Margin {backup - own:.2f} s against {p.margin_s:g} s",
            )
    checks.add(
        "tms", "Time multipliers are within a relay's range", max(tms) <= 1.0, f"Highest {max(tms):.2f}", bad="warning"
    )
    amps = np.geomspace(min(pickup) * 1.1, max(p.fault_currents_ka) * 1000, 60)
    return StudyResult(
        engine=engine("genii-energy protection", "IEC 60255-151 inverse-time curves"), summary=f"The relay next to the source clears a {fmt(p.fault_currents_ka[0])} kA fault in {fmt(rows[0]['time_s'])} s, with at least {fmt(p.margin_s)} s between relays.",
        kpis=[Kpi(key="slowest_s", label="Clearing time next to the source", value=rows[0]["time_s"], unit="s")],
        tables=[Table(key="relays", title="Settings", columns=cols(("relay", "Relay"), ("load_a", "Load", "A"), ("pickup_a", "Setting", "A"), ("fault_ka", "Fault current", "kA"), ("tms", "Time multiplier"), ("time_s", "Operating time", "s"), ("backup_s", "Backup time", "s"), ("margin_s", "Margin", "s")), rows=rows)],
        charts=[Chart(key="curves", title="Operating time", x_label="Current", x_unit="A", x=amps.tolist(), y_label="Time", y_unit="s", traces=[Trace(key=f"r{k}", label=f"Relay {k + 1}", values=[t if (t := operating_time(p.curve, tms[k], a / pickup[k])) < 10 else None for a in amps]) for k in range(n)])],
        checks=checks.items, assumptions=["The last relay uses the lowest time multiplier, 0.05"], limitations=["Settings for service need relay models, instrument-transformer data and approval by a qualified protection engineer"],
    )  # fmt: skip
