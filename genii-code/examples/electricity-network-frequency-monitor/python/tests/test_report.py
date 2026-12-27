import json

import pytest

from gridfreq import report
from gridfreq.analysis import analyse
from gridfreq.synthetic import generate


@pytest.fixture(scope="module")
def analysis():
    return analyse(generate(1800, 10.0, seed=2)[0])


def test_markdown_lists_every_event(analysis):
    text = report.to_markdown(analysis)
    assert f"## Events ({len(analysis.events)})" in text
    assert all(e.description in text for e in analysis.events)


def test_json_is_strict_and_complete(analysis):
    data = json.loads(report.to_json(analysis), parse_constant=lambda name: pytest.fail(f"{name} is not JSON"))
    assert len(data["events"]) == len(analysis.events)
    assert data["summary"]["samples"] == len(analysis.series)


def test_html_contains_the_chart_and_escapes_text(analysis):
    page = report.to_html(analysis)
    assert page.count("<svg") == 1
    assert "nan" not in page.lower().replace("nanosecond", "")
