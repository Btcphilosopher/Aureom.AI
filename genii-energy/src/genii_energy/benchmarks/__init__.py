"""Comparison of the engines with published and hand-calculated values.

A reference value is written down once, with its source. It is never changed to fit a result.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from dataclasses import dataclass
from importlib import resources

import numpy as np


@dataclass(frozen=True)
class Comparison:
    case: str
    quantity: str
    unit: str
    reference: float
    computed: float
    tolerance: float
    """Largest accepted absolute difference."""
    source: str
    engine: str

    @property
    def difference(self) -> float:
        return self.computed - self.reference

    @property
    def passed(self) -> bool:
        return math.isfinite(self.computed) and abs(self.difference) <= self.tolerance


def _text(name: str) -> str:
    return resources.files("genii_energy.benchmarks").joinpath(name).read_text(encoding="utf-8")


def ieee14() -> list[Comparison]:
    from genii_energy.engines.grid.network import build, cross_check, solve
    from genii_energy.engines.grid.operating_point import operating_point
    from genii_energy.model.interchange import from_matpower

    # Solved state printed in the case file itself (columns Vm and Va) and MATPOWER's result for the losses.
    src = "MATPOWER case14 (IEEE 14-bus), solved state in the file"
    system = from_matpower(_text("case14.m"), "IEEE 14-bus")
    grid = build(system, operating_point(system))
    f = solve(grid)
    out = [
        Comparison(
            "IEEE 14-bus", "Active losses", "MW", 13.393, f.losses_mw, 0.001, "MATPOWER runpf(case14)", "pandapower"
        ),
        Comparison(
            "IEEE 14-bus",
            "Slack active power",
            "MW",
            232.393,
            f.units["slack-1"]["p_mw"],
            0.001,
            "MATPOWER runpf(case14)",
            "pandapower",
        ),
    ]
    for bus, vm, va in (
        (4, 1.019, -10.33),
        (5, 1.020, -8.78),
        (7, 1.062, -13.37),
        (9, 1.056, -14.94),
        (10, 1.051, -15.10),
        (14, 1.036, -16.04),
    ):
        r = f.buses[f"bus-{bus}"]
        out.append(Comparison("IEEE 14-bus", f"Voltage at bus {bus}", "pu", vm, r["vm_pu"], 0.002, src, "pandapower"))
        out.append(Comparison("IEEE 14-bus", f"Angle at bus {bus}", "deg", va, r["va_deg"], 0.03, src, "pandapower"))
    a = cross_check(grid, f)
    out.append(
        Comparison(
            "IEEE 14-bus",
            "Active losses",
            "MW",
            13.393,
            a.losses_mw,
            0.001,
            "MATPOWER runpf(case14)",
            "genii-energy reference solver",
        )
    )
    return out


def wscc9() -> list[Comparison]:
    from genii_energy.engines.grid.network import build, solve
    from genii_energy.engines.grid.operating_point import operating_point

    # Anderson and Fouad, fig. 2.19: V1 = 1.040, V2 = V3 = 1.025 pu, slack output 71.6 MW.
    src = "Anderson and Fouad, Power System Control and Stability, example 2.6"
    system = _anderson_fouad()
    f = solve(build(system, operating_point(system)))
    return [
        Comparison("WSCC 9-bus", "Slack active power", "MW", 71.6, f.units["slack-1"]["p_mw"], 0.06, src, "pandapower"),
        Comparison(
            "WSCC 9-bus", "Slack reactive power", "Mvar", 27.0, f.units["slack-1"]["q_mvar"], 0.1, src, "pandapower"
        ),
        Comparison("WSCC 9-bus", "Voltage at load A", "pu", 0.996, f.buses["bus-9"]["vm_pu"], 0.001, src, "pandapower"),
        Comparison("WSCC 9-bus", "Voltage at load B", "pu", 1.013, f.buses["bus-5"]["vm_pu"], 0.001, src, "pandapower"),
        Comparison("WSCC 9-bus", "Voltage at load C", "pu", 1.016, f.buses["bus-7"]["vm_pu"], 0.001, src, "pandapower"),
    ]


def _anderson_fouad():
    """The nine-bus system with the operating point and machine data of Anderson and Fouad, table 2.1."""
    from genii_energy.model.interchange import from_matpower
    from genii_energy.model.system import ModelOperation

    s = from_matpower(_text("case9.m"), "WSCC 9-bus", frequency_hz=60.0)
    sn = 300.0
    common = {"p_max_mw": sn * 0.9, "power_factor": 0.9}
    return s.apply([
        ModelOperation(op="update", id="slack-1", values={"vm_pu": 1.04}),
        *(ModelOperation(op="update", id=g, values={**common, "p_mw": p, "vm_pu": 1.025, "inertia_h_s": h * 100 / sn, "xd_transient_pu": x * sn / 100, "q_min_mvar": -300, "q_max_mvar": 300})
          for g, p, h, x in (("gen-2", 163.0, 6.4, 0.1198), ("gen-3", 85.0, 3.01, 0.1813))),
    ])  # fmt: skip


def critical_clearing() -> list[Comparison]:
    from genii_energy.engines.grid import transient as tr
    from genii_energy.engines.grid.network import build, solve
    from genii_energy.engines.grid.operating_point import operating_point

    system = _anderson_fouad()
    grid = build(system, operating_point(system))
    flow = solve(grid)
    # Fault at their bus 7 (bus 8 here), cleared by opening line 5-7 (line 8-9 here).
    trip = next(
        i for i, c in system.components.items() if c.kind == "line" and {c.bus_from, c.bus_to} == {"bus-8", "bus-9"}
    )
    m = _with_machine_one(system, flow, grid, trip)
    cct = tr.critical_clearing_time(m) or math.nan
    out = [
        Comparison(
            "WSCC 9-bus, fault at bus 7",
            "Critical clearing time",
            "s",
            0.162,
            cct,
            0.002,
            "Classical-model value in the literature for this case, 0.162 to 0.163 s",
            "genii-energy transient",
        )
    ]
    for name, e, d in (("gen-2", 1.0502, 19.7315), ("gen-3", 1.0170, 13.1752), ("slack-1", 1.0566, 2.2717)):
        i = m.ids.index(name)
        out.append(
            Comparison(
                "WSCC 9-bus",
                f"Internal voltage of machine {1 if name == 'slack-1' else name[-1]}",
                "pu",
                e,
                float(m.e[i]),
                0.001,
                "Anderson and Fouad, example 2.6",
                "genii-energy transient",
            )
        )
        out.append(
            Comparison(
                "WSCC 9-bus",
                f"Internal angle of machine {1 if name == 'slack-1' else name[-1]}",
                "deg",
                d,
                math.degrees(m.delta0[i]),
                0.02,
                "Anderson and Fouad, example 2.6",
                "genii-energy transient",
            )
        )
    return out


def _with_machine_one(system, flow, grid, trip):
    """Give the reference machine its own reactance and inertia: x'd 0.0608, H 23.64 on 100 MVA."""
    from genii_energy.engines.grid import transient as tr
    from genii_energy.model.system import ModelOperation

    s = system.apply([ModelOperation(op="update", id="slack-1", values={"s_sc_max_mva": 100 / 0.0608})])
    grid.system = s
    m = tr.prepare(s, flow, grid, "bus-8", trip)
    m.h[m.ids.index("slack-1")] = 23.64
    return m


def equal_area() -> list[Comparison]:
    """One machine on an infinite busbar with no transfer during the fault: the critical angle has a closed form."""
    from genii_energy.engines.grid.transient import INFINITE_H, Machines, critical_clearing_time

    pm, pmax, h, f = 0.8, 2.0, 5.0, 50.0
    d0 = math.asin(pm / pmax)
    dc = math.acos((math.pi - 2 * d0) * math.sin(d0) - math.cos(d0))
    exact = math.sqrt(4 * h * (dc - d0) / (2 * math.pi * f * pm))
    y = np.array([[0, 1j * pmax], [1j * pmax, 0]])
    m = Machines(
        ["g", "inf"],
        np.array([1.0, 1.0]),
        np.array([d0, 0.0]),
        np.array([pm, -pm]),
        np.array([h, INFINITE_H]),
        np.zeros(2),
        y,
        np.zeros((2, 2), complex),
        y,
        f,
    )
    return [
        Comparison(
            "One machine, infinite busbar",
            "Critical clearing time",
            "s",
            exact,
            critical_clearing_time(m, tolerance_s=1e-5) or math.nan,
            2e-4,
            "Equal-area criterion, closed form",
            "genii-energy transient",
        )
    ]


def ieee13() -> list[Comparison]:
    import opendssdirect as dss

    from genii_energy.engines.distribution.feeder import LOCK

    published = {
        "632": ((1.0210, -2.49), (1.0420, -121.72), (1.0174, 117.83)), "671": ((0.9900, -5.30), (1.0529, -122.34), (0.9778, 116.02)),
        "675": ((0.9835, -5.56), (1.0553, -122.52), (0.9758, 116.03)), "634": ((0.9940, -3.23), (1.0218, -122.22), (0.9960, 117.34)),
    }  # fmt: skip
    out = []
    with LOCK:
        for line in _text("ieee13.dss").splitlines():
            if line.strip() and not line.startswith("!"):
                dss.Text.Command(line)
                if dss.Error.Number():
                    raise RuntimeError(f"{dss.Error.Description()} in: {line}")
        for bus, phases in published.items():
            dss.Circuit.SetActiveBus(bus)
            va = dss.Bus.puVmagAngle()
            for k, (v, a) in enumerate(phases):
                out.append(
                    Comparison(
                        "IEEE 13-node feeder",
                        f"Voltage at {bus}, phase {'ABC'[k]}",
                        "pu",
                        v,
                        va[2 * k],
                        0.004,
                        "IEEE PES test feeder report",
                        "OpenDSS",
                    )
                )
                out.append(
                    Comparison(
                        "IEEE 13-node feeder",
                        f"Angle at {bus}, phase {'ABC'[k]}",
                        "deg",
                        a,
                        va[2 * k + 1],
                        0.15,
                        "IEEE PES test feeder report",
                        "OpenDSS",
                    )
                )
    return out


def short_circuit() -> list[Comparison]:
    """A source, a transformer and a line in series: IEC 60909 by hand."""
    from genii_energy.model import build as make
    from genii_energy.model.system import EnergySystem, ModelOperation
    from genii_energy.studies.core import run_study

    s = EnergySystem(name="Radial")
    s = s.apply(
        [
            make.bus(v_nom_kv=132, id_="a"),
            make.bus(v_nom_kv=33, id_="b"),
            make.bus(v_nom_kv=33, id_="c"),
            ModelOperation(
                op="add",
                kind="external_grid",
                values={"id": "g", "name": "Grid", "bus": "a", "s_sc_max_mva": 5000, "rx_max": 0.1},
            ),
        ]
    )
    s = s.apply(
        [
            make.transformer(
                s, bus_hv="a", bus_lv="b", hv_kv=132, lv_kv=33, id_="t", sn_mva=90, vk_percent=24, vkr_percent=0.45
            ),
            make.line(
                s,
                bus_from="b",
                bus_to="c",
                length_km=10,
                v_nom_kv=33,
                construction="cable",
                id_="l",
                r_ohm_per_km=0.1,
                x_ohm_per_km=0.11,
            ),
        ]
    )
    r = run_study("grid.short_circuit", {"faults": ["3ph"]}, s)
    rows = {x["id"]: x["ik_3ph"] for x in r.table("faults")}
    c = 1.1
    zq = c * 132**2 / 5000 * (33 / 132) ** 2
    xq = zq / math.sqrt(1.01)
    z_source = complex(0.1 * xq, xq)
    zt, rt = 0.24 * 33**2 / 90, 0.0045 * 33**2 / 90
    xt = math.sqrt(zt**2 - rt**2)
    kt = 0.95 * c / (1 + 0.6 * xt / (33**2 / 90))
    z_b = z_source + kt * complex(rt, xt)
    z_c = z_b + complex(1.0, 1.1)
    return [
        Comparison(
            "Radial 132/33 kV",
            "Three-phase fault at the 33 kV busbar",
            "kA",
            c * 33 / math.sqrt(3) / abs(z_b),
            rows["b"],
            0.01,
            "IEC 60909-0 by hand",
            "pandapower",
        ),
        Comparison(
            "Radial 132/33 kV",
            "Three-phase fault after 10 km of cable",
            "kA",
            c * 33 / math.sqrt(3) / abs(z_c),
            rows["c"],
            0.01,
            "IEC 60909-0 by hand",
            "pandapower",
        ),
    ]


def voltage_collapse() -> list[Comparison]:
    """Source behind a reactance: the largest load at unity power factor is V²/2X."""
    from genii_energy.model import build as make
    from genii_energy.model.system import EnergySystem, ModelOperation
    from genii_energy.studies.core import run_study

    s = EnergySystem(name="Two-bus")
    s = s.apply(
        [
            make.bus(v_nom_kv=132, id_="a"),
            make.bus(v_nom_kv=132, id_="b"),
            ModelOperation(op="add", kind="external_grid", values={"id": "g", "name": "Grid", "bus": "a"}),
        ]
    )
    s = s.apply(
        [
            make.line(
                s,
                bus_from="a",
                bus_to="b",
                length_km=100,
                v_nom_kv=132,
                id_="l",
                r_ohm_per_km=0.0,
                x_ohm_per_km=0.4,
                c_nf_per_km=0.0,
            ),
            make.load(s, bus="b", p_mw=50, q_mvar=0.0, id_="d"),
        ]
    )
    r = run_study("grid.voltage_stability", {}, s)
    return [
        Comparison(
            "Two-bus system",
            "Largest load",
            "MW",
            132**2 / (2 * 40),
            r.kpi("p_max_mw"),
            0.3,
            "V²/2X, closed form",
            "pandapower",
        )
    ]


BENCHMARKS: dict[str, Callable[[], list[Comparison]]] = {
    "ieee14": ieee14, "wscc9": wscc9, "critical_clearing": critical_clearing, "equal_area": equal_area, "ieee13": ieee13, "short_circuit": short_circuit, "voltage_collapse": voltage_collapse,
}  # fmt: skip


def run_all(names: list[str] | None = None) -> tuple[list[Comparison], dict[str, float]]:
    results, seconds = [], {}
    for name in names or BENCHMARKS:
        start = time.perf_counter()
        results += BENCHMARKS[name]()
        seconds[name] = time.perf_counter() - start
    return results, seconds
