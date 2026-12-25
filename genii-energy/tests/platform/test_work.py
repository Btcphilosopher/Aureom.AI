"""Studies, scenarios, conversations, reports and the queue."""

from __future__ import annotations

import csv
import io
import threading
import time
from collections import Counter
from datetime import timedelta

import pytest

from genii_energy.db import tables as t
from genii_energy.db.base import now
from genii_energy.db.repository import Repository
from genii_energy.jobs import queue


def run(p, study, model_id=None, **inputs):
    r = p.post("/runs", json={"study": study, "inputs": inputs, "model_id": model_id})
    assert r.status_code == 202, r.text
    return p.get(f"/runs/{r.json()['id']}").json()


def test_a_run_is_a_complete_record(admin, model_id):
    r = run(admin, "grid.power_flow", model_id)
    assert (r["state"], r["status"], r["verdict"]) == ("done", "ok", "pass")
    x = r["result"]
    assert x["engine"]["name"] and x["engine"]["version"] and x["software"] and x["model_digest"] == r["model_digest"]
    assert x["mode"] == "simulation" and x["synthetic"] is True and x["limitations"]
    assert r["verdict_by_validation"]["status"] == "pass"
    assert x["inputs"]["load_percent"] == 100, "defaults are recorded too"


def test_failures_say_why(admin, model_id):
    assert admin.post("/runs", json={"study": "nothing.here"}).status_code == 404
    assert admin.post("/runs", json={"study": "grid.power_flow"}).status_code == 422
    assert admin.post("/runs", json={"study": "grid.power_flow", "model_id": model_id, "inputs": {"load_percent": -1}}).status_code == 422
    assert admin.post("/runs", json={"study": "grid.power_flow", "model_id": model_id, "inputs": {"nonsense": 1}}).status_code == 422
    empty = admin.post("/models", json={"name": "Empty"}).json()["model"]["id"]
    r = run(admin, "grid.power_flow", empty)
    assert r["state"] == "failed" and r["error"] and r["result"] is None


def test_a_collapsed_network_is_not_a_result(admin, model_id):
    r = run(admin, "grid.power_flow", model_id, load_percent=300)
    assert r["verdict"] != "pass"
    assert admin.get(f"/models/{model_id}").json()["version"]["maturity"] != "simulated"


def test_comparison(admin, model_id):
    a, b = run(admin, "grid.power_flow", model_id), run(admin, "grid.power_flow", model_id, load_percent=110)
    c = admin.get(f"/runs/compare?ids={a['id']},{b['id']}").json()
    assert c["inputs"] == [{"input": "load_percent", "values": {a["id"]: 100, b["id"]: 110}}]
    losses = next(x for x in c["rows"] if x["label"].startswith("Losses"))
    assert losses["values"][b["id"]] > losses["values"][a["id"]]


def test_scenario_leaves_the_model_alone(admin, model_id):
    made = admin.post("/scenarios", json={"model_id": model_id, "name": "Heavy", "study": "grid.power_flow", "inputs": {"load_percent": 105}, "operations": [{"op": "add", "kind": "bus", "values": {"name": "Spare", "v_nom_kv": 33}}]})
    assert made.status_code == 201, made.text
    r = admin.post(f"/scenarios/{made.json()['id']}/run").json()
    full = admin.get(f"/runs/{r['id']}").json()
    assert full["state"] == "done" and full["result"]["inputs"]["load_percent"] == 105
    model = admin.get(f"/models/{model_id}").json()
    assert model["version"]["number"] == 1 and full["model_digest"] != model["version"]["digest"]
    assert model["version"]["maturity"] != "simulated", "the changed model passed, not this one"
    assert len(admin.get(f"/scenarios?model_id={model_id}").json()[0]["runs"]) == 1


def test_export(admin, model_id):
    r = run(admin, "grid.power_flow", model_id)
    assert admin.get(f"/runs/{r['id']}/export").json()["study"] == "grid.power_flow"
    rows = list(csv.reader(io.StringIO(admin.get(f"/runs/{r['id']}/export?format=csv").content.decode("utf-8-sig"))))
    assert ["# Synthetic model", "yes"] in rows and len(rows) > 20


def test_formulas_stay_text():
    from genii_energy.api.runs import _safe

    assert [_safe(x) for x in ("=1+1", "+cmd", "-2", "@x", "ok", 3, None, -2.5)] == ["'=1+1", "'+cmd", "'-2", "'@x", "ok", 3, None, -2.5]


def test_report_columns_have_room_for_their_words():
    from genii_energy.reports.build import share

    least, full = [40.0, 55.0, 20.0], [160.0, 50.0, 22.0]
    for width in (120.0, 180.0, 400.0):
        got = share(least, full, width)
        assert sum(got) == pytest.approx(width) and all(g >= a for g, a in zip(got, least, strict=True))
    assert sum(share(least, full, 60.0)) == pytest.approx(60.0)


def test_report(admin, model_id):
    r = run(admin, "grid.power_flow", model_id)
    made = admin.post("/reports", json={"title": "Report <script>alert(1)</script>", "run_ids": [r["id"]]}).json()
    listed = admin.get("/reports").json()[0]
    assert listed["state"] == "done" and listed["id"] == made["id"]
    page = admin.get(f"/reports/{made['id']}/html")
    assert b"<script>alert" not in page.content and "sandbox" in page.headers["content-security-policy"]
    assert b"synthetic" in page.content.lower()
    assert admin.get(f"/reports/{made['id']}/pdf").content[:5] == b"%PDF-"


def test_conversation_edits_the_model(admin):
    talk = admin.post("/conversations", json={}).json()["id"]
    last = None
    for text in ("Create a 100 MW solar farm", "Add a 40 MW battery", "Assume four hours of storage", "Connect it to a 132 kV substation"):
        assert admin.post(f"/conversations/{talk}/messages", json={"text": text}).status_code == 202
        last = admin.get(f"/conversations/{talk}/messages").json()[-1]
        assert last["state"] == "done", last["error"]
    model = admin.get(f"/models/{last['model_id']}").json()
    parts = model["version"]["document"]["components"].values()
    battery = next(c for c in parts if c["kind"] == "storage")
    assert (battery["p_discharge_mw"], battery["e_mwh"]) == (40, 160)
    assert any(c["kind"] == "bus" and c["v_nom_kv"] == 132 for c in parts)
    assert model["version"]["number"] == 4 and last["reply"]


def test_conversation_fills_the_empty_model_that_is_open(admin, app):
    model = admin.post("/models", json={"name": "Fenland"}).json()["model"]["id"]
    talk = admin.post("/conversations", json={"model_id": model}).json()["id"]
    first = admin.post(f"/conversations/{talk}/messages", json={"text": "Create a 100 MW solar farm"}).json()
    done = admin.get(f"/conversations/{talk}/messages").json()[-1]
    assert (done["model_id"], done["version"]) == (model, 2)
    assert admin.get(f"/models/{model}").json()["version"]["document"]["name"] == "Fenland"
    assert {"questions", "problems", "operations", "stages"} <= set(done["detail"])
    with app.state.db.session() as s:  # While a turn runs, its details are absent, never in part.
        s.get(t.ChatMessage, first["id"]).detail = {"stages": []}
    assert admin.get(f"/conversations/{talk}/messages").json()[-1]["detail"] is None


def test_an_answer_is_never_invented(admin):
    """Text that asks for a result that no engine produced gets no numbers."""
    talk = admin.post("/conversations", json={}).json()["id"]
    say = lambda: (admin.post(f"/conversations/{talk}/messages", json={"text": "Tell me what the grid frequency was yesterday at noon"}), admin.get(f"/conversations/{talk}/messages").json()[-1])[1]  # noqa: E731
    m = say()
    assert m["state"] == "done" and not m["runs"] and m["reply"].startswith("I have no measured frequency") and "Hz" not in m["reply"]
    noon = (now() - timedelta(days=1)).replace(hour=12, minute=0, second=0, microsecond=0)
    body = {"time": "t", "value": "v", "name": "Substation frequency", "quantity": "frequency", "unit": "Hz", "source": "Recorder 7"}
    admin.post("/series/import", files={"file": ("f.csv", f"t,v\n{noon.isoformat()},49.97\n{(noon + timedelta(minutes=30)).isoformat()},50.02\n")}, data=body)
    m = say()
    assert "49.97 Hz at 12:00 UTC" in m["reply"] and "Recorder 7" in m["reply"] and not m["runs"]


def test_control_centre(admin):
    model = admin.post("/models", json={"template": "british_region"}).json()["model"]["id"]
    before = admin.get(f"/control-centre/simulation?model_id={model}").json()
    assert before["frames"] is None and before["mode"] == "simulation"
    run(admin, "demand.forecast", model, horizon_hours=24, method="seasonal_naive")
    assert admin.get(f"/control-centre/simulation?model_id={model}").json()["forecast"] is None, "a national forecast says nothing about this system"
    run(admin, "demand.forecast", model, horizon_hours=24, method="seasonal_naive", scope="model")
    assert admin.get(f"/control-centre/simulation?model_id={model}").json()["forecast"]
    r = run(admin, "generation.dispatch", model, hours=24)
    f = admin.get(f"/control-centre/simulation?model_id={model}").json()
    frames = f["frames"]
    assert f["run"]["id"] == r["id"] and f["synthetic"] and len(frames["index"]) == 24
    for i in range(24):
        supply = sum(v[i] for v in frames["groups"].values())
        assert supply + frames["unserved"][i] == pytest.approx(frames["demand"][i] + frames["electrolysis"][i], abs=max(2.0, 0.03 * frames["demand"][i])), "supply meets demand up to network losses"
    measured = admin.get("/control-centre/measured?mode=live").json()
    assert measured["series"] == [] and measured["connected"] == []


def test_simulated_series_never_count_as_measured(admin):
    r = run(admin, "demand.forecast")
    assert admin.post(f"/runs/{r['id']}/series").status_code == 201
    stored = admin.get("/series").json()
    assert stored and {s["mode"] for s in stored} == {"simulation"}
    for mode in ("live", "historical"):
        assert admin.get(f"/control-centre/measured?mode={mode}").json()["series"] == []
    body = {"time": "t", "value": "v", "name": "Mine", "quantity": "demand", "unit": "MW", "source": "my meter", "mode": "live"}
    assert admin.post("/series/import", files={"file": ("a.csv", "t,v\n2026-01-01T00:00Z,1\n")}, data=body).status_code == 422, "nobody can declare data live"


@pytest.fixture
def many(app, admin):
    """A queue of small jobs that nobody has started."""
    app.state.settings.inline = False
    ids = [admin.post("/runs", json={"study": "carbon.pathway"}).json()["id"] for _ in range(12)]
    return ids


def test_each_job_is_done_once(app, admin, many):
    db, settings, taken, lock = app.state.db, app.state.settings, Counter(), threading.Lock()

    def worker(name: str) -> None:
        while job := queue.claim(db, name, settings.lease_seconds):
            with lock:
                taken[job[0]] += 1
            app.state.runner.do(*job, name)

    threads = [threading.Thread(target=worker, args=(f"w{i}",)) for i in range(4)]
    [x.start() for x in threads]
    [x.join(120) for x in threads]
    assert len(taken) == 12 and set(taken.values()) == {1}
    assert {admin.get(f"/runs/{i}").json()["state"] for i in many} == {"done"}


def test_work_of_a_dead_worker_is_taken_over(app, many):
    db = app.state.db
    job = queue.claim(db, "first", 60)
    with db.session() as s:
        s.get(t.Job, job[0]).lease_until = now().replace(year=2020)
    second = {queue.claim(db, "second", 60)[0] for _ in range(12)}
    assert job[0] in second
    assert not queue.renew(db, job[0], "first", 60), "the first one no longer owns it"
    queue.finish(db, job[0], "first")
    with db.session() as s:
        assert s.get(t.Job, job[0]).state == "running", "nor can it end it"


def test_cancelled_run_stays_cancelled(app, admin, many):
    assert admin.post(f"/runs/{many[0]}/cancel").status_code == 200
    from genii_energy.jobs.worker import work

    work(app.state.settings, threading.Event(), once=True)
    states = [admin.get(f"/runs/{i}").json()["state"] for i in many]
    assert states[0] == "cancelled" and set(states[1:]) == {"done"}


def test_live_channel(app, admin, join):
    second = admin.post("/organisations", json={"name": "South"}).json()["id"]
    with admin.http.websocket_connect("/api/ws") as ws:
        assert ws.receive_json()["topic"] == "hello"
        time.sleep(0.6)
        with app.state.db.session() as s:
            Repository(s, second, None, "x").changed("model", "of-the-other")
        admin.post("/models", json={"name": "Seen"})
        event = ws.receive_json()
        assert event["topic"] == "model" and event["id"] != "of-the-other"


def test_live_channel_needs_a_session_and_the_right_site(app, admin):
    from fastapi.testclient import TestClient
    from starlette.websockets import WebSocketDisconnect

    with pytest.raises(WebSocketDisconnect), TestClient(app).websocket_connect("/api/ws") as ws:
        ws.receive_json()
    with pytest.raises(WebSocketDisconnect), admin.http.websocket_connect("/api/ws", headers={"origin": "https://evil.example"}) as ws:
        ws.receive_json()


def test_migrations_match_the_tables(app):
    from genii_energy.db.migrate import downgrade, drift, upgrade

    assert drift(app.state.db) == []
    downgrade(app.state.db, "base")
    upgrade(app.state.db)
    assert drift(app.state.db) == []


def test_a_worker_does_not_outlive_its_server(tmp_path):
    import os
    import subprocess
    import sys

    env = {**os.environ, "GENII_ENERGY_HOME": str(tmp_path), "GENII_ENERGY_DATABASE": f"sqlite:///{tmp_path / 'w.db'}"}
    subprocess.run([sys.executable, "-m", "genii_energy.cli", "migrate"], env=env, check=True, timeout=90, capture_output=True)
    gone = subprocess.run([sys.executable, "-m", "genii_energy.cli", "worker", "--parent", "4000000"], env=env, timeout=90, capture_output=True, text=True)
    assert gone.returncode == 0, gone.stderr
