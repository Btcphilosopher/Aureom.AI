import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from gridfreq import contract
from gridfreq.api import create_app
from gridfreq.store import HistoryStore
from gridfreq.synthetic import generate


@pytest.fixture(scope="module")
def client():
    store = HistoryStore()
    store.append(generate(1800, 10.0, seed=4)[0])
    with TestClient(create_app(store)) as client:
        yield client


def test_status_reports_extent_and_backend(client):
    status = client.get("/api/v1/status").json()
    assert status["readings"] == 18_000 - 120
    assert status["backend"] in {"rust", "numpy"}


def test_series_is_reduced_but_keeps_extremes(client):
    full = client.get("/api/v1/series", params={"points": 5000}).json()
    small = client.get("/api/v1/series", params={"points": 50}).json()
    assert len(small["low"]) == len(small["time_ns"]) == 50
    assert min(v for v in small["low"] if v) == min(v for v in full["low"] if v)


def test_period_is_respected(client):
    status = client.get("/api/v1/status").json()
    start = status["first_ns"] + 60 * 10**9
    series = client.get("/api/v1/series", params={"start_ns": start, "end_ns": start + 60 * 10**9}).json()
    assert series["start_ns"] == start
    assert series["end_ns"] == start + 60 * 10**9


def test_events_can_be_filtered(client):
    everything = client.get("/api/v1/events").json()
    spikes = client.get("/api/v1/events", params={"kind": "spike"}).json()
    assert 0 < len(spikes) < len(everything)
    assert {e["kind"] for e in spikes} == {"spike"}


@pytest.mark.parametrize(("format", "start"), [("markdown", "# "), ("html", "<!doctype html>"), ("json", "{")])
def test_report_formats(client, format, start):
    assert client.get("/api/v1/report", params={"format": format}).text.startswith(start)


def test_import_stores_readings_and_explains_rejections():
    with TestClient(create_app(HistoryStore())) as client:
        assert client.get("/api/v1/series").status_code == 404
        result = client.post("/api/v1/import", content="timestamp,frequency\n0,@{nominal}\n1,oops\n2,@{nominal}\n").json()
        assert result["stored"] == 2
        assert result["report"]["malformed"] == 1
        assert client.post("/api/v1/import", content="nonsense").status_code == 422
        assert client.get("/api/v1/status").json()["readings"] == 2


def test_published_contract_matches_the_implementation():
    directory = Path(__file__).resolve().parents[2] / "contract"
    if not directory.exists():
        pytest.skip("contract/ has not been generated: run python -m gridfreq.contract contract")
    for name, content in contract.build().items():
        if name == "openapi.json":
            continue
        published = json.loads((directory / name).read_text())
        assert _approx(published, content), f"contract/{name} is out of date: run python -m gridfreq.contract contract"


def _approx(a, b) -> bool:
    if isinstance(a, float) or isinstance(b, float):
        return a is not None and b is not None and a == pytest.approx(b, rel=1e-6, abs=1e-12)
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_approx(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(map(_approx, a, b))
    return a == b
