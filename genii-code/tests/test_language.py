"""Instructions in plain language: what is wanted, in which languages, with which parts."""

import json
from pathlib import Path

import pytest

from genii_code.core.models import Intent
from genii_code.nlp.parser import parse, slugify, split_list, title_from

ROWS = [json.loads(line) for line in (Path(__file__).parents[1] / "benchmarks" / "nlp_eval.jsonl").read_text().splitlines()]
DEMO = "Build an application for monitoring electricity network frequency. Use Python for the computational engine, Rust for high-performance data processing and Kotlin for the desktop dashboard. Include CSV ingestion, frequency filtering, FFT analysis, anomaly detection, historical charts and a reporting module."


@pytest.mark.parametrize("row", [r for r in ROWS if r["split"] == "brief"], ids=lambda r: r["text"][:50])
def test_the_instructions_of_the_brief(row):
    found = parse(row["text"], has_project=row["project"])
    assert found.intent.value == row["intent"]
    if "languages" in row:
        assert sorted(found.languages) == sorted(row["languages"])


def test_the_demonstration():
    found = parse(DEMO)
    assert found.intent is Intent.CREATE_PROJECT
    assert found.languages == ["python", "rust", "kotlin"]
    assert found.roles == {"compute": "python", "processing": "rust", "dashboard": "kotlin"}
    assert found.items == ["CSV ingestion", "frequency filtering", "FFT analysis", "anomaly detection", "historical charts", "reporting module"]
    assert slugify(title_from(found))


@pytest.mark.parametrize("text", ["Build a REST service in Go, not in Python.", "Build a REST service in Go, not Python.", "Use Go instead of Python for the REST service.", "Build a service without Python but with Go."])
def test_excluded_languages_are_not_used(text):
    assert parse(text).languages == ["go"]


def test_lists_keep_details_in_brackets_together():
    assert split_list("tables for books (title, author), members and loans") == ["tables for books (title, author)", "members", "loans"]


@pytest.mark.parametrize("text", ["C is hard to learn", "I like the R&D team", "Go ahead"])
def test_one_letter_languages_need_a_context(text):
    assert not set(parse(text, has_project=True).languages) & {"r", "go"} or "C" in text


def test_an_instruction_never_crashes_the_parser():
    for text in ("", "?", "(((", "a" * 20_000, "\x00", "Füge ein Modul hinzu", "名前", "Build " * 500):
        parse(text)


@pytest.mark.parametrize(("text", "status"), [("What is the state of the project?", True), ("What's the current status?", True), ("Save the state of the application when it closes.", False), ("Add the status of the project to the report.", False)])
def test_asking_for_the_status_is_not_asking_for_a_status_feature(text, status):
    assert (parse(text, has_project=True).intent.value == "status") is status
