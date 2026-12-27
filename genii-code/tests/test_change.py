"""Changing a generated project: small, and without losing edits made by hand."""

import pytest

from genii_code.generation.blueprints import by_id, select
from genii_code.generation.changes import initial, regenerate
from genii_code.nlp.parser import parse
from genii_code.project.project import Project

REQUEST = "Build an application for monitoring electricity network frequency. Use Python for the computational engine, Rust for high-performance data processing and Kotlin for the desktop dashboard. Include CSV ingestion, frequency filtering, FFT analysis, anomaly detection, historical charts and a reporting module."


@pytest.fixture(scope="module")
def monitor():
    blueprint, _ = select(parse(REQUEST))
    old = blueprint.specify(parse(REQUEST))
    return blueprint, old, blueprint.amend(old, parse("Add an R statistical analysis module.")).spec


@pytest.fixture
def written(monitor, settings):
    blueprint, old, _ = monitor
    project = Project.create("monitor", settings)
    first = initial(blueprint, old, blueprint.manifest(old))
    assert project.workspace.apply(first.changes) == []
    project.git.record_generated(first.generated)
    return project


def test_only_what_differs_is_touched(monitor, written):
    blueprint, old, new = monitor
    found = regenerate(written, blueprint, old, new)
    changed = {c.path: c.action for c in found.changes.changes}
    assert not found.conflicts and len(changed) < len(blueprint.render(new)) / 2
    assert {p.split("/")[0] for p, action in changed.items() if action == "create"} >= {"r"} and not any(p.startswith(("rust/src", "kotlin/src")) for p in changed)
    assert set(changed.values()) <= {"create", "modify"}
    assert written.workspace.apply(found.changes) == []
    assert all(written.workspace.read(p) == text for p, text in blueprint.render(new).items())


def test_edits_elsewhere_in_a_changed_file_survive(monitor, written):
    blueprint, old, new = monitor
    path = next(c.path for c in regenerate(written, blueprint, old, new).changes.changes if c.action == "modify" and c.path.endswith(".md"))
    (written.repo / path).write_text("My own first line.\n\n" + written.workspace.read(path))
    found = regenerate(written, blueprint, old, new)
    change = next(c for c in found.changes.changes if c.path == path)
    assert change.merge == "merged" and change.content == "My own first line.\n\n" + blueprint.render(new)[path] and not found.conflicts


def test_overlapping_edits_are_a_conflict_and_not_lost(monitor, written):
    blueprint, old, new = monitor
    before, after = blueprint.render(old), blueprint.render(new)
    path = next(c.path for c in regenerate(written, blueprint, old, new).changes.changes if c.action == "modify")
    # Rewrite every line, so that the change must touch an edited one.
    (written.repo / path).write_text("".join(f"mine {i}\n" for i in range(before[path].count("\n"))))
    found = regenerate(written, blueprint, old, new)
    assert [c.path for c in found.conflicts] == [path] and path not in found.changes.paths
    favoured = regenerate(written, blueprint, old, new, favour_update=True)
    assert path in favoured.changes.paths and after[path] != before[path]


def test_files_the_user_made_or_removed(monitor, written):
    blueprint, old, new = monitor
    created = next(c.path for c in regenerate(written, blueprint, old, new).changes.changes if c.action == "create")
    (written.repo / created).parent.mkdir(parents=True, exist_ok=True)
    (written.repo / created).write_text("mine\n")
    modified = next(c.path for c in regenerate(written, blueprint, old, new).changes.changes if c.action == "modify")
    (written.repo / modified).unlink()
    found = regenerate(written, blueprint, old, new)
    assert {c.path for c in found.conflicts} == {created, modified}


@pytest.mark.parametrize("text", [REQUEST, "Create a neural network in C from scratch.", "Create a complete database system for a shipping company with ships, ports, voyages and cargo.", "Build a website for a bakery."])
def test_blueprints_render_a_consistent_repository(text):
    parsed = parse(text)
    blueprint = select(parsed)[0] or by_id("starter")
    spec = blueprint.specify(parsed)
    files, manifest = blueprint.render(spec), blueprint.manifest(spec)
    assert files and files == blueprint.render(spec) and "README.md" in files
    assert not any(marker in content for content in files.values() for marker in ("@{", "TODO", "FIXME")), "unfinished template"
    for component in manifest.components:
        assert any(p.startswith(f"{component.path}/") for p in files) and component.commands.get("test") and component.results
    assert not any(p.startswith(("/", "..")) or "/../" in p for p in files)
