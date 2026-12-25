"""Transient (rotor-angle) stability with the classical multi-machine model."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from scipy.integrate import solve_ivp

from genii_energy import catalogue as cat
from genii_energy.engines.grid import reference
from genii_energy.engines.grid.network import Flow, build, solve
from genii_energy.engines.grid.power_flow import OperatingInput, point_for
from genii_energy.fields import P, Q
from genii_energy.model.components import Bus, ExternalGrid, Generator, HvdcLink, Line, Shunt, Transformer
from genii_energy.model.system import EnergySystem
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
    study,
)

INFINITE_H = 1e5


@dataclass
class Machines:
    ids: list[str]
    e: np.ndarray
    """Internal voltage, constant during the study."""
    delta0: np.ndarray
    pm: np.ndarray
    h: np.ndarray
    """Inertia constant on the system base, seconds."""
    d: np.ndarray
    y_pre: np.ndarray
    y_fault: np.ndarray
    y_post: np.ndarray
    f_hz: float


def reduce_network(y: np.ndarray, buses: np.ndarray, xd: np.ndarray) -> np.ndarray:
    """Kron reduction of the network to the machines' internal nodes."""
    n, m = y.shape[0], len(buses)
    ym = 1 / (1j * xd)
    ynn = y.astype(complex).copy()
    np.add.at(ynn, (buses, buses), ym)
    ynm = np.zeros((n, m), complex)
    ynm[buses, np.arange(m)] = -ym
    return np.diag(ym) - ynm.T @ np.linalg.solve(ynn, ynm)


def electrical_power(y: np.ndarray, e: np.ndarray, delta: np.ndarray) -> np.ndarray:
    v = e * np.exp(1j * delta)
    return (v * np.conj(y @ v)).real


def simulate(
    m: Machines, clearing_s: float, duration_s: float, points: int = 400
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Angles (rad) and speeds (pu deviation) through fault and clearance. The fault starts at t = 0."""
    n, ws = len(m.e), 2 * math.pi * m.f_hz

    def rhs(y_red: np.ndarray):
        def f(_t: float, x: np.ndarray) -> np.ndarray:
            delta, w = x[:n], x[n:]
            return np.concatenate([ws * w, (m.pm - electrical_power(y_red, m.e, delta) - m.d * w) / (2 * m.h)])

        return f

    x0 = np.concatenate([m.delta0, np.zeros(n)])
    ts, xs = [np.array([0.0])], [x0[:, None]]
    for start, end, y in ((0.0, clearing_s, m.y_fault), (clearing_s, duration_s, m.y_post)):
        if end <= start:
            continue
        grid = np.linspace(start, end, max(3, int(points * (end - start) / duration_s)))
        sol = solve_ivp(rhs(y), (start, end), xs[-1][:, -1], t_eval=grid, rtol=1e-7, atol=1e-9, max_step=0.02)
        ts.append(sol.t[1:])
        xs.append(sol.y[:, 1:])
    t, x = np.concatenate(ts), np.concatenate(xs, axis=1)
    return t, x[:n], x[n:]


def spread(m: Machines, delta: np.ndarray) -> np.ndarray:
    """Largest angle between any two machines at each instant, degrees."""
    return np.degrees(delta.max(axis=0) - delta.min(axis=0))


def is_stable(m: Machines, clearing_s: float, duration_s: float = 2.5) -> bool:
    _, delta, _ = simulate(m, clearing_s, duration_s, 200)
    return bool(spread(m, delta).max() < 180)


def critical_clearing_time(m: Machines, upper_s: float = 1.5, tolerance_s: float = 0.0005) -> float | None:
    """Longest fault that leaves the machines in step; None when even `upper_s` does."""
    if is_stable(m, upper_s, upper_s + 2.5):
        return None
    if not is_stable(m, 0.0):
        return 0.0
    lo, hi = 0.0, upper_s
    while hi - lo > tolerance_s:
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if is_stable(m, mid) else (lo, mid)
    return lo


def prepare(
    system: EnergySystem,
    flow: Flow,
    grid,
    fault_bus: str,
    trip: str | None,
    damping: float = 0.0,
    external_infinite: bool = True,
) -> Machines:
    ids = list(flow.buses)
    index = {b: i for i, b in enumerate(ids)}
    if fault_bus not in index:
        raise StudyError(f"The busbar '{fault_bus}' is not supplied, so it cannot be studied")
    base = system.base_mva
    v_kv = np.array([system.get(b, Bus).v_nom_kv for b in ids])
    v = np.array([flow.buses[b]["vm_pu"] * np.exp(1j * math.radians(flow.buses[b]["va_deg"])) for b in ids])
    shunt = np.zeros(len(ids), complex)
    for sh in system.of(Shunt):
        if sh.bus in index:
            shunt[index[sh.bus]] += 1j * sh.q_mvar * sh.steps / base
    units: list[tuple[str, int, complex, float, float]] = []
    for id_, r in flow.units.items():
        key = id_.split("#")[0]
        c = system.get(key)
        s = complex(r["p_mw"], r["q_mvar"]) / base
        if isinstance(c, HvdcLink):
            bus = c.bus_to if id_.endswith("#to") else c.bus_from
        else:
            bus = c.bus  # type: ignore[attr-defined]
        if bus not in index:
            continue
        i = index[bus]
        if isinstance(c, ExternalGrid):
            units.append(
                (id_, i, s, base / c.s_sc_max_mva, INFINITE_H if external_infinite else 5 * c.s_sc_max_mva / base)
            )
        elif isinstance(c, Generator) and cat.GENERATION[c.technology].synchronous and c.inertia_h_s > 0:
            units.append((id_, i, s, c.xd_transient_pu * base / c.sn_mva, c.inertia_h_s * c.sn_mva / base))
        else:  # Loads take power, inverters give it: both as constant admittance.
            sign = 1 if id_ in grid.load else -1
            shunt[i] += sign * np.conj(s) / abs(v[i]) ** 2
    if len(units) < 2:
        raise StudyError(
            "Rotor-angle stability needs at least two synchronous sources, for example a generator and the external grid"
        )
    names, bus_i, s0, xd, h = (list(x) for x in zip(*units, strict=True))
    buses, s_arr, xd_arr = np.array(bus_i), np.array(s0), np.array(xd)
    current = np.conj(s_arr / v[buses])
    e_c = v[buses] + 1j * xd_arr * current

    def y_for(circuits: dict[str, int] | None, faulted: bool) -> np.ndarray:
        br = reference.branch_admittances(system, index, v_kv, flow.taps, base, circuits)
        extra = shunt.copy()
        if faulted:
            extra[index[fault_bus]] += 1e7
        return reduce_network(reference.admittance_matrix(br, len(ids), extra).toarray(), buses, xd_arr)

    after = {trip: getattr(system.get(trip), "circuits", getattr(system.get(trip), "units", 1)) - 1} if trip else None
    y_pre = y_for(None, False)
    try:
        y_post = y_for(after, False)
    except np.linalg.LinAlgError:
        raise StudyError("Tripping this branch isolates part of the network") from None
    e, delta0 = np.abs(e_c), np.angle(e_c)
    h_arr = np.array(h)
    return Machines(
        names,
        e,
        delta0,
        electrical_power(y_pre, e, delta0),
        h_arr,
        damping * np.where(h_arr < INFINITE_H, 1.0, 0.0) * h_arr,
        y_pre,
        y_for(None, True),
        y_post,
        system.frequency_hz,
    )


class TransientInput(OperatingInput):
    fault_bus: str | None = P(None, "Busbar with the three-phase fault (the most loaded one when empty)")
    trip: str | None = P(None, "Line or transformer opened to clear the fault")
    clearing_ms: float = Q(100.0, "ms", "Clearing time", ge=0, le=2000, advanced=True)
    duration_s: float = Q(5.0, "s", "Simulated time", gt=0.5, le=30, hints=("simulate", "duration"))
    damping: float = P(0.0, "Damping, per unit torque per unit speed on machine inertia", ge=0, le=5, advanced=True)


@study("grid.transient_stability", "Transient stability", agent="grid", input=TransientInput, needs_model=True, long=True,
       patterns=(r"transient (stability|study)", r"rotor[- ]angle", r"(critical )?clearing time", r"electromechanical"), examples=("Find the critical clearing time",))  # fmt: skip
def transient_stability(ctx: Context, p: TransientInput) -> StudyResult:
    """Rotor angles through a three-phase fault and its clearance, and the critical clearing time. Classical model: constant voltage behind transient reactance, loads as constant impedance."""
    system = ctx.model
    op = point_for(ctx, p)
    eng = engine("genii-energy transient", "Classical model, Kron reduction, Runge-Kutta 4(5)")
    grid = build(system, op, tap_control=True)
    flow = solve(grid, tap_control=True)
    if not flow.converged:
        return StudyResult(status="not_converged", engine=eng, summary="There is no steady state to start from")
    at = p.fault_bus or max(
        (b for b in flow.buses),
        key=lambda b: sum(
            abs(r["p_from_mw"]) for i, r in flow.branches.items() if b in system.get(i).references().values()
        ),
    )
    trip = p.trip
    if trip is None:
        near = [
            i for i in flow.branches if at in system.get(i).references().values() and isinstance(system.get(i), Line)
        ]
        multi = [i for i in near if system.get(i, Line).circuits > 1]
        trip = max(multi or near, key=lambda i: abs(flow.branches[i]["p_from_mw"]), default=None)
    elif not isinstance(system.get(trip), Line | Transformer):
        raise StudyError(f"'{trip}' is not a line or transformer")
    clearing = p.clearing_ms / 1000
    try:
        m = prepare(system, flow, grid, at, trip, p.damping)
        y_ok = True
    except StudyError as e:
        if "isolates" not in str(e) and "Tripping" not in str(e):
            raise
        trip, m, y_ok = None, prepare(system, flow, grid, at, None, p.damping), False
    t, delta, speed = simulate(m, clearing, p.duration_s)
    cct = critical_clearing_time(m)
    gap = spread(m, delta)
    stable = bool(gap.max() < 180)
    ref = int(np.argmax(m.h))
    cut = len(t) if stable else max(5, int(np.argmax(gap > 360)) or len(t))
    checks = Checks()
    checks.add(
        "stable",
        f"The machines stay in step when the fault is cleared in {p.clearing_ms:g} ms",
        stable,
        f"Largest angle between machines {min(gap.max(), 9999):.0f} deg",
    )
    if cct is not None:
        checks.add(
            "margin",
            "Clearing time below the critical value",
            cct * 1000 > p.clearing_ms * 1.2,
            f"Critical clearing time {cct * 1000:.0f} ms",
            bad="warning" if stable else "fail",
            value=cct,
        )
    residual = max(abs(m.pm[k] * system.base_mva - flow.units[i]["p_mw"]) for k, i in enumerate(m.ids))
    checks.add(
        "equilibrium",
        "The reduced network gives the machine outputs of the power flow",
        residual < 1e-3,
        f"Largest difference {residual:.1e} MW",
        value=residual,
    )
    names = [system.get(i).name for i in m.ids]
    cct_text = "longer than 1.5 s" if cct is None else f"{cct * 1000:.0f} ms"
    tripped = (
        f", then opening {'one circuit of ' if getattr(system.get(trip), 'circuits', 1) > 1 else ''}{system.get(trip).name}"
        if trip
        else ""
    )
    return StudyResult(
        engine=eng, summary=f"After a three-phase fault at {system.get(at).name} cleared in {p.clearing_ms:g} ms{tripped}, the machines {'stay in step' if stable else 'lose synchronism'}. The critical clearing time is {cct_text}.",
        kpis=[Kpi(key="critical_clearing_ms", label="Critical clearing time", value=None if cct is None else cct * 1000, unit="ms", note="Above 1,500 ms" if cct is None else ""), Kpi(key="max_angle_deg", label="Largest angle between machines", value=float(min(gap.max(), 9999)), unit="deg", tone="good" if stable else "critical")],
        charts=[
            Chart(key="angles", title="Rotor angles", x_label="Time", x_unit="s", x=t[:cut].tolist(), y_label=f"Angle to {names[ref]}", y_unit="deg", traces=[Trace(key=m.ids[k], label=names[k], values=np.degrees(delta[k] - delta[ref])[:cut].tolist()) for k in range(len(names)) if k != ref]),
            Chart(key="speed", title="Speed deviation", x_label="Time", x_unit="s", x=t[:cut].tolist(), y_label="Deviation", y_unit="Hz", traces=[Trace(key=m.ids[k], label=names[k], values=(speed[k] * m.f_hz)[:cut].tolist()) for k in range(len(names))]),
        ],
        tables=[Table(key="machines", title="Machines", columns=cols(("name", "Machine"), ("h_s", "Inertia on 100 MVA", "s"), ("p_mw", "Output", "MW"), ("e_pu", "Internal voltage", "pu"), ("angle_deg", "Internal angle", "deg")), rows=[{"name": names[k], "h_s": None if m.h[k] >= INFINITE_H else m.h[k], "p_mw": m.pm[k] * system.base_mva, "e_pu": m.e[k], "angle_deg": math.degrees(m.delta0[k])} for k in range(len(names))])],
        checks=checks.items, assumptions=["The external grid is an infinite busbar behind its fault level", *([] if y_ok else ["No branch was opened: opening the nearest one would isolate part of the network"])],
        limitations=["Classical model without exciters, governors or stabilisers: valid for the first swing", "Inverter-based plant is a constant admittance; its controls are not modelled"], data={"fault_bus": at, "trip": trip},
    )  # fmt: skip
