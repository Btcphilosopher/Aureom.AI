"""Published test systems and textbook examples."""

from __future__ import annotations

import math

import pytest

from genii_energy.engines.generation.studies import lambda_dispatch
from genii_energy.engines.grid.harmonics import operating_time
from genii_energy.engines.planning.transmission import garver
from genii_energy.studies.core import run_study


@pytest.fixture(scope="module")
def benchmarks():
    return run_study("system.benchmarks", {})


def test_published_networks(benchmarks):
    """IEEE 14-bus, WSCC 9-bus (flow and critical clearing time), IEEE 13-node feeder, equal area, faults, collapse."""
    rows = benchmarks.table("values")
    assert len(rows) >= 50 and {r["case"] for r in rows} >= {"IEEE 14-bus", "WSCC 9-bus", "IEEE 13-node feeder"}
    wrong = [f"{r['case']} {r['quantity']}: {r['computed']} against {r['reference']}" for r in rows if not r["ok"]]
    assert not wrong


def test_wood_and_wollenberg_example_3a():
    """Three units, 850 MW: 393.2, 334.6 and 122.2 MW at 9.148 per MWh."""
    units = [(561, 7.92, 0.001562, 150, 600), (310, 7.85, 0.00194, 100, 400), (78, 7.97, 0.00482, 50, 200)]
    out, lam = lambda_dispatch(units, 850)
    assert out == pytest.approx([393.2, 334.6, 122.2], abs=0.05) and lam == pytest.approx(9.148, abs=0.001)


def test_wood_and_wollenberg_example_3b_limits():
    """With cheaper coal, unit 1 runs at its limit of 600 MW, and the others share the rest at 8.576 per MWh."""
    units = [(459, 6.48, 0.00128, 150, 600), (310, 7.85, 0.00194, 100, 400), (78, 7.97, 0.00482, 50, 200)]
    out, lam = lambda_dispatch(units, 850)
    assert out == pytest.approx([600, 187.1, 62.9], abs=0.1) and lam == pytest.approx(8.576, abs=0.001)


def test_garver_six_bus():
    """Garver 1970: 200 with the generation given, 110 when it may be chosen."""
    fixed, free = garver(False), garver(True)
    assert fixed.ok and round(fixed.cost) == 200
    assert free.ok and round(free.cost) == 110


@pytest.mark.parametrize("curve,multiple,seconds", [("standard_inverse", 10, 2.97), ("very_inverse", 10, 1.50), ("extremely_inverse", 10, 0.808), ("standard_inverse", 2, 10.03)])
def test_iec_60255_curves(curve, multiple, seconds):
    assert operating_time(curve, 1.0, multiple) == pytest.approx(seconds, rel=0.005)


def test_power_flow_agrees_with_a_second_solver(region):
    r = run_study("grid.power_flow", {}, region)
    assert next(c for c in r.checks if c.key == "independent").status == "pass"


def test_power_flow_conserves_power(region):
    r = run_study("grid.power_flow", {}, region)
    assert r.kpi("generation_mw") + r.kpi("external_mw") == pytest.approx(r.kpi("demand_mw") + r.kpi("losses_mw"), abs=1e-3)


def test_two_bus_line_by_hand():
    """A short line, solved with the quadratic for the receiving voltage."""
    from genii_energy.engines.transmission.lines import transfer, two_port

    r, x, v, p, q = 4.0, 20.0, 132.0, 60.0, 60 * math.tan(math.acos(0.95))
    got = transfer(two_port(r / 50, x / 50, 0, 50, v), p, 0.95, v)
    b = 2 * (r * p + x * q) - v**2
    vr = math.sqrt((-b + math.sqrt(b * b - 4 * (r**2 + x**2) * (p**2 + q**2))) / 2)
    assert got.v_receiving_pu * v == pytest.approx(vr, rel=1e-6)
    assert got.loss_mw == pytest.approx(r * (p**2 + q**2) / vr**2, rel=1e-6)


def test_long_line_by_hand():
    """A lossless line at its surge impedance load keeps a flat voltage and turns by beta l."""
    from genii_energy.engines.transmission.lines import transfer, two_port

    tp = two_port(0, 0.3, 12, 300, 400)
    got = transfer(tp, tp.sil_mw if hasattr(tp, "sil_mw") else 400**2 / math.sqrt(0.3 / (2 * math.pi * 50 * 12e-9)), 1.0, 400)
    beta = math.sqrt(0.3 * 2 * math.pi * 50 * 12e-9)
    assert got.v_receiving_pu == pytest.approx(1.0, abs=1e-4) and got.angle_deg == pytest.approx(math.degrees(beta * 300), abs=0.02)


def test_bundled_line_parameters_by_hand():
    """Four conductors in a square, with a geometric mean distance of 10 m between the phases."""
    r = run_study("transmission.line_parameters", {"v_kv": 400, "phase_spacing_m": 10, "conductor_diameter_mm": 28.6, "subconductors": 4, "bundle_spacing_m": 0.5})
    gmd, radius = 10, 0.0143
    s = 0.5
    bundle = lambda x: 1.0905 * (x * s**3) ** 0.25  # noqa: E731
    assert r.kpi("x") == pytest.approx(2 * math.pi * 50 * 2e-7 * math.log(gmd / bundle(0.7788 * radius)) * 1000, rel=0.02)
    assert r.kpi("c") == pytest.approx(2 * math.pi * 8.854e-12 / math.log(gmd / bundle(radius)) * 1e12, rel=0.02)
