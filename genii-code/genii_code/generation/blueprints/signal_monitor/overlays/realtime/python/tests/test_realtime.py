import asyncio
import json
import socket
import threading
import time

import numpy as np
import pytest
import uvicorn
from fastapi.testclient import TestClient

from gridfreq.api import create_app
from gridfreq.realtime import LiveMonitor, replay
from gridfreq.series import NS, FrequencySeries
from gridfreq.store import HistoryStore


def readings(values, start: float = 0.0, rate: float = 10.0):
    return [(round((start + i / rate) * NS), float(v)) for i, v in enumerate(values)]


def test_an_excursion_opens_one_alarm_and_clears_after_the_hold_time():
    monitor = LiveMonitor(HistoryStore())
    assert monitor.ingest(readings(np.full(20, @{nominal}))).alarms == []
    state = monitor.ingest(readings(np.full(20, @{nominal} - 0.3), start=2))
    alarm = next(a for a in state.alarms if a.kind == "limit_excursion")
    assert (alarm.severity, alarm.since_ns, alarm.peak) == ("warning", 2 * NS, @{nominal} - 0.3)
    assert any(a.kind == "limit_excursion" for a in monitor.ingest(readings(np.full(15, @{nominal}), start=4)).alarms), "still held"
    state = monitor.ingest(readings(np.full(20, @{nominal}), start=5.5))
    assert "limit_excursion" in {a.kind for a in state.cleared}
    assert state.alarms == []


def test_severity_and_peak_follow_the_worst_reading():
    monitor = LiveMonitor(HistoryStore())
    monitor.ingest(readings([@{nominal} - 0.3, @{nominal} - 0.7, @{nominal} - 0.4]))
    alarm = monitor.state.alarms[0]
    assert (alarm.severity, alarm.peak) == ("critical", @{nominal} - 0.7)


def test_rate_of_change_is_measured_while_it_happens():
    monitor = LiveMonitor(HistoryStore())
    state = monitor.ingest(readings(@{nominal} - 0.15 * np.arange(10) / 10))
    assert state.rocof == pytest.approx(-0.15, abs=1e-6)
    assert [a.kind for a in state.alarms] == ["rocof"]


def test_result_does_not_depend_on_how_readings_are_batched():
    values = @{nominal} - 0.4 * np.exp(-((np.arange(300) - 150) ** 2) / 2000)
    one, many = LiveMonitor(HistoryStore()), LiveMonitor(HistoryStore())
    one.ingest(readings(values))
    for i in range(300):
        many.ingest(readings(values[i : i + 1], start=i / 10))
    assert one.state.alarms == many.state.alarms
    assert one.state.rocof == many.state.rocof
    assert one.store.extent() == many.store.extent()


def test_late_and_implausible_readings_are_counted():
    monitor = LiveMonitor(HistoryStore())
    monitor.ingest(readings(np.full(10, @{nominal}), start=10))
    state = monitor.ingest([(5 * NS, @{nominal} - 0.4), (12 * NS, 0.0), (12 * NS, float("nan")), (12 * NS, @{nominal})])
    assert (state.accepted, state.late, state.rejected) == (2, 1, 2)
    assert state.alarms == [], "a late reading does not raise an alarm"
    assert monitor.store.extent()[0] == 5 * NS, "but it is part of the history"


def test_http_ingestion_feeds_the_history():
    with TestClient(create_app(HistoryStore())) as client:
        batch = {"readings": [{"time_ns": i * NS // 10, "hz": @{nominal}} for i in range(50)]}
        assert client.post("/api/v1/live/readings", json=batch).json()["accepted"] == 50
        assert client.get("/api/v1/status").json()["readings"] == 50
        assert client.post("/api/v1/live/readings", json={"readings": [{"time_ns": 1, "hz": 0}]}).status_code == 422
        assert client.post("/api/v1/live/readings", json={"readings": []}).status_code == 422


def test_subscribers_receive_each_update_in_order():
    async def scenario():
        monitor = LiveMonitor(HistoryStore())
        stream = monitor.stream()
        first = json.loads((await anext(stream)).removeprefix("data: "))
        for i in range(3):
            await asyncio.to_thread(monitor.ingest, readings([@{nominal}], start=i))
        received = [await asyncio.wait_for(anext(stream), 2) for _ in range(3)]
        await stream.aclose()
        return first["sequence"], [int(m.split("\n")[0].removeprefix("id: ")) for m in received], len(monitor._subscribers)

    assert asyncio.run(scenario()) == (0, [1, 2, 3], 0)


def test_replay_over_a_real_connection():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    app = create_app(HistoryStore())
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.02)
        series = FrequencySeries(0, 10.0, np.full(600, @{nominal}))
        assert replay(series, f"http://127.0.0.1:{port}", speed=120) == 600
        assert app.state.store.extent()[2] == 600
    finally:
        server.should_exit = True
        thread.join(5)
