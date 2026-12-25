"""The interpreter that asks Claude, against recorded answers. The model proposes commands; engines make every number."""

from __future__ import annotations

import json

import httpx2 as httpx
import pytest

from genii_energy.nlp.claude import ClaudeInterpreter, LanguageModelError
from genii_energy.nlp.compiler import Session
from genii_energy.nlp.pipeline import Pipeline, follow
from genii_energy.studies.core import run_study

EMPTY = {"asset": "", "target": "", "to": "", "field": "", "mode": "set", "quantities": [], "settings": [], "text": ""}


def step(do, **k):
    return {**EMPTY, "do": do, **k}


def interpreter(*steps, status=200, stop="end_turn", text=None, prose=""):
    import anthropic

    asked = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(json.loads(request.content))
        if status != 200:
            return httpx.Response(status, json={"type": "error", "error": {"type": "api_error", "message": "x"}})
        wants_steps = "format" in asked[-1].get("output_config", {})
        body = (text if text is not None else json.dumps({"steps": list(steps)})) if wants_steps else prose
        return httpx.Response(200, json={"id": "msg_1", "type": "message", "role": "assistant", "model": "m", "content": [{"type": "text", "text": body}], "stop_reason": stop, "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1}})

    client = anthropic.Anthropic(api_key="test", base_url="https://api.example", max_retries=0, http_client=anthropic.DefaultHttpxClient(transport=httpx.MockTransport(handler)))
    made = ClaudeInterpreter("a-model", client)
    made.asked = asked
    return made


def test_commands_become_the_model():
    i = interpreter(step("add", asset="offshore_wind", quantities=["400 MW"]), step("connect", target="it", to="the grid"))
    turn = Pipeline(i).run("Model a 400 MW offshore wind farm connected to the British grid", Session())
    farm = next(c for c in turn.system.components.values() if c.kind == "wind_farm")
    assert farm.p_max_mw == pytest.approx(400) and farm.offshore
    assert turn.plan.interpreter == "claude"
    sent = i.asked[0]
    assert "tools" not in sent and sent["output_config"]["format"]["type"] == "json_schema"


def test_numbers_in_an_answer_come_from_the_engine():
    i = interpreter(step("study", target="transmission.corridor", settings=[{"name": "p_mw", "value": "500 MW"}]))
    turn = Pipeline(i).run("Calculate the transmission losses for 500 MW of electricity", Session())
    direct = run_study("transmission.corridor", turn.results[0].inputs)
    assert turn.results[0].kpis == direct.kpis
    assert turn.results[0].summary.split(".")[0] in turn.reply


@pytest.mark.parametrize("prose,used", [("The corridor carries 500 MW and loses {loss} MW.", True), ("The corridor loses 77.7 MW, which is typical.", False), ("", False)])
def test_an_explanation_may_only_use_numbers_of_the_record(prose, used):
    loss = run_study("transmission.corridor", {"p_mw": 500}).kpi("loss_mw")
    prose = prose.replace("{loss}", f"{loss:.3g}")
    i = interpreter(step("study", target="transmission.corridor", settings=[{"name": "p_mw", "value": "500 MW"}]), prose=prose)
    turn = Pipeline(i).run("Calculate the transmission losses for 500 MW of electricity", Session())
    assert (turn.reply == prose) is used
    assert "77.7" not in turn.reply and "loses" in turn.reply


@pytest.mark.parametrize("broken", [{"status": 401}, {"status": 529}, {"stop": "refusal"}, {"stop": "max_tokens"}, {"text": "not json"}, {"text": '{"steps": []}'}])
def test_rules_take_over(broken):
    """When the language model fails, the same instruction is read by rules, and the record says so."""
    i = interpreter(**broken)
    with pytest.raises(LanguageModelError):
        i.interpret("Add a 40 MW battery", Session())
    turn = Pipeline(interpreter(**broken)).run("Design a battery storage facility with 250 MW of power and 1 GWh of capacity", Session())
    battery = next(c for c in turn.system.components.values() if c.kind == "storage")
    assert (battery.p_discharge_mw, battery.e_mwh) == (250, 1000)
    assert turn.plan.interpreter == "rules"
    assert turn.stages[0].status == "warning"


def test_unknown_things_are_not_accepted():
    turn = Pipeline(interpreter(step("study", target="grid.magic"))).run("Do magic", Session())
    assert not turn.results and not turn.changed


def test_text_of_the_model_is_data():
    """A name inside the model is handed over as data, outside the instruction."""
    s = Session()
    s = follow(s, Pipeline().run("Add a 40 MW battery", s))
    i = interpreter(step("ask", target="summary"))
    Pipeline(i).run("Describe the model", s)
    content = i.asked[0]["messages"][0]["content"]
    assert content.index("<instruction>") > content.index("attery")


def test_a_question_about_the_real_world():
    i = interpreter(step("ask", target="measured", to="What is the grid frequency now?"))
    turn = Pipeline(i).run("What is the grid frequency now?", Session())
    assert "I have no measured frequency" in turn.reply and not turn.results
