"""Files: nothing leaves the project, nothing is overwritten unseen, secrets stay out of view."""

import os

import pytest

from genii_code.core.models import ChangeSet, FileChange, sha256
from genii_code.project.workspace import Workspace, WorkspaceError, three_way_merge


@pytest.fixture
def space(tmp_path):
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    (root / "src/a.py").write_text("one\ntwo\n")
    (root / ".env").write_text("KEY=hidden-value\n")
    return Workspace(root)


@pytest.mark.parametrize("path", ["../outside", "/etc/passwd", "src/../../x", "", ".", ".git/config", "a\x00b", "src/../.git/hooks/pre-commit"])
def test_paths_cannot_leave_the_project(space, path):
    with pytest.raises(WorkspaceError):
        space.resolve(path)


def test_links_to_the_outside_are_refused(space, tmp_path):
    os.symlink(tmp_path, space.root / "link")
    with pytest.raises(WorkspaceError):
        space.read("link/anything")


def test_secrets_are_not_found_by_search(space):
    assert space.search("hidden-value") == []
    assert space.search("two")[0]["line"] == 2


def change(path, content, base, action="modify"):
    return FileChange(path=path, action=action, content=content, base_sha=base, agent="python")


def test_a_write_needs_the_version_it_was_based_on(space):
    seen = space.sha("src/a.py")
    (space.root / "src/a.py").write_text("somebody else\n")
    conflicts = space.apply(ChangeSet(summary="", changes=[change("src/new.py", "x", None, "create"), change("src/a.py", "mine\n", seen)]))
    assert [c.path for c in conflicts] == ["src/a.py"]
    assert space.read("src/a.py") == "somebody else\n"
    assert not space.exists("src/new.py"), "a change set is applied completely or not at all"


def test_creating_a_file_that_exists_is_a_conflict(space):
    assert space.apply(ChangeSet(summary="", changes=[change("src/a.py", "x", None, "create")]))
    assert space.read("src/a.py") == "one\ntwo\n"


def test_applied_changes(space):
    space.root.joinpath("src/a.py").chmod(0o755)
    assert not space.apply(ChangeSet(summary="", changes=[change("src/a.py", "three\n", sha256("one\ntwo\n"))]))
    assert space.read("src/a.py") == "three\n" and os.access(space.root / "src/a.py", os.X_OK)
    assert sorted(os.listdir(space.root / "src")) == ["a.py"], "no temporary files are left"


BASE = "a\nb\nc\nd\ne\n"


def test_merge_keeps_edits_in_other_places():
    merged, clean = three_way_merge(BASE, BASE.replace("a", "MINE"), BASE.replace("e", "NEW"))
    assert clean and merged == "MINE\nb\nc\nd\nNEW\n"


def test_merge_reports_the_same_line_changed_twice():
    mine, new = BASE.replace("c", "MINE"), BASE.replace("c", "NEW")
    merged, clean = three_way_merge(BASE, mine, new)
    assert not clean and "MINE" in merged and "NEW" in merged
    merged, clean = three_way_merge(BASE, mine.replace("a", "KEPT"), new, favour_update=True)
    assert clean and merged == "KEPT\nb\nNEW\nd\ne\n"


def test_fingerprints_ignore_build_output(space):
    before = space.tree_hash("src")
    (space.root / "src/build").mkdir()
    (space.root / "src/build/out.o").write_text("x")
    assert space.tree_hash("src") == before
    (space.root / "src/a.py").write_text("changed")
    assert space.tree_hash("src") != before


def test_links_out_and_pipes_are_not_project_files(space, tmp_path):
    (tmp_path / "outside.txt").write_text("host file")
    os.symlink(tmp_path / "outside.txt", space.root / "out.txt")
    os.symlink("src/a.py", space.root / "in.py")
    os.mkfifo(space.root / "pipe")
    assert space.files() == [".env", "in.py", "src/a.py"]
    assert space.search("host file") == [] and space.tree_hash("")
