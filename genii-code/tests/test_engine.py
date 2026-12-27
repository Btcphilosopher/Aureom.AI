"""Whole jobs on a real project: written, compiled with gcc, tested, changed, broken and repaired."""

import subprocess
import threading
import time

import pytest
from conftest import NETWORK, edit

from genii_code.config import Settings
from genii_code.core.models import Job, Mode
from genii_code.orchestration.engine import Engine
from genii_code.testing.evidence import Ledger, as_of_now

pytestmark = pytest.mark.toolchain("gcc", "cmake", "ninja")


def levels(engine, project, component="network"):
    row = next(r for r in Ledger(project, engine.store).status() if r["component"] == component)
    return {name: level["state"] for name, level in row["levels"].items()}


def test_an_instruction_becomes_tested_software(network, engine):
    spec = network.memory.specification
    assert {r.status.value for r in spec.requirements} == {"tested"}
    assert levels(engine, network) == dict.fromkeys(("generated", "compiled", "tested", "benchmarked", "verified"), "proven")
    # The claim rests on programs that exist and really ran.
    assert (network.repo / "c/build/libnn.a").stat().st_size > 1000
    runs = engine.store.records("execution", network.slug)
    assert any("ctest" in r["command"] and r["exit_code"] == 0 and r["isolation"] == "bubblewrap" for r in runs)
    # Nothing was committed on the user's behalf.
    assert network.git.head() is None


def test_nothing_is_written_before_approval(ask, engine):
    job = ask(NETWORK, answer=False)
    assert job.status == "cancelled"
    assert ask.asked[0]["action"] == "apply_changes" and ask.asked[0]["payload"]["files"]
    assert engine.store.projects() == [] and not any(engine.settings.projects_dir.iterdir())


def test_plan_mode_writes_nothing(ask, engine):
    job = ask(NETWORK, mode=Mode.PLAN)
    assert job.status == "completed" and job.result["plan"]["steps"] and engine.store.projects() == []


@pytest.mark.parametrize("text", ["Make something nice.", "Build a compiler for my own language in Haskell."])
def test_what_cannot_be_built_is_said_and_not_pretended(ask, engine, text):
    job = ask(text, mode=Mode.AUTONOMOUS)
    assert job.status == "needs_input", job.summary
    assert job.summary and engine.store.projects() == []


def test_evidence_expires_when_files_change(network, engine, ask):
    edit(network, "c/src/random.c", "\n", "\n/* touched */\n")
    assert {levels(engine, network)[n] for n in ("compiled", "tested", "verified")} == {"stale"}
    # What rested on those tests is not shown as tested any more, until they have run again.
    shown = as_of_now(network.memory.specification.requirements, Ledger(network, engine.store).status())
    assert {r.status.value for r in shown} == {"implemented"} and "Run them again" in shown[0].note
    assert "implemented" in ask("What is the state of the project?", network.slug).summary
    assert ask("Run all tests.", network.slug).status == "completed"
    shown = as_of_now(network.memory.specification.requirements, Ledger(network, engine.store).status())
    assert {r.status.value for r in shown} == {"tested"}


def test_a_defect_is_reproduced_located_and_corrected(network, ask, engine):
    assert ask("Run all tests.", network.slug).status == "completed"
    good = (network.repo / "c/src/network.c").read_text()
    edit(network, "README.md", "\n", "\nA remark of mine.\n")
    edit(network, "c/src/random.c", "\n", "\n/* harmless */\n")
    edit(network, "c/src/network.c", "sum += ", "sum -= ")
    job = ask("The tests fail. Find the cause and fix it.", network.slug)
    assert job.status == "completed", job.summary
    assert [h["path"] for h in job.result["culprit"]["hunks"]] == ["c/src/network.c"]
    assert (network.repo / "c/src/network.c").read_text() == good
    assert "A remark of mine." in (network.repo / "README.md").read_text() and "harmless" in (network.repo / "c/src/random.c").read_text()
    assert job.result["build"]["green"], "a correction is only reported after the tests passed again"


def test_declining_a_correction_leaves_the_files_and_claims_nothing(network, ask):
    edit(network, "c/src/network.c", "sum += ", "sum -= ")
    broken = (network.repo / "c/src/network.c").read_text()
    job = ask("The tests fail. Find the cause and fix it.", network.slug, answer=False)
    assert job.status != "completed" and (network.repo / "c/src/network.c").read_text() == broken
    assert "ixed" not in job.summary


def test_a_security_review_says_what_it_did_not_check(network, ask):
    edit(network, "c/src/random.c", "\n", "\n/* strcpy(a, b); in a comment is harmless */\n")
    job = ask("Run a security review.", network.slug)
    assert "No findings in the code." in job.summary and "Dependencies not checked" in job.summary and "network" in job.summary
    assert [s["state"] for s in job.result["steps"]] == ["done", "done", "warning"]
    edit(network, "c/src/random.c", "\n", "\nvoid f(char *a, char *b) { strcpy(a, b); }\n")
    job = ask("Run a security review.", network.slug)
    assert "1 high finding in the code." in job.summary and job.result["security"]["findings"][0]["path"] == "c/src/random.c"


def test_review_mode_never_writes(network, ask):
    before = network.workspace.tree_hash("")
    job = ask("Rename nn_create to nn_make everywhere.", network.slug, Mode.REVIEW)
    assert network.workspace.tree_hash("") == before and job.status in ("completed", "cancelled", "failed", "needs_input")


def test_renaming_is_checked_by_the_tests(network, ask):
    job = ask("Rename nn_create to nn_make everywhere.", network.slug)
    assert job.status == "completed", job.summary
    assert not network.workspace.search(r"\bnn_create\b", regex=True, glob="*.c", case=True)
    assert job.result["build"]["green"]


def test_a_forbidden_action_is_refused_even_in_autonomous_mode(network, ask, engine):
    engine.store.set_policy(network.slug, {"apply_changes": "deny"})
    before = network.workspace.tree_hash("")
    job = ask("Rename nn_create to nn_make everywhere.", network.slug, Mode.AUTONOMOUS)
    assert job.status == "cancelled" and network.workspace.tree_hash("") == before


def test_committing_always_asks(network, ask):
    job = ask("Commit the changes with the message “First version”.", network.slug, Mode.AUTONOMOUS, answer=False)
    assert job.status == "cancelled" and network.git.head() is None
    assert ask.asked[-1]["action"] == "commit"
    job = ask("Commit the changes with the message “First version”.", network.slug, Mode.AUTONOMOUS)
    assert job.status == "completed" and network.git.log(5)[0]["subject"] == "First version"
    assert network.git.status() == []


def test_the_export_builds_somewhere_else(network, ask, tmp_path):
    job = ask("Export the complete source repository.", network.slug)
    assert job.status == "completed", job.summary
    target = tmp_path / "elsewhere"
    target.mkdir()
    subprocess.run(["unzip", "-q", job.result["export"]["path"], "-d", target], check=True)
    root = next(target.iterdir()) if len(list(target.iterdir())) == 1 else target
    assert (root / "BUILD.md").exists() and (root / "genii.json").exists() and not (root / ".git").exists() and not list(root.rglob("build/*"))
    subprocess.run("cmake -S c -B c/build -G Ninja >/dev/null && cmake --build c/build >/dev/null && ctest --test-dir c/build", cwd=root, shell=True, check=True, capture_output=True)


def test_one_job_at_a_time_and_cancelling(network, engine):
    first = engine.submit("Run all tests.", network.slug)
    second = engine.submit("Run all tests.", network.slug)
    engine.cancel(second.id)
    assert engine.wait(first.id, 120).status == "completed"
    assert engine.wait(second.id, 120).status == "cancelled"


def test_the_time_limit_of_a_job(network, tmp_path):
    settings = Settings.load(network.settings.home, provider="none", max_job_seconds=1)
    limited = Engine(settings)
    try:
        edit(network, "c/tests/test_limits.c", "int main(void) {", "#include <unistd.h>\nint main(void) {\n    sleep(30);")
        started = time.monotonic()
        job = limited.wait(limited.submit("Run all tests.", network.slug).id, 60)
        assert job.status == "cancelled" and "limit" in job.summary and time.monotonic() - started < 20
    finally:
        limited.close()


def test_jobs_of_a_process_that_died_are_not_shown_as_running(settings):
    first = Engine(settings)
    orphan = Job(project=None, instruction="Build it", mode=Mode.ASSISTED, status="running", worker="999999@1")
    first.store.save_job(orphan)
    second = Engine(settings)
    assert second.store.job(orphan.id).status == "interrupted"
    first.close(), second.close()


def test_events_tell_the_whole_story(ask, engine):
    seen = []
    engine.bus.subscribe(seen.append)
    job = ask(NETWORK, mode=Mode.AUTONOMOUS)
    kinds = [e.type for e in seen if e.job_id == job.id]
    assert kinds[0] == "job.created" and kinds[-1] == "job.finished"
    assert {"specification", "project.created", "changes.applied", "exec.started", "exec.finished", "tests.finished"} <= set(kinds)
    stored = [e.type for e in engine.store.events(job_id=job.id)]
    assert [k for k in kinds if k != "exec.output"] == stored
    assert threading.active_count() < 40
