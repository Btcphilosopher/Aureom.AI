"""Instructions in words, read by rules. No language model is needed for any of these."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from genii_energy.nlp import measured
from genii_energy.nlp.compiler import Session
from genii_energy.nlp.pipeline import STAGES, Pipeline, follow
from genii_energy.nlp.quantities import quantities
from genii_energy.templates import template


def talk(*lines, system=None):
    """Every turn of a conversation. Studies are left out where only the model matters."""
    s, turns = Session(system=system), []
    for line in lines:
        turn = Pipeline().run(line, s)
        s = follow(s, turn)
        turns.append(turn)
    return turns


def parts(turn, kind):
    return [c for c in turn.system.components.values() if c.kind == kind]


def test_the_conversation_of_the_specification():
    a, b, c, d = talk("Model a 100 MW solar farm", "Add a 40 MW battery", "Assume four hours of storage", "Connect it to a 132 kV substation")
    assert parts(a, "solar_farm")[0].p_ac_mw == 100
    assert parts(b, "storage")[0].p_discharge_mw == 40 and b.plan.assumptions, "the energy was assumed, and it is said"
    assert parts(c, "storage")[0].e_mwh == 160
    assert {o.id for o in c.plan.operations} == {parts(c, "storage")[0].id}, "only the battery changed"
    assert parts(c, "solar_farm") == parts(a, "solar_farm")
    battery = parts(d, "storage")[0]
    fed = d.system.get(battery.bus)
    linked = [x for x in parts(d, "transformer") if battery.bus in (x.bus_hv, x.bus_lv)]
    assert fed.v_nom_kv == 132 or any(132 in (d.system.get(x.bus_hv).v_nom_kv, d.system.get(x.bus_lv).v_nom_kv) for x in linked) or any(x.v_nom_kv == 132 for x in parts(d, "bus"))
    assert d.plan.assumptions or d.plan.questions, "what was not said is named"


@pytest.mark.parametrize("text,study", [
    ("Show the voltage profile across this electricity network", "grid.power_flow"), ("Calculate the transmission losses for 500 MW of electricity", "transmission.corridor"),
    ("Calculate the electrolyser capacity required to produce 100 tonnes of hydrogen per day", "hydrogen.electrolyser"), ("Forecast British electricity demand for the next 48 hours", "demand.forecast"),
    ("Compare the economics of nuclear, offshore wind and gas generation", "economics.compare"), ("Simulate a prolonged period of low wind generation", "balance.scenario"),
    ("Optimise our battery dispatch against electricity market prices", "storage.battery_dispatch"), ("Model the impact of connecting a new industrial facility to the grid", "transmission.connection_impact"),
    ("Calculate the cost of transporting hydrogen through a 100 km pipeline", "hydrogen.pipeline"),
])  # fmt: skip
def test_instructions_of_the_specification(text, study):
    seen = []

    def execute(id_, inputs, system):
        from genii_energy.studies.core import StudyError

        seen.append((id_, inputs))
        raise StudyError("not run in this test")

    Pipeline(execute=execute).run(text, Session(system=template("british_region")))
    assert seen[0][0] == study
    if "100 km" in text:
        assert seen[0][1]["length_km"] == 100
    if "500 MW" in text:
        assert seen[0][1]["p_mw"] == 500
    if "48 hours" in text:
        assert seen[0][1]["horizon_hours"] == 48


@pytest.mark.parametrize("text,expected", [
    ("Model a 400 MW offshore wind farm connected to the British electricity grid", {"wind_farm": 1, "external_grid": 1}), ("Simulate a 132 kV distribution network", {"load": 1}),
    ("Design a battery storage facility with 250 MW of power and 1 GWh of capacity", {"storage": 1}), ("Build a 250 MW, 1 GWh battery facility", {"storage": 1}),
    ("Model a hydrogen production plant using surplus renewable electricity", {"electrolyser": 1}), ("Design a 500 MW PEM hydrogen production facility connected to an offshore wind farm", {"electrolyser": 1, "wind_farm": 1}),
    ("Design a 20 MW industrial microgrid with 15 MW solar, 5 MW battery storage and a grid connection", {"load": 1, "solar_farm": 1, "storage": 1, "external_grid": 1}),
    ("Design an integrated electricity and hydrogen network for Scotland", {"electrolyser": 1, "wind_farm": 1, "hydrogen_pipeline": 1}),
])  # fmt: skip
def test_models_of_the_specification(text, expected):
    turn = talk(text)[0]
    for kind, least in expected.items():
        assert len(parts(turn, kind)) >= least, kind
    assert turn.reply and not turn.plan.problems


@pytest.mark.parametrize("text,studies", [
    ("What happens if we lose the Northmoor to Midvale line?", ["grid.contingency"]), ("What if the Northmoor–Midvale 275 kV line trips?", ["grid.contingency"]),
    ("What happens if we lose the nuclear station?", ["grid.contingency", "balance.frequency_response"]), ("Which lines are overloaded if we lose any circuit?", ["grid.contingency"]),
    ("What happens if we lose a line?", ["grid.contingency"]), ("What happens if we lose 150 MW?", ["balance.frequency_response"]), ("What if the largest unit trips?", ["balance.frequency_response"]),
    ("Which transformer is most loaded?", ["grid.power_flow"]), ("Run the power flow without the battery", []), ("What happens if the Northmoor to Nowhere line trips?", []),
])  # fmt: skip
def test_questions_about_outages(text, studies):
    """The named component is the one taken out. A name that fits none or several is asked about, not ignored."""
    turn = talk(text, system=template("british_region"))[0]
    assert [r.study for r in turn.results] == studies
    if "Northmoor" in text and studies:
        assert "Northmoor–Midvale 275 kV" in turn.reply
    if not studies:
        assert "Which one?" in turn.reply or "There is no" in turn.reply


@pytest.mark.parametrize("text", ["Sell 50 MW of electricity on the market now", "Buy 100 allowances", "Place an order for 20 MWh of baseload power"])
def test_no_trade_is_made(text):
    turn = talk(text, system=template("british_region"))[0]
    assert "does not trade" in turn.reply and not turn.results and not turn.plan.operations


def test_kinds_are_listed_and_only_those():
    system = template("british_region")
    turn = talk("Which generators are in the model?", system=system)[0]
    assert "Eastharbour nuclear station" in turn.reply and "Skerry Bank offshore wind farm" in turn.reply and "275 kV" not in turn.reply
    assert "Midvale 132 kV" in talk("List the busbars", system=system)[0].reply


def test_a_study_uses_the_model_that_the_same_sentence_made():
    """The battery got two assumed hours in the model. The study must not assume other hours."""
    first, again, larger = talk("Design a 20 MW industrial microgrid with 15 MW solar, 5 MW battery storage and a grid connection", "Simulate the microgrid when the grid fails", "Simulate the microgrid with a 10 MW battery")
    assert first.results[0].kpis == again.results[0].kpis
    battery = parts(first, "storage")[0]
    assert battery.e_mwh == 2 * battery.p_discharge_mw and first.results[0].model_digest == first.system.digest()
    assert larger.results[0].kpis != first.results[0].kpis and any("except for" in x for x in larger.results[0].assumptions)


def test_sizes_are_taken_as_said():
    turn = talk("Design a 20 MW industrial microgrid with 15 MW solar, 5 MW battery storage and a grid connection")[0]
    assert parts(turn, "solar_farm")[0].p_ac_mw == 15 and parts(turn, "storage")[0].p_discharge_mw == 5
    assert sum(x.p_mw for x in parts(turn, "load")) == pytest.approx(20)
    turn = talk("Build a 250 MW, 1 GWh battery facility")[0]
    assert (parts(turn, "storage")[0].p_discharge_mw, parts(turn, "storage")[0].e_mwh) == (250, 1000)


def test_twelve_stages_in_order():
    turn = talk("Add a 40 MW battery")[0]
    assert [s.name for s in turn.stages] == list(STAGES) and len(STAGES) == 12


def test_references_and_undo():
    turns = talk("Add a 50 MW wind farm", "Double it", "Rename it to Hilltop", "Remove Hilltop")
    assert parts(turns[1], "wind_farm")[0].p_max_mw == pytest.approx(100)
    assert parts(turns[2], "wind_farm")[0].name == "Hilltop"
    assert not parts(turns[3], "wind_farm")
    assert talk("Undo that")[0].plan.undo


@pytest.mark.parametrize("text", ["What is the capital of France?", "Write me a poem", "asdf qwer", "Sell 50 MW of electricity on the market now"])
def test_what_is_not_understood_changes_nothing(text):
    turn = talk(text, system=template("british_region"))[0]
    assert not turn.changed
    assert turn.reply


def test_an_impossible_change_is_refused():
    system = template("british_region")
    turn = talk("Set the capacity of Vale battery to -50 MW", system=system)[0]
    assert not turn.changed and turn.system.digest() == system.digest()
    assert "discharge power must be greater than 0" in turn.reply


@pytest.mark.parametrize("text,value,unit", [("1 GWh", 1, "GWh"), ("four hours", 4, "h"), ("2.5 million tonnes", 2.5e6, "t"), ("132 kV", 132, "kV"), ("1,500 MW", 1500, "MW"), ("£80/MWh", 80, "GBP/MWh"), ("20 %", 20, "%")])
def test_quantities(text, value, unit):
    q = quantities(text)[0]
    assert q.value == pytest.approx(value) and (q.unit == unit or unit in str(q))


NOW = datetime(2026, 5, 10, 15, 20, tzinfo=UTC)


@pytest.mark.parametrize("text,quantity", [
    ("what is the grid frequency right now?", "frequency"), ("what was the electricity price yesterday at 6 pm", "price"), ("show me today's carbon intensity", "carbon_intensity"), ("how high is demand at the moment", "demand"),
    ("simulate the demand of today", None), ("what is the frequency after losing the nuclear unit now", None), ("optimise our battery against today's prices", None), ("what does the battery cost", None), ("add a load now", None), ("show the voltage of our network now", None),
])  # fmt: skip
def test_questions_about_measurements(text, quantity):
    assert measured.asked(text.lower()) == quantity


def test_the_moment_meant():
    at = lambda text: measured.moment(text, NOW)  # noqa: E731
    assert at("yesterday at noon") == datetime(2026, 5, 9, 12, tzinfo=UTC)
    assert at("yesterday at 6:30 pm") == datetime(2026, 5, 9, 18, 30, tzinfo=UTC)
    assert at("right now") is None
