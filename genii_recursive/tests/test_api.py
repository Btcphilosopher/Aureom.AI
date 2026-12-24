"""The API shows what the engine does, and only to those who may see it."""

from __future__ import annotations

import asyncio
import json
import os
import threading
import time

import pytest
from fastapi.testclient import TestClient

from genii_recursive.api.routes import create_app
from genii_recursive.memory.reasoning_memory import ReasoningMemory
from genii_recursive.tests.conftest import Script
from genii_recursive.tests.test_recursion import RIGHT, TICKETS, WRONG, other

BODY = {"text": TICKETS.text, "domain": "mathematics", "answer_kind": "number", "profile": "recursive"}


@pytest.fixture
def client(make_engine, settings):
    engine = make_engine(Script(direct=WRONG, improvement=RIGHT), other(), memory=ReasoningMemory(settings.memory))
    with TestClient(create_app(settings, engine), base_url="http://127.0.0.1:8430") as client:
        yield client


def finished(client, body=BODY) -> dict:
    run_id = client.post("/v1/runs", json=body).raise_for_status().json()["id"]
    for _ in range(100):
        record = client.get(f"/v1/runs/{run_id}").json()
        if record["status"] != "running":
            return record
        time.sleep(0.05)
    raise AssertionError("the run did not end")


def test_a_run_from_start_to_answer(client):
    record = finished(client)
    assert record["synthesis"]["answer"] == "100"
    listed = client.get("/v1/runs").json()
    assert listed[0]["id"] == record["id"]
    assert (listed[0]["answer"], listed[0]["cycles"]) == ("100", 1)


def test_the_graph_stands_for_the_record(client):
    """Every node of the graph is something the record contains."""
    record = finished(client)
    graph = client.get(f"/v1/runs/{record['id']}/graph").json()
    root = record["nodes"][record["root_id"]]
    by_kind: dict[str, list] = {}
    for node in graph["nodes"]:
        by_kind.setdefault(node["kind"], []).append(node)
    assert {n["id"] for n in by_kind["candidate"]} == {c["id"] for c in root["candidates"]}
    assert {n["id"]: n["state"] for n in by_kind["branch"]} == {b["id"]: b["state"] for b in root["branches"]}
    assert len(by_kind["critique"]) == sum(i["critique"] is not None for i in root["iterations"])
    assert by_kind["synthesis"][0]["label"] == "100"
    known = {n["id"] for n in graph["nodes"]}
    assert all(e["source"] in known and e["target"] in known for e in graph["edges"])
    # Nothing is shown as working once the run is over.
    assert not any(n["activity"] for n in graph["nodes"])


def test_activity_in_the_graph_is_a_model_call_that_is_running(make_engine, settings):
    """The model is held up on purpose. As long as it is, and no longer, the graph shows that it is at work."""
    engine = make_engine(Script(direct=RIGHT), other())
    adapter = engine.models.get("generator")
    reply, go_on = adapter.generate, threading.Event()

    async def held_up(request):
        await asyncio.to_thread(go_on.wait, 20)
        return await reply(request)

    adapter.generate = held_up
    with TestClient(create_app(settings, engine), base_url="http://127.0.0.1:8430") as client:
        run = client.post("/v1/runs", json=BODY).json()["id"]

        def at_work() -> dict[str, list[str]]:
            return {n["kind"]: n["activity"] for n in client.get(f"/v1/runs/{run}/graph").json()["nodes"] if n["activity"]}

        until = time.monotonic() + 10
        while not at_work() and time.monotonic() < until:
            time.sleep(0.02)
        assert at_work() == {"branch": ["generator: reasoning"]}
        assert client.get(f"/v1/runs/{run}").json()["status"] == "running"
        go_on.set()
        while client.get(f"/v1/runs/{run}").json()["status"] == "running" and time.monotonic() < until:
            time.sleep(0.02)
        assert at_work() == {}
        assert client.get(f"/v1/runs/{run}").json()["status"] == "finished"


def test_a_run_can_be_cancelled(make_engine, settings):
    engine = make_engine(Script(direct=RIGHT), other())

    asked = threading.Event()

    async def endless(request):
        asked.set()
        await asyncio.sleep(3600)

    engine.models.get("generator").generate = endless
    with TestClient(create_app(settings, engine), base_url="http://127.0.0.1:8430") as client:
        run = client.post("/v1/runs", json=BODY).json()["id"]
        assert asked.wait(10)
        assert client.post(f"/v1/runs/{run}/cancel").json() == {"cancelled": True}
        until = time.monotonic() + 10
        while (record := client.get(f"/v1/runs/{run}").json())["status"] == "running" and time.monotonic() < until:
            time.sleep(0.02)
        assert record["status"] == "cancelled"
        # Nothing failed, so nothing may be shown as failed.
        states = {n["kind"]: n["state"] for n in client.get(f"/v1/runs/{run}/graph").json()["nodes"]}
        assert states["problem"] == "cancelled" and "failed" not in states.values()
        assert client.post(f"/v1/runs/{run}/cancel").json() == {"cancelled": False}


def test_events_can_be_followed_and_resumed(client):
    record = finished(client)
    url = f"/v1/runs/{record['id']}/events"
    lines = client.get(url).text.split("\n\n")
    events = [json.loads(block.split("data: ")[1]) for block in lines if block.startswith("id:")]
    assert [e["kind"] for e in (events[0], events[-1])] == ["run_started", "run_finished"]
    assert "event: end" in lines[-2]
    rest = client.get(url, headers={"Last-Event-ID": str(events[-3]["sequence"])}).text
    assert rest.count("id: ") == 2


def test_candidates_can_be_inspected_and_compared(client):
    record = finished(client)
    first, second = record["nodes"][record["root_id"]]["iterations"]
    view = client.get(f"/v1/runs/{record['id']}/candidates/{second['candidate_id']}").json()
    assert view["is_best"]
    assert view["accepted"]
    assert any("14 - 8" in i["evidence"] for i in view["critique"]["issues"])
    both = client.get(f"/v1/runs/{record['id']}/compare", params={"a": first["candidate_id"], "b": second["candidate_id"]}).json()
    assert both["same_answer"] is False
    assert any(name == "arithmetic" for name, *_ in both["checks"])
    assert any(line.startswith("-") for line in both["difference"])


def test_memory_can_be_searched(client):
    finished(client)
    found = client.get("/v1/memory", params={"q": "how many theatre tickets for adults"}).json()
    assert found[0]["kind"] == "verified"
    assert found[0]["answer"] == "100"


def test_status_names_the_parts_in_use(client):
    status = client.get("/v1/status").json()
    assert status["models"] == {"generator": "small", "critic": "other", "verifier": "other"}
    assert status["separate_verifier"] is True
    assert status["memory"] == "sqlite"
    assert status["calibrated"] is False


@pytest.mark.parametrize(
    "change",
    [{"text": ""}, {"profile": "magic"}, {"max_iterations": 1000}, {"unknown_field": 1}, {"dataset": {"a": [1, 2], "b": [1]}}],
)
def test_bad_requests_are_refused(client, change):
    assert client.post("/v1/runs", json=BODY | change).status_code == 422


def test_limits_cannot_be_raised(client, settings):
    record = finished(client, BODY | {"max_tokens": 10**9})
    assert record["budget"]["max_tokens"] == settings.budget.max_tokens


def test_what_does_not_exist_is_not_found(client):
    assert client.get("/v1/runs/run_none").status_code == 404
    assert client.get("/v1/runs/run_none/events").status_code == 404
    assert client.post("/v1/runs/run_none/cancel").status_code == 404
    record = finished(client)
    assert client.get(f"/v1/runs/{record['id']}/candidates/none").status_code == 404


def test_web_pages_cannot_use_it(client):
    assert client.post("/v1/runs", json=BODY, headers={"Origin": "https://example.com"}).status_code == 403
    assert client.get("/v1/runs", headers={"Host": "rebound.example.com"}).status_code == 403


def test_a_token_is_asked_for(make_engine, settings, monkeypatch):
    settings.api.host = "0.0.0.0"  # noqa: S104
    with pytest.raises(ValueError, match="GENII_RECURSIVE_TOKEN"):
        create_app(settings)
    monkeypatch.setenv("GENII_RECURSIVE_TOKEN", "let-me-in")
    with TestClient(create_app(settings, make_engine(Script()))) as client:
        assert client.get("/health").status_code == 200
        assert client.get("/v1/runs").status_code == 401
        assert client.get("/v1/runs", headers={"Authorization": "Bearer wrong"}).status_code == 401
        assert client.get("/v1/runs", headers={"Authorization": "Bearer let-me-in"}).status_code == 200


def test_the_examples_are_valid_requests(client):
    from genii_recursive.api.schemas import RunRequest

    examples = client.get("/v1/examples").json()
    assert {e["domain"] for e in examples} == {"mathematics", "programming", "science", "analytical"}
    for example in examples:
        RunRequest.model_validate({k: v for k, v in example.items() if k in RunRequest.model_fields}).problem()


def shape(value) -> object:
    """The fields of a reply, without their values."""
    if isinstance(value, dict):
        return {k: shape(v) for k, v in value.items() if v is not None}
    if isinstance(value, list):
        return [shape(value[0])] if value else []
    return None


def test_the_dashboard_is_tested_against_current_replies(client, request):
    """The dashboard's tests read replies stored in its resources. They have to look like what the API sends today.

    After a change of the API: GENII_WRITE_REPLIES=1 pytest tests/test_api.py -k current_replies
    """
    record = finished(client)
    run, first, second = record["id"], *(i["candidate_id"] for i in record["nodes"][record["root_id"]]["iterations"])
    replies = {
        "record": record,
        "graph": client.get(f"/v1/runs/{run}/graph").json(),
        "comparison": client.get(f"/v1/runs/{run}/compare", params={"a": first, "b": second}).json(),
        "runs": client.get("/v1/runs").json(),
        "status": client.get("/v1/status").json(),
        "memory": client.get("/v1/memory", params={"q": "how many theatre tickets for adults"}).json(),
        "events": client.get(f"/v1/runs/{run}/events").text,
        "benchmarks": client.get("/v1/benchmarks").json()[:1],
    }
    folder = request.path.parents[1] / "dashboard" / "src" / "test" / "resources"
    if os.environ.get("GENII_WRITE_REPLIES"):
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "replies.json").write_text(json.dumps(replies, indent=1) + "\n", encoding="utf-8")
    stored = json.loads((folder / "replies.json").read_text(encoding="utf-8"))
    for name in ("graph", "comparison", "runs", "status", "memory"):
        assert shape(stored[name]) == shape(replies[name]), name
    if replies["benchmarks"]:
        assert shape(stored["benchmarks"]) == shape(replies["benchmarks"])
    assert stored["record"].keys() == record.keys()
