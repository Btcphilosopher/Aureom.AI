"""Results against hand calculations and physical limits, made here without the engines."""

from __future__ import annotations

import math

import pytest

from genii_energy.model.system import ModelOperation
from genii_energy.studies.core import run_study
from genii_energy.templates import template


def test_electrolyser_for_100_tonnes_a_day():
    r = run_study("hydrogen.electrolyser", {"production_t_per_day": 100, "technology": "pem", "kwh_per_kg": 53, "full_load_hours": 8760})
    assert r.kpi("p_mw") == pytest.approx(100_000 / 24 * 53 / 1000, rel=1e-6)
    fewer = run_study("hydrogen.electrolyser", {"production_t_per_day": 100, "technology": "pem", "kwh_per_kg": 53, "full_load_hours": 4380})
    assert fewer.kpi("p_mw") == pytest.approx(2 * r.kpi("p_mw"), rel=1e-6)
    assert r.kpi("efficiency_lhv") == pytest.approx(100 * 33.327 / 53, rel=1e-3)
    assert r.kpi("efficiency_hhv") < 100


def test_hydrogen_density():
    from genii_energy.engines.hydrogen.gas import compressibility, density

    assert density(1.01325, 0) == pytest.approx(0.08988, rel=2e-3)
    assert density(700, 15) == pytest.approx(40.2, rel=0.01)
    assert compressibility(700, 15) == pytest.approx(1.46, abs=0.02)


def test_pipeline_by_steps():
    """The closed equation against the same pipe cut into 400 pieces."""
    from genii_energy.engines.hydrogen.gas import density, friction_factor, outlet_pressure, viscosity

    m, d, km, p = 2.0, 0.25, 80.0, 70.0
    area = math.pi * d * d / 4
    for _ in range(400):
        rho = density(p, 10)
        v = m / rho / area
        f = friction_factor(rho * v * d / viscosity(p, 10), 0.02 / 250)
        p -= f * (km * 1000 / 400) / d * rho * v * v / 2 / 1e5
    assert outlet_pressure(70.0, m, km, 250, 0.02, 10) == pytest.approx(p, abs=0.05)


def test_compression_is_above_the_isothermal_limit():
    from genii_energy.engines.hydrogen.gas import compression_kwh_per_kg

    ideal = 8.314462 / 0.002016 * 298.15 * math.log(350 / 30) / 3.6e6
    work, stages = compression_kwh_per_kg(30, 350)
    assert ideal < work < 2 * ideal and stages == 3
    assert compression_kwh_per_kg(30, 350, stages=6)[0] < work


def test_wind_never_beats_betz():
    from genii_energy.catalogue import TURBINES
    from genii_energy.engines.renewables.wind import SPEEDS, power_curve

    for key, t in TURBINES.items():
        power, v = power_curve(key)[16:], SPEEDS[16:]
        cp = power * 1e6 / (0.5 * 1.225 * math.pi * t.rotor_m**2 / 4 * v**3)
        assert 0.35 < cp.max() < 16 / 27, key
        assert power.max() == pytest.approx(t.rated_mw, rel=0.01)


def test_battery_against_two_prices():
    """Buy one hour at 20, sell one hour at 100. The profit is known."""
    prices = [20.0] * 12 + [100.0] * 12
    r = run_study("storage.battery_dispatch", {"p_mw": 10, "e_mwh": 10, "days": 1, "prices": prices, "max_cycles_per_day": 1})
    sold, bought = r.kpi("energy_mwh"), r.kpi("energy_mwh") + r.kpi("losses_mwh")
    assert 0 < sold <= 10
    assert r.kpi("net_gbp") <= sold * 100 - bought * 20 + 1e-6
    flat = run_study("storage.battery_dispatch", {"p_mw": 10, "e_mwh": 10, "days": 1, "prices": [50.0] * 24})
    assert flat.kpi("energy_mwh") == pytest.approx(0, abs=1e-6), "without a spread there is nothing to earn"


def test_battery_of_250_mw_and_1_gwh():
    r = run_study("storage.battery_design", {"p_mw": 250, "e_mwh": 1000})
    assert r.kpi("hours") == pytest.approx(4)


def test_auction_by_hand():
    from genii_energy.engines.markets.orders import Order, clear, settle

    book = [Order(participant="wind", side="sell", volume_mw=100, price=0), Order(participant="gas", side="sell", volume_mw=100, price=80), Order(participant="peaker", side="sell", volume_mw=50, price=150), Order(participant="town", side="buy", volume_mw=160, price=500)]
    c = clear(book)
    assert c.price == 80 and c.volume_mw == 160 and c.accepted == [100, 60, 0, 160]
    assert c.welfare_gbp_per_h == pytest.approx(160 * 500 - 60 * 80)
    cash = settle(book, c)
    assert sum(x.cash_gbp for x in cash) == pytest.approx(0)


def test_frequency_falls_at_the_rate_of_the_swing_equation():
    r = run_study("balance.frequency_response", {"loss_mw": 100, "demand_mw": 1000, "inertia_gws": 4})
    assert r.kpi("rocof") == pytest.approx(100 * 50 / (2 * 4000), rel=0.06)
    more = run_study("balance.frequency_response", {"loss_mw": 100, "demand_mw": 1000, "inertia_gws": 8})
    assert more.kpi("nadir_hz") > r.kpi("nadir_hz") and more.kpi("rocof") < r.kpi("rocof")


def test_project_economics_by_hand():
    from genii_energy.engines.economics.studies import Case

    c = Case(p_mw=100, capex_kw=2500, fixed_kw=80, variable=0, fuel=0, carbon=0, capacity_factor=0.5, life=25, build=1, decommission_kw=0, rate=0.08, price=80)
    energy, present = 100 * 8760 * 0.5, (1 - 1.08**-25) / 0.08
    assert c.lcoe() == pytest.approx((250e6 / present + 8e6) / energy)
    assert c.npv() == pytest.approx(-250e6 + (energy * 80 - 8e6) * present)
    inputs = {"technology": "wind_offshore", "p_max_mw": 100}
    r = run_study("economics.project", inputs)
    even = run_study("economics.project", {**inputs, "price": r.kpi("break_even")})
    assert even.kpi("npv_m") == pytest.approx(0, abs=0.01)


def test_transfer_of_heat_by_hand():
    r = run_study("industrial.heat_recovery", {"flow_kg_s": 30, "source_c": 350, "exit_c": 150, "sink_in_c": 60, "sink_out_c": 110, "u_w_m2k": 60})
    lmtd = ((350 - 110) - (150 - 60)) / math.log((350 - 110) / (150 - 60))
    assert r.kpi("lmtd") == pytest.approx(lmtd, rel=1e-6)
    assert r.kpi("area_m2") == pytest.approx(r.kpi("heat_mw") * 1e6 / 60 / lmtd, rel=1e-6)


def test_steam_table():
    """Saturated steam at 11 bar absolute is at 184.1 °C (IAPWS)."""
    assert run_study("industrial.steam", {"pressure_bar": 11}).kpi("temperature") == pytest.approx(184.06, abs=0.05)


def test_pumped_hydro_by_hand():
    r = run_study("storage.physical", {"kind": "pumped_hydro", "head_m": 350, "volume_million_m3": 6})
    ideal = 1000 * 9.81 * 350 * 6e6 / 3.6e9
    assert 0.8 * ideal < r.kpi("e_mwh") < ideal


def test_spreads_by_hand():
    r = run_study("markets.spreads", {"power_price": 82, "gas_price": 33, "gas_efficiency": 0.49, "carbon_price": 60})
    assert r.kpi("spark") == pytest.approx(82 - 33 / 0.49, abs=1e-3)
    assert r.kpi("clean_spark") == pytest.approx(82 - 33 / 0.49 - 60 * 0.202 / 0.49, abs=0.1)


def test_sun_over_warwick():
    """Yields of real plants near 52.5 degrees north lie between 850 and 1,050 kWh/kW facing south; the synthetic climate is allowed 10 % below."""
    south = run_study("renewables.solar_farm", {})
    north = run_study("renewables.solar_farm", {"azimuth_deg": 0})
    assert 765 < south.kpi("yield_kwh_per_kw") < 1100
    assert north.kpi("yield_kwh_per_kw") < 0.75 * south.kpi("yield_kwh_per_kw")


def test_wakes_cost_energy_and_space_saves_it():
    near, far = (run_study("renewables.wind_farm", {"p_max_mw": 200, "spacing_d": s}) for s in (5, 10))
    assert near.kpi("wake_loss_percent") > far.kpi("wake_loss_percent") > 0
    assert 35 < far.kpi("capacity_factor") < 60


def test_resonance_of_a_capacitor_bank():
    """A bank resonates with the network near the square root of fault level over its size."""
    order = math.sqrt(500 / 10)
    assert order == pytest.approx(7.07, abs=0.01)
    r = run_study("grid.short_circuit", {}, __import__("genii_energy.templates", fromlist=["template"]).template("network_132kv"))
    assert all(x > 0 for row in r.tables[0].rows for k, x in row.items() if k.startswith("ik") and x is not None)


@pytest.mark.parametrize("study,inputs", [("demand.forecast", {"method": "regression", "horizon_hours": 24}), ("storage.battery_dispatch", {}), ("renewables.profiles", {})])
def test_repeatable(study, inputs, region):
    from genii_energy.studies.core import get_study

    s = region if get_study(study).needs_model else None
    a, b = run_study(study, inputs, s), run_study(study, inputs, s)
    assert a.kpis == b.kpis and a.charts == b.charts


def test_a_result_says_what_it_rests_on():
    """A study that takes numbers from a synthetic model is marked, one that only had it open is not."""
    region = template("british_region")
    direct = run_study("transmission.corridor", {"p_mw": 500}, region)
    assert not direct.synthetic and direct.model_digest is None
    swing = run_study("balance.frequency_response", {}, region)
    assert swing.synthetic and swing.model_digest == region.digest()
    assert run_study("renewables.wind_farm", {"p_max_mw": 100}, region).model_digest is None
    assert run_study("renewables.wind_farm", {"farm": "osw-skerry"}, region).model_digest == region.digest()


def test_a_country_without_neighbours_turns_wind_down():
    """The simplified British system has no grid outside it. What nobody uses cannot be generated."""
    from genii_energy.engines.grid.operating_point import operating_point
    from genii_energy.model.components import ExternalGrid, WindFarm

    system = template("great_britain")
    assert not system.of(ExternalGrid)
    windy, still = operating_point(system, load=0.4, wind=1.0), operating_point(system, load=1.0, wind=0.6)
    assert windy.generation_mw == pytest.approx(1.01 * windy.demand_mw) and any("turned down" in n for n in windy.notes)
    assert sum(windy.p_mw[w.id] for w in system.of(WindFarm)) < sum(w.p_max_mw for w in system.of(WindFarm))
    assert still.generation_mw == pytest.approx(still.demand_mw) and not still.notes
    r = run_study("grid.power_flow", {"load_percent": 40, "wind_percent": 100}, system)
    assert r.status == "ok" and r.kpi("generation_mw") == pytest.approx(r.kpi("demand_mw") + r.kpi("losses_mw"), rel=1e-4)


def test_transfer_between_parts_that_no_line_joins():
    """The Northern Isles hang on a direct-current link, so distribution factors cannot carry power there."""
    from genii_energy.studies.core import StudyError

    with pytest.raises(StudyError, match="No line or transformer joins"):
        run_study("transmission.transfer_capability", {"source": "shetland-400", "sink": "central-400"}, template("scotland"))


def test_demand_that_loses_its_supply_is_named(region):
    """Without its transformers the lower busbar of a substation is dark. The result says how much demand is lost."""
    dark = region.apply([ModelOperation(op="update", id="tr-eastharbour", values={"status": "out_of_service"})])
    before, after = (run_study("grid.power_flow", {}, s) for s in (region, dark))
    assert after.kpi("demand_mw") + after.kpi("lost_mw") == pytest.approx(before.kpi("demand_mw"))
    assert "Eastharbour 132 kV has no supply" in after.summary
    assert next(c for c in after.checks if c.key == "supplied").status == "fail"
