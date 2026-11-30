import json
import time

import pytest

from aureom_cgi.engine import protocol as P
from aureom_cgi.engine.client import COMPLETED, EngineError, StaleResultError


# ------------------------------------------------------------ protocol
def test_request_envelope_requires_identity_and_valid_params():
    req = P.make_request("rq_1", "pr_x", 3, "debug_sleep", {"seconds": 0.1})
    wire = req.to_wire()
    assert wire["protocol"] == P.PROTOCOL and wire["scene_revision"] == 3 and wire["operation"] == "debug_sleep"
    assert P.parse_request(json.loads(json.dumps(wire))) == req
    for bad in ({"request_id": ""}, {"project_id": None}, {"scene_revision": -1}, {"scene_revision": True}):
        w = {**wire, **bad}
        with pytest.raises(P.ProtocolError):
            P.parse_request(w)
    with pytest.raises(P.ProtocolError) as e:
        P.make_request("rq", "pr", 0, "format_disk", {})
    assert e.value.code == P.E_UNKNOWN_OP
    with pytest.raises(P.ProtocolError) as e:
        P.make_request("rq", "pr", 0, "render_preview", {"scene": {}, "output_path": "x", "samples": 0})
    assert e.value.code == P.E_INVALID
    with pytest.raises(P.ProtocolError):
        P.parse_request({**wire, "protocol": "aureom.engine/0"})


def test_marker_framing_separates_log_text_from_messages():
    msg = P.reply(P.RESULT, P.make_request("rq", "pr", 1, "hello", {}), data={"ok": 1})
    line = P.encode(msg, marker=True)
    assert P.decode_worker_line(line) == msg
    assert P.decode_worker_line(b"Fra:1 Mem:8.3M | Sample 3/16\n") is None
    with pytest.raises(P.ProtocolError):
        P.decode_worker_line(P.MARKER + "{not json")


# ------------------------------------------------------------ client lifecycle (fake worker)
def test_ack_result_lifecycle_and_noise_tolerance(fake_client_factory):
    c = fake_client_factory(allow_debug=True)
    c.start()
    h = c.submit("debug_sleep", {"seconds": 0.05}, "pr_a", 1, staleness="none")
    assert h.state in ("submitted", "acknowledged")
    assert h.wait(10) and h.state == COMPLETED and h.result == {"slept": 0.05}
    assert h.acknowledged_at is not None and h.acknowledged_at <= h.finished_at


def test_stale_results_are_rejected_not_applied(fake_client_factory):
    rev = {"pr_a": 5}
    c = fake_client_factory(allow_debug=True, revision_provider=lambda pid: rev.get(pid))
    c.start()
    delivered = []
    h = c.submit("debug_sleep", {"seconds": 0.3}, "pr_a", 5, on_done=lambda h: delivered.append(h.state))
    time.sleep(0.05)
    rev["pr_a"] = 6                                   # the document moved on
    assert h.wait(10)
    assert h.state == "stale" and delivered == ["stale"] and c.stale_rejections == 1
    h2 = c.submit("debug_sleep", {"seconds": 0.01}, "pr_other", 1)
    h2.wait(10)
    assert h2.state == "stale"                        # result for a project that is not open
    h3 = c.submit("debug_sleep", {"seconds": 0.01}, "pr_a", 6)
    h3.wait(10)
    assert h3.state == COMPLETED
    import threading
    threading.Timer(0.1, lambda: rev.__setitem__("pr_a", 7)).start()
    with pytest.raises(StaleResultError):
        c.call("debug_sleep", {"seconds": 0.4}, "pr_a", 6, staleness="scene")


def test_failures_are_typed(fake_client_factory):
    c = fake_client_factory()
    c.start()
    with pytest.raises(EngineError) as e:
        c.call("debug_crash", {}, "pr", 0)           # debug ops refused without --allow-debug-ops
    assert e.value.code == P.E_UNSUPPORTED
    with pytest.raises(EngineError) as e:
        c.call("render_preview", {"scene": {}, "output_path": "/tmp/x.png"}, "pr", 0)
    assert e.value.code == P.E_UNSUPPORTED            # fake worker does not implement it


def test_worker_crash_fails_inflight_and_restarts(fake_client_factory):
    statuses = []
    c = fake_client_factory(allow_debug=True, status_sink=lambda s, i: statuses.append(s))
    c.start()
    pid = c.pid
    crash = c.submit("debug_crash", {}, "pr", 0, staleness="none")
    slow = c.submit("debug_sleep", {"seconds": 5}, "pr", 0, staleness="none")     # queued behind the crash
    assert crash.wait(10) and slow.wait(10)
    assert crash.state == "lost" and slow.state == "lost"
    assert slow.error["code"] == P.E_WORKER_EXITED
    assert c.wait_ready(20)
    deadline = time.time() + 10
    while "restarted" not in statuses and time.time() < deadline:
        time.sleep(0.02)                   # status is emitted just after readiness
    assert c.pid != pid and c.restarts == 1 and "crashed" in statuses and "restarted" in statuses
    assert c.call("debug_sleep", {"seconds": 0.01}, "pr", 0)["slept"] == 0.01


def test_restart_budget_is_bounded(fake_client_factory):
    statuses = []
    c = fake_client_factory(allow_debug=True, max_restarts=2, status_sink=lambda s, i: statuses.append(s))
    c.start()
    for _ in range(3):
        assert c.wait_ready(20)
        c.submit("debug_crash", {}, "pr", 0).wait(10)
    time.sleep(0.5)
    assert "gave_up" in statuses and c.restarts == 2


def test_cancellation(fake_client_factory):
    c = fake_client_factory(allow_debug=True)
    c.start()
    h = c.submit("debug_sleep", {"seconds": 30}, "pr", 0, staleness="none")
    time.sleep(0.2)
    c.cancel(h)
    assert h.wait(5) and h.state == "cancelled"
    assert c.call("debug_sleep", {"seconds": 0.01}, "pr", 0)       # worker still healthy


def test_timeout_cancels_cooperatively_and_restart_replaces_worker(fake_client_factory):
    c = fake_client_factory(allow_debug=True)
    c.start()
    pid = c.pid
    with pytest.raises(EngineError) as e:
        c.call("debug_sleep", {"seconds": 3}, "pr", 0, timeout=0.2)
    assert e.value.code == P.E_TIMEOUT
    assert c.pid == pid                    # the worker honoured the cancel, so it was kept
    pending = c.submit("debug_sleep", {"seconds": 30}, "pr", 0, staleness="none")
    c.restart(reason="test")               # used when a worker stops responding
    assert pending.wait(5) and pending.state == "lost"
    assert c.wait_ready(20) and c.pid != pid
    assert c.call("debug_sleep", {"seconds": 0.01}, "pr", 0)["slept"] == 0.01
