"""The command line, run as a user runs it."""

import json
import os
import subprocess
import sys

import pytest


@pytest.fixture
def genii(tmp_path):
    env = {**os.environ, "GENII_HOME": str(tmp_path / "home"), "GENII_PROVIDER": "none", "COLUMNS": "200", "NO_COLOR": "1"}
    env.pop("GENII_DATABASE_URL", None)

    def run(*args):
        return subprocess.run([sys.executable, "-m", "genii_code", *args], env=env, capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)

    return run


@pytest.mark.toolchain("gcc", "cmake", "ninja")
def test_from_an_instruction_to_a_tested_repository(genii, tmp_path):
    declined = genii("ask", "Create a neural network in C from scratch.")
    assert declined.returncode == 1 and "no terminal to ask on" in declined.stdout and not any((tmp_path / "home/projects").iterdir())
    made = genii("Create a neural network in C from scratch.", "--yes")  # `ask` may be left out
    assert made.returncode == 0, made.stdout + made.stderr
    assert "Completed." in made.stdout and "tests passed" in made.stdout
    slug = next((tmp_path / "home/projects").iterdir()).name
    assert json.loads((tmp_path / "home/projects" / slug / "repo/genii.json").read_text())["components"]
    assert slug in genii("projects").stdout
    status = genii("status", slug)
    assert status.returncode == 0 and "proven" in status.stdout
    question = genii("ask", "Make it more beautiful somehow.", "-p", slug)
    assert question.returncode == 3 and "Traceback" not in question.stdout + question.stderr


def test_mistakes_are_explained(genii):
    for args in (("ask", "Run the tests.", "-p", "none"), ("status", "none")):
        result = genii(*args)
        assert result.returncode == 2 and "none" in result.stdout and "Traceback" not in result.stderr


def test_languages(genii):
    listing = genii("languages")
    assert listing.returncode == 0 and "Rust" in listing.stdout and "Haskell" in listing.stdout
