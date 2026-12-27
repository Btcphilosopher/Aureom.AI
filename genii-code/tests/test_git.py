"""Checkpoints: apart from the user's history, complete, and safe to return to."""

import subprocess

import pytest

from genii_code.core.files import LinkInPath
from genii_code.version_control.git import Git, GitError


@pytest.fixture
def git(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    made = Git(root)
    made.init()
    subprocess.run(["git", "config", "user.email", "t@example.org"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "T"], cwd=root, check=True)
    (root / "a.txt").write_text("first\n")
    (root / "pkg").mkdir()
    (root / "pkg/b.txt").write_text("b\n")
    return made


def test_a_checkpoint_does_not_touch_index_or_history(git):
    (git.root / "staged.txt").write_text("s")
    git.run("add", "staged.txt")
    before = git.run("status", "--porcelain")
    git.checkpoint("before|x")
    assert git.run("status", "--porcelain") == before and git.head() is None and git.branches() == []


def test_restoring_brings_everything_back(git):
    (git.root / "run.sh").write_text("#!/bin/sh\n")
    (git.root / "run.sh").chmod(0o755)
    (git.root / "link").symlink_to("a.txt")
    saved = git.checkpoint("before|x")
    (git.root / "a.txt").write_text("changed\n")
    (git.root / "pkg/b.txt").unlink()
    (git.root / "run.sh").unlink()
    (git.root / "link").unlink()
    (git.root / "new.txt").write_text("n")
    later = git.checkpoint("before|restore")
    assert set(git.restore(saved)) == {"a.txt", "pkg/b.txt", "run.sh", "link", "new.txt"}
    assert (git.root / "a.txt").read_text() == "first\n" and (git.root / "pkg/b.txt").exists() and not (git.root / "new.txt").exists()
    assert (git.root / "run.sh").stat().st_mode & 0o100 and (git.root / "link").is_symlink()
    git.restore(later)
    assert (git.root / "new.txt").exists() and (git.root / "a.txt").read_text() == "changed\n"


def test_restoring_never_writes_through_a_link(git, tmp_path):
    """Project code could swap a file or a directory for a link to somewhere else."""
    victim = tmp_path / "victim"
    victim.mkdir()
    (victim / "b.txt").write_text("precious\n")
    (victim / "target").write_text("precious\n")
    saved = git.checkpoint("before|x")
    (git.root / "a.txt").unlink()
    (git.root / "a.txt").symlink_to(victim / "target")
    (git.root / "pkg/b.txt").unlink()
    (git.root / "pkg").rmdir()
    (git.root / "pkg").symlink_to(victim)
    git.restore(saved)
    assert (victim / "target").read_text() == "precious\n" and (victim / "b.txt").read_text() == "precious\n"
    assert (git.root / "a.txt").read_text() == "first\n" and not (git.root / "a.txt").is_symlink()
    assert (git.root / "pkg/b.txt").read_text() == "b\n" and not (git.root / "pkg").is_symlink()


def test_a_link_in_the_way_is_an_error_and_not_followed(tmp_path):
    from genii_code.core.files import write_inside

    (tmp_path / "outside").mkdir()
    (tmp_path / "root").mkdir()
    (tmp_path / "root/dir").symlink_to(tmp_path / "outside")
    with pytest.raises(LinkInPath):
        write_inside(tmp_path / "root", "dir/file", "x")
    for path in ("../x", "a//b", "", "/etc/x", "a/../../x"):
        with pytest.raises(ValueError):
            write_inside(tmp_path / "root", path, "x")
    assert not any((tmp_path / "outside").iterdir())


def test_generated_output_is_remembered_apart_from_edits(git):
    git.record_generated({"a.txt": "generated\n", "ü/x.txt": "u\n"})
    assert git.generated("a.txt") == "generated\n" and git.generated("ü/x.txt") == "u\n" and git.generated("none") is None
    assert (git.root / "a.txt").read_text() == "first\n"


def test_commit_log_and_branches(git):
    commit = git.commit("First version\n\nDetails.")
    assert git.log()[0]["id"] == commit and git.log()[0]["subject"] == "First version" and git.status() == []
    with pytest.raises(GitError):
        git.commit("Nothing")
    git.create_branch("feature/x")
    assert git.branch() == "feature/x" and sorted(git.branches()) == ["feature/x", "main"]
    for name in ("--force", "a b", "../x", "x;y", ""):
        with pytest.raises(GitError):
            git.create_branch(name)


def test_checkpoints_and_hooks(git):
    """A hook left in the repository by somebody must not run when GENII CODE commits."""
    hook = git.root / ".git/hooks/pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\ntouch hooked\n")
    hook.chmod(0o755)
    git.commit("First")
    assert not (git.root / "hooked").exists()
