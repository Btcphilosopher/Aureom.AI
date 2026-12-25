"""The files under `examples` and the generated reference pages: what they promise still holds."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from genii_energy.cli import app
from genii_energy.reference import pages
from genii_energy.scenarios import load, play

ROOT = Path(__file__).parents[1]
SCENARIOS = sorted((ROOT / "examples/scenarios").glob("*.json"))
INSTRUCTIONS = sorted((ROOT / "examples/instructions").glob("*.txt"))


def test_there_are_examples():
    assert len(SCENARIOS) >= 10 and len(INSTRUCTIONS) >= 6


@pytest.mark.parametrize("path", SCENARIOS, ids=lambda p: p.stem)
def test_a_scenario_repeats(path):
    given = load(path)
    result, rows = play(given)
    assert rows and all(r.ok for r in rows), [r for r in rows if not r.ok]
    assert result.verdict == given.verdict


@pytest.mark.parametrize("path", INSTRUCTIONS, ids=lambda p: p.stem)
def test_instructions_are_carried_out(path):
    got = CliRunner().invoke(app, ["ask", "--file", str(path)])
    assert got.exit_code == 0, got.output
    refused = got.output.count("I could not match")
    assert refused == (1 if "will-not-do" in path.stem else 0), got.output


def test_a_changed_value_and_a_broken_file_are_reported(tmp_path):
    given = load(SCENARIOS[0])
    given.expected = {k: 1.01 * v + 1 for k, v in given.expected.items()}
    changed, broken = tmp_path / "changed.json", tmp_path / "broken.json"
    changed.write_text(given.model_dump_json(), encoding="utf-8")
    broken.write_text('{"title": "x", "study": "no.such"}', encoding="utf-8")
    got = CliRunner().invoke(app, ["scenario", str(changed)])
    assert got.exit_code == 1 and "FAIL" in got.output
    got = CliRunner().invoke(app, ["scenario", str(broken)])
    assert got.exit_code == 1 and "no.such" in got.output and not isinstance(got.exception, ValueError)


@pytest.mark.parametrize("name", pages())
def test_reference_pages_are_current(name):
    """After a change of a study, a component, a setting or an endpoint: `genii-energy reference`."""
    assert (ROOT / "docs/reference" / name).read_text(encoding="utf-8") == pages()[name]
