"""The engine: order, branching, loops, waiting, retries, recovery, duplicates, versions and schedules."""

from __future__ import annotations

import asyncio
import os
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, ClassVar

import pytest
from sqlalchemy import select, update

from genii_automater.core.errors import Conflict, OutcomeUnknown, TransientError, ValidationFailed
from genii_automater.core.orchestrator import next_time
from genii_automater.security.permissions import Level, Scope
from genii_automater.storage.models import Automation, Execution, StepRecord, utcnow
from genii_automater.workflows import nodes
from genii_automater.workflows.builder import Builder, validate
from genii_automater.workflows.nodes import Check, Node, NodeResult, Params, StepContext
from genii_automater.workflows.recovery import apply_retention, expire_approvals, orphans
from genii_automater.workflows.scheduler import Scheduler

from .conftest import Office, steps

# --- blocks that only exist in tests ---


class NoteParams(Params):
    text: str = ""
    seconds: float = 0
    fail_times: int = 0
    how: str = "transient"


class _Recorder(Node[NoteParams]):
    params = NoteParams
    category = "Test"
    calls: ClassVar[list[str]] = []
    failures: ClassVar[dict[str, int]] = {}

    async def run(self, p: NoteParams, ctx: StepContext) -> NodeResult:
        key = f"{ctx.execution_id}:{ctx.step_key}"
        self.calls.append(p.text)
        if self.failures.get(key, 0) < p.fail_times:
            self.failures[key] = self.failures.get(key, 0) + 1
            raise {"transient": TransientError, "unknown": OutcomeUnknown, "invalid": ValidationFailed}[p.how](
                f"{p.how} failure"
            )
        await asyncio.sleep(p.seconds)
        return NodeResult({"text": p.text, "at": time.monotonic()}, undo={"text": p.text})

    async def undo(self, undo: dict[str, Any], ctx: StepContext) -> str:
        self.calls.append(f"undo {undo['text']}")
        return "taken back"


@nodes.base.register
class NoteNode(_Recorder):
    type, title, description = "test.note", "Note", "Records a call"
    calls: ClassVar[list[str]] = []
    failures: ClassVar[dict[str, int]] = {}


@nodes.base.register
class CommitNode(_Recorder):
    type, title, description = "test.commit", "Commit", "Does something that cannot be repeated"
    level, scopes, idempotent, reversible = Level.COMMIT, (Scope.EMAIL_SEND,), False, True
    calls: ClassVar[list[str]] = []
    failures: ClassVar[dict[str, int]] = {}

    def commit_key(self, p: NoteParams, ctx: StepContext) -> str | None:
        return p.text or None


@nodes.base.register
class LyingNode(_Recorder):
    type, title, description = "test.lie", "Lie", "Claims success without having done anything"
    calls: ClassVar[list[str]] = []
    failures: ClassVar[dict[str, int]] = {}

    async def verify(self, p: NoteParams, result: NodeResult, ctx: StepContext) -> list[Check]:
        return [Check("the thing is really there", False)]


@pytest.fixture(autouse=True)
def _fresh() -> None:
    for n in (NoteNode, CommitNode, LyingNode):
        n.calls.clear()
        n.failures.clear()


def note(text: str, **kw: Any) -> dict[str, Any]:
    return {"text": text, **kw}


# --- running ---


async def test_values_flow_between_steps_and_completion_is_checked(office: Office) -> None:
    b = Builder("Greeting").input("name").step("a", "test.note", params=note("Hello {{ inputs.name }}"))
    b.step("b", "test.note", params=note("{{ steps.a.text }}!")).output(text="{{ steps.b.text }}")
    b.complete_when("a greeting was made", "{{ steps.b.text }}", "contains", "{{ inputs.name }}")
    ex = await office.run(b.build(), {"name": "Mara"})
    assert ex["state"] == "completed"
    assert ex["outputs"] == {"text": "Hello Mara!"}
    assert ex["completion"]["ok"] and ex["completion"]["checks"][0]["found"] == "Hello Mara!"
    assert office.rt.audit.verify(office.org)["intact"]


async def test_a_run_whose_completion_condition_does_not_hold_has_failed(office: Office) -> None:
    b = (
        Builder("Unmet")
        .step("a", "test.note", params=note("one"))
        .complete_when("two was written", "{{ steps.a.text }}", "eq", "two")
    )
    ex = await office.run(b.build())
    assert ex["state"] == "failed"
    assert ex["error"]["code"] == "completion_not_met" and "two was written" in ex["error"]["message"]


async def test_a_step_that_does_not_check_out_fails(office: Office) -> None:
    b = Builder("Lie").step("a", "test.lie").step("b", "test.note", params=note("after")).complete_when("x", 1, "eq", 1)
    ex = await office.run(b.build())
    assert ex["state"] == "failed" and "really there" in ex["error"]["message"]
    assert NoteNode.calls == []


def test_a_workflow_without_a_completion_condition_is_refused() -> None:
    b = Builder("Open ended").step("a", "test.note")
    with pytest.raises(ValidationFailed) as err:
        b.build()
    assert "completion" in str(err.value.detail)


async def test_branches_skip_the_other_path_and_join_again(office: Office) -> None:
    b = Builder("Branch").input("amount", "number")
    b.step("check", "condition", params={"when": {"all": [{"left": "{{ inputs.amount }}", "op": "gt", "right": 1000}]}})
    b.step("big", "test.note", port="true", params=note("big"))
    b.step("small", "test.note", after="check", port="false", params=note("small"))
    b.step("end", "test.note", after=["big", "small"], params=note("end")).complete_when(
        "ended", "{{ steps.end.text }}", "eq", "end"
    )
    ex = await office.run(b.build(), {"amount": "2,500"})
    assert steps(ex) == {"check": "completed", "big": "completed", "small": "skipped", "end": "completed"}
    ex = await office.run(b.build(), {"amount": 10})
    assert steps(ex)["big"] == "skipped" and ex["state"] == "completed"


async def test_independent_steps_run_at_the_same_time(office: Office) -> None:
    b = Builder("Parallel").step("start", "test.note")
    for i in range(3):
        b.step(f"p{i}", "test.note", after="start", params=note(f"p{i}", seconds=0.5))
    b.step("end", "test.note", after=["p0", "p1", "p2"]).complete_when("done", "{{ steps.end.text }}", "eq", "")
    ex = await office.run(b.build())
    assert ex["state"] == "completed" and ex["active_seconds"] < 1.4


async def test_a_loop_runs_its_body_for_each_item_and_keeps_going_past_a_bad_one(office: Office) -> None:
    body = Builder("body").step(
        "do", "test.note", params=note("{{ item.name }}", how="invalid", fail_times="{{ item.bad }}")
    )
    b = Builder("Loop").input("people", "list")
    b.step(
        "each",
        "loop",
        params={
            "items": "{{ inputs.people }}",
            "collect": "{{ steps.do.text }}",
            "on_item_error": "continue",
            "parallel": 2,
        },
        body=body,
    )
    b.complete_when("some worked", "{{ steps.each.succeeded }}", "ge", 2)
    people = [{"name": "a", "bad": 0}, {"name": "b", "bad": 1}, {"name": "c", "bad": 0}]
    ex = await office.run(b.build(), {"people": people})
    out = next(s for s in ex["steps"] if s["key"] == "each")["output"]
    assert ex["state"] == "completed"
    assert out["results"] == ["a", "c"] and out["failed"] == 1 and out["errors"][0]["index"] == 1
    assert "each[1]/do" in steps(ex)


async def test_errors_can_be_routed_to_another_step(office: Office) -> None:
    b = Builder("Route").step("a", "test.note", params=note("x", how="invalid", fail_times=1), on_error="route")
    b.step("ok", "test.note", params=note("ok")).step(
        "sorry", "test.note", after="a", port="error", params=note("{{ steps.a.error.message }}")
    )
    b.complete_when("handled", "{{ steps.sorry.text }}", "contains", "invalid")
    ex = await office.run(b.build())
    assert ex["state"] == "completed" and steps(ex)["ok"] == "skipped"


# --- retries, timeouts, duplicates ---


async def test_transient_failures_are_retried_and_others_are_not(office: Office) -> None:
    b = (
        Builder("Retry")
        .step("a", "test.note", params=note("x", fail_times=2), retry={"attempts": 3, "delay": 0.01})
        .complete_when("done", "{{ steps.a.text }}", "eq", "x")
    )
    ex = await office.run(b.build())
    assert ex["state"] == "completed" and ex["steps"][0]["attempts"] == 3
    b = (
        Builder("No retry")
        .step("a", "test.note", params=note("x", fail_times=2, how="invalid"), retry={"attempts": 3, "delay": 0.01})
        .complete_when("done", 1, "eq", 1)
    )
    ex = await office.run(b.build())
    assert ex["state"] == "failed" and len(NoteNode.calls) == 4


async def test_a_step_that_takes_too_long_is_stopped(office: Office) -> None:
    b = (
        Builder("Slow")
        .step("a", "test.note", params=note("x", seconds=30), timeout=0.3, retry={"attempts": 1})
        .complete_when("done", 1, "eq", 1)
    )
    ex = await office.run(b.build())
    assert ex["state"] == "failed" and "longer than 0.3 seconds" in ex["error"]["message"]


def commit_flow(text: str, **kw: Any) -> Any:
    return (
        Builder("Commit")
        .step("c", "test.commit", params=note(text, **kw), retry={"attempts": 1})
        .complete_when("done", "{{ steps.c }}", "not_empty")
        .build()
    )


async def test_the_same_commitment_is_not_made_twice(office: Office) -> None:
    ex = await office.run(commit_flow("invoice 17"))
    assert ex["state"] == "waiting_approval" and CommitNode.calls == []
    ex = await office.decide(ex)
    assert ex["state"] == "completed" and CommitNode.calls == ["invoice 17"]
    again = await office.decide(await office.run(commit_flow("invoice 17")))
    assert again["state"] == "failed" and again["error"]["code"] == "duplicate_operation"
    assert CommitNode.calls == ["invoice 17"]


@pytest.mark.parametrize(("answer", "calls"), [("done", 1), ("not_done", 2)])
async def test_an_unclear_outcome_is_settled_by_a_person_not_by_repeating(
    office: Office, answer: str, calls: int
) -> None:
    ex = await office.decide(await office.run(commit_flow("pay", how="unknown", fail_times=1)))
    assert ex["state"] == "waiting_input" and len(CommitNode.calls) == 1
    ex = await office.decide(ex, who=office.operator, response={"outcome": answer})
    assert ex["state"] == "completed" and len(CommitNode.calls) == calls


async def test_a_crash_in_the_middle_of_a_commitment_is_noticed(office: Office) -> None:
    ex = await office.run(commit_flow("wire"))
    key = office.rt.approvals.list(office.org, state="pending")[0]["id"]
    office.rt.decisions.decide(office.approver, key, approve=True)
    # The process died after writing its intent and before recording a result.
    with office.rt.db.session() as s:
        from genii_automater.storage.models import CommitLedger

        s.add(
            CommitLedger(
                org_id=office.org,
                key="test.commit:wire",
                operation="test.commit",
                execution_id=ex["id"],
                step_key="c",
                state="started",
            )
        )
    office.dispatcher.dispatch(ex["id"])
    ex = await office.settle(ex["id"])
    assert ex["state"] == "waiting_input" and CommitNode.calls == []


# --- pausing, cancelling, recovering ---


async def test_pause_resume_and_cancel(office: Office) -> None:
    b = (
        Builder("Long")
        .step("a", "test.note", params=note("a", seconds=1.2))
        .step("b", "test.note", params=note("b"))
        .complete_when("done", "{{ steps.b.text }}", "eq", "b")
    )
    automation = office.orc.create(office.operator, b.build())
    ex = office.orc.start(office.operator, automation["id"])
    await asyncio.sleep(0.4)
    office.orc.pause(office.operator, ex["id"])
    ex = await office.settle(ex["id"])
    assert ex["state"] == "paused" and steps(ex) == {"a": "completed"}
    office.orc.resume(office.operator, ex["id"])
    ex = await office.settle(ex["id"])
    assert ex["state"] == "completed" and NoteNode.calls == ["a", "b"]

    ex = office.orc.start(office.operator, automation["id"])
    await asyncio.sleep(0.4)
    office.orc.cancel(office.operator, ex["id"])
    started = time.monotonic()
    ex = await office.settle(ex["id"])
    assert ex["state"] == "cancelled" and time.monotonic() - started < 1
    with pytest.raises(Conflict):
        office.orc.resume(office.operator, ex["id"])


async def test_an_interrupted_run_continues_without_repeating_finished_steps(office: Office) -> None:
    b = (
        Builder("Crash")
        .step("a", "test.note", params=note("a"))
        .step("b", "test.note", params=note("b", seconds=20))
        .complete_when("done", 1, "eq", 1)
    )
    automation = office.orc.create(office.operator, b.build())
    ex = office.orc.start(office.operator, automation["id"])
    await asyncio.sleep(0.3)
    task = next(iter(office.dispatcher._tasks.values()))
    office.engine.active[ex["id"]].stopping = "lost"  # nothing is tidied up, as when the machine loses power
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    with office.rt.db.session() as s:
        row = s.get_one(Execution, ex["id"])
        assert row.state == "running"
        row.lease_expires_at = utcnow() - timedelta(seconds=1)
        s.execute(update(StepRecord).where(StepRecord.step_key == "b").values(state="running"))
        definition = {**row.definition}
        definition["nodes"][1]["params"]["seconds"] = 0
        row.definition = definition
    assert orphans(office.rt) == [ex["id"]]
    office.dispatcher.dispatch(ex["id"])
    ex = await office.settle(ex["id"])
    assert ex["state"] == "completed" and NoteNode.calls == ["a", "b", "b"]
    assert any(e["action"] == "execution.resumed" for e in office.rt.audit.events(office.org, execution_id=ex["id"]))


async def test_a_failed_run_can_be_tried_again_from_the_failed_step(office: Office) -> None:
    b = (
        Builder("Again")
        .step("a", "test.note", params=note("a"))
        .step("b", "test.note", params=note("b", fail_times=1, how="invalid"))
        .complete_when("done", "{{ steps.b.text }}", "eq", "b")
    )
    ex = await office.run(b.build())
    assert ex["state"] == "failed"
    office.orc.resume(office.operator, ex["id"])
    ex = await office.settle(ex["id"])
    assert ex["state"] == "completed" and NoteNode.calls == ["a", "b", "b"]


async def test_two_workers_never_run_the_same_execution(office: Office) -> None:
    b = Builder("Once").step("a", "test.note", params=note("a", seconds=0.3)).complete_when("done", 1, "eq", 1)
    automation = office.orc.create(office.operator, b.build())
    ex = office.orc.start(office.operator, automation["id"], dispatch=False)
    await asyncio.gather(*(office.engine.run(ex["id"]) for _ in range(4)))
    assert NoteNode.calls == ["a"]


async def test_completed_reversible_steps_can_be_undone(office: Office) -> None:
    ex = await office.decide(await office.run(commit_flow("letter")))
    report = await office.orc.roll_back(office.approver, ex["id"])
    assert report["undone"] == 1 and CommitNode.calls == ["letter", "undo letter"]
    # Undone means it may be done again.
    ex = await office.decide(await office.run(commit_flow("letter")))
    assert ex["state"] == "completed"


# --- people ---


async def test_one_approval_can_cover_several_later_steps(office: Office) -> None:
    b = Builder("Covered").step("ok", "approval", params={"title": "Go ahead", "covers": ["c1", "c2"]})
    b.step("c1", "test.commit", params=note("first")).step("c2", "test.commit", params=note("second")).complete_when(
        "done", "{{ steps.c2.text }}", "eq", "second"
    )
    ex = await office.run(b.build())
    asked = ex["approvals"][0]
    assert asked["level"] == 4 and [s["step"] for s in asked["preview"]["steps"]] == ["c1", "c2"]
    ex = await office.decide(ex)
    assert ex["state"] == "completed" and CommitNode.calls == ["first", "second"] and len(ex["approvals"]) == 1


async def test_rejection_ends_the_run_or_follows_its_own_path(office: Office) -> None:
    ex = await office.run(commit_flow("no"))
    with pytest.raises(ValidationFailed):
        office.orc.decide(office.approver, ex["approvals"][0]["id"], approve=False)
    ex = await office.decide(ex, approve=False, reason="wrong amount")
    assert ex["state"] == "rejected" and "wrong amount" in ex["error"]["message"] and CommitNode.calls == []

    b = Builder("Routed").step("ask", "approval").step("yes", "test.note", port="approved", params=note("yes"))
    b.step("no", "test.note", after="ask", port="rejected", params=note("no: {{ steps.ask.reason }}")).complete_when(
        "decided", "{{ steps.ask.by }}", "not_empty"
    )
    ex = await office.decide(await office.run(b.build()), approve=False, reason="later")
    assert ex["state"] == "completed" and NoteNode.calls == ["no: later"]


async def test_questions_are_checked_before_the_run_goes_on(office: Office) -> None:
    b = Builder("Ask").step(
        "q", "input", params={"title": "Details", "questions": [{"name": "due", "label": "Due date", "type": "date"}]}
    )
    b.step("n", "test.note", params=note("{{ steps.q.answers.due }}")).complete_when(
        "noted", "{{ steps.n.text }}", "not_empty"
    )
    ex = await office.run(b.build())
    assert ex["state"] == "waiting_input"
    with pytest.raises(ValidationFailed):
        office.orc.decide(office.operator, ex["approvals"][0]["id"], approve=True, response={"due": "soonish"})
    ex = await office.decide(ex, who=office.operator, response={"due": "2027-03-31"})
    assert ex["state"] == "completed" and NoteNode.calls == ["2027-03-31"]


async def test_other_branches_finish_while_one_waits(office: Office) -> None:
    b = (
        Builder("Wait")
        .step("s", "test.note")
        .step("c", "test.commit", params=note("c"))
        .step("n", "test.note", after="s", params=note("free"))
        .complete_when("ok", 1, "eq", 1)
    )
    ex = await office.run(b.build())
    assert steps(ex) == {"s": "completed", "c": "waiting", "n": "completed"} and ex["state"] == "waiting_approval"


async def test_unanswered_approvals_lapse_and_can_be_asked_again(office: Office) -> None:
    ex = await office.run(commit_flow("late"))
    with office.rt.db.session() as s:
        from genii_automater.storage.models import Approval

        s.execute(update(Approval).values(expires_at=utcnow() - timedelta(minutes=1)))
    assert expire_approvals(office.rt) == [ex["id"]]
    ex = office.orc.execution(office.operator, ex["id"])
    assert ex["state"] == "paused" and ex["error"]["code"] == "approval_expired"
    office.orc.resume(office.operator, ex["id"])
    ex = await office.decide(await office.settle(ex["id"]))
    assert ex["state"] == "completed"


async def test_test_mode_changes_nothing_and_needs_no_approval(office: Office) -> None:
    b = Builder("Dry").step("ok", "approval", params={"covers": ["c"]}).step("c", "test.commit", params=note("real"))
    b.step("n", "test.note", params=note("after {{ steps.c.text? }}")).complete_when(
        "done", "{{ steps.c }}", "not_empty"
    )
    ex = await office.run(b.build(), test_mode=True)
    assert ex["state"] == "completed" and CommitNode.calls == []
    out = next(s for s in ex["steps"] if s["key"] == "c")["output"]
    assert out["simulated"] and out["preview"]["text"] == "real"


# --- definitions ---


@pytest.mark.parametrize(("change", "message"), [
    ({"nodes": [{"id": "a", "type": "nope"}]}, "no block of type"),
    ({"nodes": [{"id": "a", "type": "test.note", "params": {"text": "{{ steps.b.text }}"}}, {"id": "b", "type": "test.note"}]}, "does not run before"),
    ({"nodes": [{"id": "a", "type": "test.note", "params": {"text": "{{ item.x }}"}}]}, "inside a loop"),
    ({"nodes": [{"id": "a", "type": "test.note", "params": {"colour": "red"}}]}, "extra"),
    ({"nodes": [{"id": "a", "type": "test.note"}, {"id": "b", "type": "test.note"}], "edges": [{"source": "a", "target": "b"}, {"source": "b", "target": "a"}]}, "circle"),
    ({"nodes": [{"id": "a", "type": "browser.sign_in", "params": {"url": "https://x.test", "profile": "p", "username": "u", "password": "hunter2"}}]}, "secret"),
    ({"nodes": [{"id": "a", "type": "browser.read", "params": {"url": "{{ inputs.u }}"}}], "inputs": [{"name": "u"}]}, "list the domains"),
    ({"schedule": {"cron": "every day"}}, "not a valid schedule"),
])  # fmt: skip
def test_mistakes_are_found_before_anything_runs(change: dict[str, Any], message: str) -> None:
    base = {
        "name": "x",
        "nodes": [{"id": "a", "type": "test.note"}],
        "completion": [{"description": "d", "check": {"left": 1, "op": "eq", "right": 1}}],
    }
    report = validate({**base, **change})
    assert not report.ok and any(message in p.message.lower() for p in report.problems), report.problems


async def test_versions_are_kept_and_can_be_restored(office: Office) -> None:
    b = Builder("V").step("a", "test.note", params=note("one")).complete_when("ok", 1, "eq", 1)
    first = office.orc.create(office.operator, b.build())
    d = first["definition"]
    d["nodes"][0]["params"]["text"] = "two"
    office.orc.update(office.operator, first["id"], definition=d, note="changed text", base_version=1)
    with pytest.raises(Conflict):
        office.orc.update(office.operator, first["id"], definition=d, base_version=1)
    office.orc.restore(office.operator, first["id"], 1)
    versions = office.orc.versions(office.operator, first["id"])
    assert [v["version"] for v in versions] == [3, 2, 1]
    ex = office.orc.start(office.operator, first["id"])
    assert (await office.settle(ex["id"]))["version"] == 3 and NoteNode.calls == ["one"]


# --- starting by itself ---


def test_schedules_keep_local_time_across_clock_changes() -> None:
    before = datetime(2027, 3, 26, 12, tzinfo=UTC)
    assert next_time("0 9 * * 5", "Europe/London", before) == datetime(2027, 4, 2, 8, tzinfo=UTC)
    assert next_time("0 9 * * 5", "Europe/London", before - timedelta(days=7)) == datetime(2027, 3, 26, 9, tzinfo=UTC)


async def test_a_due_schedule_starts_one_run(office: Office) -> None:
    b = Builder("Weekly").step("a", "test.note", params=note("ran")).complete_when("ok", 1, "eq", 1)
    d = b.build().model_dump() | {"schedule": {"cron": "0 9 * * 5", "timezone": "Europe/London"}}
    automation = office.orc.create(office.operator, d)
    with office.rt.db.session() as s:
        s.execute(update(Automation).values(next_run_at=utcnow() - timedelta(days=15)))
    schedulers = [Scheduler(office.rt, office.orc) for _ in range(3)]
    assert sum(x.run_due() for x in schedulers) == 1  # missed weeks are not replayed, and only one scheduler wins
    await office.dispatcher.wait_idle()
    assert NoteNode.calls == ["ran"]
    row = office.orc.automation(office.operator, automation["id"])
    assert datetime.fromisoformat(row["next_run_at"]) > utcnow() and row["last_run"]["state"] == "completed"


async def test_a_new_file_starts_a_run(office: Office, tmp_path: Path) -> None:
    b = (
        Builder("Inbox")
        .input("file", "file")
        .step("a", "test.note", params=note("{{ inputs.file }}"))
        .complete_when("ok", 1, "eq", 1)
    )
    d = b.build().model_dump() | {
        "trigger": {"kind": "folder", "config": {"path": "inbox", "pattern": "*.txt"}, "input": "file"}
    }
    old = tmp_path / "old.txt"
    old.write_text("old")
    office.put(old, to="inbox")
    office.orc.create(office.operator, d)
    scheduler = Scheduler(office.rt, office.orc)
    await scheduler.tick()  # what is there already is not new
    new = tmp_path / "new.txt"
    new.write_text("new")
    target = office.workspace.import_file(new, "inbox")
    await scheduler.tick()
    assert not office.dispatcher.active  # it may still be being written
    os.utime(target, (time.time() - 10, time.time() - 10))
    await scheduler.tick()
    await scheduler.tick()
    await office.dispatcher.wait_idle()
    assert NoteNode.calls == ["files/inbox/new.txt"]


async def test_old_runs_are_cleared_but_the_audit_trail_stays(office: Office) -> None:
    ex = await office.run(
        Builder("Old").step("a", "test.note", params=note("personal data")).complete_when("ok", 1, "eq", 1).build()
    )
    with office.rt.db.session() as s:
        s.execute(update(Execution).values(finished_at=utcnow() - timedelta(days=400)))
    assert apply_retention(office.rt)["runs"] == 1
    with office.rt.db.session() as s:
        step = s.scalar(select(StepRecord).where(StepRecord.execution_id == ex["id"]))
        assert step is not None and step.output is None and step.params is None
    assert office.rt.audit.verify(office.org)["intact"] and office.rt.audit.count(office.org) > 4
