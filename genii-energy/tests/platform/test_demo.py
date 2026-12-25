"""The demonstration from its request to its report. One run serves all checks, because it solves a whole system."""

from __future__ import annotations

import json

import pytest

from genii_energy.config import Settings
from genii_energy.demo import STEPS, independent
from genii_energy.studies.core import run_study
from genii_energy.templates import template
from tests.conftest import PASSWORD, Person

pytestmark = pytest.mark.xdist_group("demonstration")
"""With `--dist loadgroup` one process runs them all and the system is solved once."""


@pytest.fixture(scope="module")
def shown(tmp_path_factory):
    """The demonstration, its runs by step and a signed-in person."""
    from genii_energy.api.app import create_app

    home = tmp_path_factory.mktemp("demo")
    app = create_app(Settings(_env_file=None, database_url=f"sqlite:///{home}/test.db", home=home, inline=True, language_model="off", parallel=2))
    p = Person(app, "ada@example.org")
    assert p.post("/auth/setup", json={"organisation": "North Energy", "name": "Ada", "email": p.email, "password": PASSWORD}).status_code == 200
    asked = p.post("/demonstrations")
    assert asked.status_code == 202, asked.text
    demo = p.get(f"/demonstrations/{asked.json()['id']}").json()
    assert demo["state"] == "done", demo["error"]
    yield p, demo, {s["number"]: [p.get(f"/runs/{r}").json() for r in s["run_ids"]] for s in demo["steps"]}
    app.state.db.engine.dispose()


def kpi(run, key):
    return next(k["value"] for k in run["kpis"] if k["key"] == key)


def test_every_step_is_done_and_says_what_it_found(shown):
    _, demo, runs = shown
    assert [s["title"] for s in demo["steps"]] == [s.title for s in STEPS] and len(STEPS) == 14
    assert all(s["state"] == "done" and s["summary"] for s in demo["steps"])
    for step in (2, 3, 4, 6, 7, 8, 9, 10, 11, 12):
        for r in runs[step]:
            assert r["state"] == "done" and r["status"] == "ok" and r["demonstration_id"] == demo["id"], (step, r["study"])
            assert not [c for c in r["result"]["checks"] if c["status"] == "fail"], (step, r["study"])


def test_results_belong_to_the_stored_model(shown):
    p, demo, runs = shown
    model = p.get(f"/models/{demo['model_id']}").json()
    assert model["model"]["synthetic"]
    for r in (runs[3][0], runs[7][0], runs[12][0]):
        assert r["model_id"] == demo["model_id"] and r["result"]["model_digest"] == model["version"]["digest"]
    # The battery is worked against the prices that the dispatch found, not against prices of its own.
    price = next(c for c in runs[7][0]["result"]["charts"] if c["key"] == "price")["traces"][0]["values"]
    assert runs[8][0]["inputs"]["prices"] == pytest.approx(price, abs=0.01)


def test_the_physics_holds_together(shown):
    _, _, runs = shown
    flow = runs[3][0]
    assert kpi(flow, "generation_mw") + kpi(flow, "external_mw") == pytest.approx(kpi(flow, "demand_mw") + kpi(flow, "losses_mw"), abs=0.01)
    assert runs[5] == runs[3] == runs[14], "losses, map and diagram read step 3 and calculate nothing of their own"
    light = runs[4][0]
    assert kpi(light, "v_max_pu") > kpi(flow, "v_max_pu") and kpi(light, "losses_mw") < kpi(flow, "losses_mw")
    assert kpi(runs[6][0], "extra_cost_gbp") > 0 and kpi(runs[10][0], "extra_cost_gbp") > 0 and kpi(runs[11][0], "extra_cost_gbp") > 0
    assert 49 < kpi(runs[11][1], "nadir_hz") < 50


def test_steps_calculated_side_by_side_give_the_same_results(shown):
    """Two steps again, here and alone."""
    _, _, runs = shown
    system = template("british_region")
    for number, position, study, inputs in independent():
        if number in (3, 7):
            alone = run_study(study, inputs, system)
            for k in alone.kpis:
                assert kpi(runs[number][position], k.key) == pytest.approx(k.value, rel=1e-5, abs=1e-6), (study, k.key)


def test_the_report_holds_the_calculated_values(shown):
    p, demo, runs = shown
    page = p.get(f"/reports/{demo['report_id']}/html").text
    assert p.get(f"/reports/{demo['report_id']}/pdf").content.startswith(b"%PDF")
    for step in (3, 7, 9, 12):
        assert runs[step][0]["result"]["summary"].split(". ")[0] in page.replace("&#39;", "'"), step
    assert "synthetic" in page.lower() and "represents no real" in page
    assert json.dumps(demo)
