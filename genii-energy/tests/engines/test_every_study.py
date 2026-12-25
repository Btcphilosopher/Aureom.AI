"""What holds for every study: it runs with its defaults and with its first example, and its record is complete."""

from __future__ import annotations

import json
import math
import re

import pytest

from genii_energy.agents import AGENTS
from genii_energy.agents.core import examine, handovers
from genii_energy.nlp.matching import fill, rank
from genii_energy.nlp.quantities import quantities
from genii_energy.studies.core import StudyError, StudyResult, load_engines, run_study
from genii_energy.templates import template

STUDIES = load_engines()


DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
WHEN = re.compile(r"\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}(:\d{2})?(\.\d+)?(Z|\+00:00)?)?$")


def numbers(x):
    if isinstance(x, dict):
        for v in x.values():
            yield from numbers(v)
    elif isinstance(x, list | tuple):
        for v in x:
            yield from numbers(v)
    elif isinstance(x, float):
        yield x


@pytest.mark.parametrize("key", STUDIES)
def test_defaults(key, region):
    s = STUDIES[key]
    system = region if s.needs_model else None
    if key in ("markets.clear",):
        system = region
    before = region.digest()
    r = run_study(key, {}, system)
    assert region.digest() == before, "a study never changes the model"
    assert r.status == "ok", (r.status, r.summary)
    assert r.summary and r.kpis and r.checks and r.engine.name and r.engine.method
    assert r.limitations or r.assumptions, "every calculation has limits, and says so"
    body = r.model_dump_json()
    assert StudyResult.model_validate_json(body).kpis == r.kpis
    assert all(math.isfinite(x) for x in numbers(json.loads(body))), "no number is infinite or undefined"
    for chart in r.charts:
        assert chart.y_label and all(len(t.values) == len(chart.x) for t in chart.traces), chart.title
        assert all(WHEN.match(x) for x in chart.x if isinstance(x, str) and DAY.match(x)), f"{chart.title}: {chart.x[0]} is no complete time"
    for table in r.tables:
        assert {c.key for c in table.columns} <= {k for row in table.rows for k in row} | ({c.key for c in table.columns} if not table.rows else set()), table.title
    assert examine(r, system).usable
    for h in handovers(r, system, {key}):
        assert h.study in STUDIES and rank(h.instruction)[0].study.id == h.study, h.instruction


@pytest.mark.parametrize("key,text", [(k, e) for k, s in STUDIES.items() for e in s.examples])
def test_examples_select_their_study(key, text):
    assert rank(text)[0].study.id == key


@pytest.mark.parametrize("key", [k for k, s in STUDIES.items() if any(quantities(e) for e in s.examples)])
def test_quantities_of_examples_are_used(key):
    s = STUDIES[key]
    for text in s.examples:
        found = quantities(text)
        if any(q.unit for q in found):
            assert fill(s, text, found).inputs, text


def test_every_study_has_an_agent_and_every_agent_studies():
    assert {s.agent for s in STUDIES.values()} <= set(AGENTS)
    assert len(AGENTS) == 16
    assert all(a.studies for a in AGENTS.values())


def test_references_exist(region):
    for r in [run_study("grid.power_flow", {}, region)]:
        assert set(r.data["buses"]) <= set(region.components) and set(r.data["branches"]) <= set(region.components)


def test_every_reference_system_is_sound():
    from genii_energy.model.validation import validate
    from genii_energy.templates import TEMPLATES

    for key in TEMPLATES:
        s = template(key)
        assert not [f for f in validate(s) if f.level == "error"], key
        if key != "empty":
            assert s.synthetic


OTHERS = ("network_132kv", "scotland", "great_britain")
NOT_THERE = {("network_132kv", "generation.economic_dispatch"), ("network_132kv", "hydrogen.network"), ("great_britain", "hydrogen.network"), ("network_132kv", "grid.transient_stability")}
"""Studies of something the system does not have. They say so instead of calculating."""


@pytest.mark.parametrize("name", OTHERS)
@pytest.mark.parametrize("key", [k for k, s in load_engines().items() if s.needs_model])
def test_other_reference_systems(name, key):
    """What works on one network must work on a small one, on one in separate parts and on one without neighbours."""
    if (name, key) in NOT_THERE:
        with pytest.raises(StudyError):
            run_study(key, {}, template(name))
        return
    r = run_study(key, {}, template(name))
    assert r.status == "ok" and r.summary, r.summary
    keys = {c.key for c in r.checks}
    assert {"validation.finite", "validation.physical"} <= keys
    trusted = {"validation.finite", "validation.physical", "balance", "independent"}  # The rest judge the network, not the calculation.
    assert not [c for c in r.checks if c.status == "fail" and c.key in trusted], r.checks
