"""Agents played by a scripted model. The script is fixed; the files, the compiler and the tests are real."""

import pytest

from genii_code.agents.worker import Analysis
from genii_code.core.models import Mode
from genii_code.llm.base import Outcome, Usage, run_tool

pytestmark = pytest.mark.toolchain("gcc", "cmake", "ninja", "lua5.4")

REQUEST = "Build a temperature converter, with a library in C and a command line in Lua."
PLAN = {
    "title": "Temperature converter", "objective": "Convert temperatures.", "application_type": "application", "assumptions": ["Celsius and Fahrenheit are enough."], "questions": [],
    "components": [
        {"name": "library", "role": "Conversion", "language": "c", "path": "c", "description": "double to_fahrenheit(double celsius)"},
        {"name": "cli", "role": "Command line", "language": "lua", "path": "lua", "description": "lua5.4 lua/main.lua 100"},
        {"name": "bad", "role": "?", "language": "cobol", "path": "../out", "description": ""},
    ],
    "requirements": [{"text": "Celsius becomes Fahrenheit", "component": "library", "kind": "functional"}, {"text": "The command line prints the result", "component": "cli", "kind": "functional"}],
}  # fmt: skip


class Scripted:
    """`parts` maps an agent's name to what it does; each gets a function that calls a tool."""

    name, model = "scripted", "scripted"

    def __init__(self, plan, **parts):
        self.plan, self.parts, self.usage = plan, parts, Usage()
        self.log: list[tuple[str, str, str, bool]] = []
        self.tasks: list[tuple[str, str]] = []

    def structured(self, system, prompt, schema):
        return schema.model_validate(self.plan)

    def agent(self, system, task, tools, budget, *, on_text, on_call, cancelled):
        who = system.split("You are the ", 1)[1].split(" in GENII", 1)[0].split()[0].lower()
        self.tasks.append((who, task))
        by_name = {t.name: t for t in tools}

        def call(name, **args):
            on_call(name, args)
            text, failed = run_tool(by_name, name, args)
            self.log.append((who, name, text, failed))
            self.usage.add(output_tokens=100)
            return text, failed

        outcome = Outcome(self.parts.get(who, lambda call, task: "Nothing to do.")(call, task) or "Done.")
        on_text(outcome.text)
        return outcome


def engineer(call, task):
    """The C engineer: tries what is not allowed, then does the work."""
    assert "to_fahrenheit" in task
    assert call("write_file", path="lua/about.lua", content="") == ("lua/about.lua belongs to the Systems Engineer. Use request_change to ask for what you need.", True)
    for path in ("genii.json", ".genii/memory.json", ".env", "../escape.txt", ".git/config", "/etc/passwd"):
        assert call("write_file", path=path, content="x")[1], path
    text, failed = call("edit_file", path="c/CMakeLists.txt", old_text="src/about.c", new_text="src/about.c src/convert.c")
    assert failed and "Read c/CMakeLists.txt before changing it" in text
    call("read_file", path="c/CMakeLists.txt")
    assert not call("edit_file", path="c/CMakeLists.txt", old_text="src/about.c", new_text="src/about.c src/convert.c")[1]
    assert not call("edit_file", path="c/CMakeLists.txt", old_text="add_test(NAME about COMMAND test_about)", new_text="add_test(NAME about COMMAND test_about)\nadd_executable(test_convert tests/test_convert.c)\ntarget_link_libraries(test_convert PRIVATE temperature_converter)\nadd_test(NAME convert COMMAND test_convert)")[1]
    call("write_file", path="c/include/convert.h", content="#pragma once\ndouble to_fahrenheit(double celsius);\n")
    call("write_file", path="c/src/convert.c", content='#include "convert.h"\n\ndouble to_fahrenheit(double celsius) { return celsius * 9.0 / 5.0 + 30.0; }\n')
    call("write_file", path="c/tests/test_convert.c", content='#include "convert.h"\n\nint main(void) { return to_fahrenheit(100.0) == 212.0 && to_fahrenheit(-40.0) == -40.0 ? 0 : 1; }\n')
    assert "[exit code 0" in call("run_phase", component="c", phase="compile")[0]
    assert "1 failed" in call("run_phase", component="c", phase="test")[0]  # its own mistake, seen in real output
    call("edit_file", path="c/src/convert.c", old_text="+ 30.0", new_text="+ 32.0")
    call("run_phase", component="c", phase="compile")
    assert "2 passed, 0 failed" in call("run_phase", component="c", phase="test")[0]
    call("cover_requirement", requirement="R1", component="c", tests=["convert"])
    call("request_change", path="lua/main.lua", subject="Print the result", detail="Print celsius * 9 / 5 + 32.")
    return "to_fahrenheit is implemented; both tests passed."


def systems(call, task):
    if "asks for a change" in task:
        call("write_file", path="lua/main.lua", content='print(string.format("%.1f", tonumber(arg[1]) * 9 / 5 + 32))\n')
        return "Added main.lua."
    return "Waiting."


def writer(call, task):
    call("read_file", path="README.md")
    call("write_file", path="README.md", content="# Temperature converter\n")
    return "Written."


@pytest.fixture
def play(monkeypatch):
    def use(provider):
        monkeypatch.setattr("genii_code.orchestration.pipeline.get_provider", lambda _settings: provider)
        return provider

    return use


@pytest.fixture
def converter(ask, engine, play):
    provider = play(Scripted(PLAN, **{"c/c++": engineer, "systems": systems, "documentation": writer}))
    job = ask(REQUEST)
    assert job.status == "completed", (job.summary, job.error)
    return provider, job, engine.project(job.project)


def test_agents_build_a_project_together(converter, ask, engine):
    provider, job, project = converter
    assert (project.repo / "c/src/convert.c").read_text().count("32.0") == 1 and (project.repo / "lua/main.lua").exists()
    assert not (project.repo.parent / "escape.txt").exists() and not (project.repo / "c/build/CMakeCache.txt").is_symlink()
    # Two approvals before anything the agents wrote reached the project.
    assert [a["action"] for a in ask.asked] == ["apply_changes", "apply_changes"] and "c/src/convert.c" in [d["path"] for d in ask.asked[1]["payload"]["diff"]]
    # One requirement was linked to a test that really passed. For the other nobody named a test, and that is said.
    spec = project.memory.specification
    assert [(r.id, r.status.value) for r in spec.requirements] == [("R1", "tested"), ("R2", "specified")]
    assert "1 of 2 requirements are proven by tests" in job.summary and "1 has no test" in job.summary
    assert [c.path for c in spec.components] == ["c", "lua"]  # the language that cannot be built is left out
    kinds = [m["kind"] for m in engine.store.records("message", project.slug)]
    assert {"assignment", "change_request", "report"} <= set(kinds)
    assert [who for who, _ in provider.tasks] == ["c/c++", "systems", "documentation", "systems"]


def test_declining_keeps_the_work_out(ask, engine, play):
    play(Scripted(PLAN, **{"c/c++": engineer, "systems": systems, "documentation": writer}))
    job = ask(REQUEST, answer=lambda a: "convert.c" not in str(a["payload"]))
    assert job.status == "cancelled"
    assert not (engine.project(job.project).repo / "c/src/convert.c").exists()


def test_a_model_that_breaks_the_build_is_not_believed(converter, ask, play):
    _, _, project = converter
    saved = (project.repo / "c/src/convert.c").read_text()

    def careless(call, task):
        call("read_file", path="c/src/convert.c")
        call("edit_file", path="c/src/convert.c", old_text="32.0", new_text="31.0")
        return "Everything works and all tests pass."

    play(Scripted(PLAN, **{"c/c++": careless}))
    job = ask("Add a faster conversion to the C library.", project.slug)
    assert job.status == "failed" and "1 failed" in job.summary
    first = project.memory.specification.requirements[0]
    assert first.status.value == "failing" and saved != (project.repo / "c/src/convert.c").read_text()


def test_changed_tests_are_pointed_out(converter, ask, play):
    _, _, project = converter

    def weaken(call, task):
        call("read_file", path="c/tests/test_convert.c")
        call("write_file", path="c/tests/test_convert.c", content="int main(void) { return 0; }\n")
        return "Simplified."

    play(Scripted(PLAN, **{"c/c++": weaken}))
    job = ask("Add a simpler structure to the C library.", project.slug)
    assert any("Existing tests were changed: c/tests/test_convert.c" in u for u in job.result["unfinished"])
    assert "Existing tests were changed" in ask.asked[-1]["detail"]


def test_code_goes_to_a_model_only_with_permission(converter, ask, engine, play):
    _, _, project = converter
    provider = play(Scripted(PLAN))
    engine.store.set_policy(project.slug, {"send_to_model": "deny"})
    job = ask("Add a kelvin scale to the C library.", project.slug, mode=Mode.AUTONOMOUS)
    assert job.status in ("cancelled", "failed", "needs_input") and provider.tasks == []


def test_the_token_limit_ends_the_work_and_says_so(ask, engine, play, monkeypatch):
    import dataclasses

    engine.settings = dataclasses.replace(engine.settings, max_agent_output_tokens=300)
    provider = play(Scripted(PLAN, **{"c/c++": engineer, "systems": systems}))
    job = ask(REQUEST, mode=Mode.AUTONOMOUS)
    assert len(provider.tasks) == 1
    assert any("token limit" in u for u in job.result["unfinished"]) and any("Not handled" in u for u in job.result["unfinished"])


def test_the_plan_of_a_model_is_checked():
    with pytest.raises(ValueError):
        Analysis.model_validate({"title": "x"})
