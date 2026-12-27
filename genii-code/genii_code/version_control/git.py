"""Git operations.

Two kinds of history are kept apart. Checkpoints are private snapshots under `refs/genii/checkpoints/`;
they never touch the user's branches, index or HEAD, so GENII CODE can take them freely. Commits,
branches and merges change the user's history and are only made after the approval policy allows them.
"""

from __future__ import annotations

import os
import re
import secrets
import subprocess
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path

from genii_code.core.files import link_inside, remove_inside, write_inside

AUTHOR = {"GIT_AUTHOR_NAME": "GENII CODE", "GIT_AUTHOR_EMAIL": "genii-code@localhost",
          "GIT_COMMITTER_NAME": "GENII CODE", "GIT_COMMITTER_EMAIL": "genii-code@localhost"}  # fmt: skip
_BRANCH = re.compile(r"^(?!-)(?!.*(?:\.\.|//|@\{|\.lock$))[A-Za-z0-9][A-Za-z0-9._/-]{0,120}(?<![/.])$")
GENERATED = "refs/genii/generated"
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"


class GitError(RuntimeError):
    pass


@dataclass
class FileStatus:
    path: str
    state: str  # added | modified | deleted | renamed | untracked
    staged: bool


class Git:
    def __init__(self, root: Path) -> None:
        self.root = root

    def run(self, *args: str, env: dict[str, str] | None = None, stdin: str | None = None, check: bool = True) -> str:
        # Repository-local configuration is untrusted input: hooks, fsmonitor and external diffs stay off.
        command = ["git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-c", "diff.external=", "-c",
                   "core.quotepath=off", "-c", "init.defaultBranch=main", "-c", "commit.gpgsign=false", "-c", "safe.directory=*", *args]  # fmt: skip
        environment = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1", **(env or {})}
        result = subprocess.run(command, cwd=self.root, capture_output=True, text=True, errors="replace", env=environment, input=stdin, timeout=120)
        if check and result.returncode != 0:
            raise GitError((result.stderr or result.stdout).strip())
        return result.stdout

    # ------------------------------------------------------------------ state

    @property
    def initialised(self) -> bool:
        return (self.root / ".git").exists()

    def init(self) -> None:
        if not self.initialised:
            self.run("init", "--quiet")

    def head(self) -> str | None:
        return self.run("rev-parse", "--verify", "--quiet", "HEAD", check=False).strip() or None

    def branch(self) -> str:
        return self.run("symbolic-ref", "--short", "-q", "HEAD", check=False).strip() or "(detached)"

    def branches(self) -> list[str]:
        return self.run("for-each-ref", "--format=%(refname:short)", "refs/heads").split()

    def status(self) -> list[FileStatus]:
        entries = self.run("status", "--porcelain=v1", "-z", "--untracked-files=all").split("\0")
        found: list[FileStatus] = []
        index = 0
        names = {"A": "added", "M": "modified", "D": "deleted", "R": "renamed", "T": "modified"}
        while index < len(entries):
            entry = entries[index]
            index += 1
            if len(entry) < 4:
                continue
            staged, unstaged, path = entry[0], entry[1], entry[3:]
            if staged == "R":
                index += 1
            if staged == "?":
                found.append(FileStatus(path, "untracked", False))
            else:
                found.append(FileStatus(path, names.get(staged if staged != " " else unstaged, "modified"), staged != " "))
        return found

    def show(self, path: str, revision: str = "HEAD") -> str | None:
        result = subprocess.run(["git", "show", f"{revision}:{path}"], cwd=self.root, capture_output=True, timeout=30)
        return result.stdout.decode("utf-8", "replace") if result.returncode == 0 else None

    def diff(self, base: str | None = None, target: str | None = None, path: str | None = None) -> str:
        args = ["diff", "--no-ext-diff", "--no-color"]
        args += [r for r in (base, target) if r]
        return self.run(*args, *(["--", path] if path else []))

    # ------------------------------------------------------------------ checkpoints

    def _snapshot_tree(self) -> str:
        index = self.root / ".git" / f"genii-index-{secrets.token_hex(4)}"
        env = {"GIT_INDEX_FILE": str(index)}
        index.unlink(missing_ok=True)
        try:
            self.run("add", "--all", "--", ".", env=env)
            return self.run("write-tree", env=env).strip()
        finally:
            index.unlink(missing_ok=True)

    def snapshot(self) -> str:
        """Tree id of the working files as they are now, including untracked ones."""
        return self._snapshot_tree()

    def record_generated(self, files: dict[str, str]) -> None:
        """Keep the generator's own output, so later changes to a file can be told apart from the user's edits."""
        index = self.root / ".git" / f"genii-index-{secrets.token_hex(4)}"
        env = {"GIT_INDEX_FILE": str(index)}
        index.unlink(missing_ok=True)
        try:
            entries = [f"100644 {self.run('hash-object', '-w', '--stdin', stdin=content).strip()}\t{path}" for path, content in sorted(files.items())]
            self.run("update-index", "--add", "--index-info", env=env, stdin="\n".join(entries) + "\n")
            tree = self.run("write-tree", env=env).strip()
        finally:
            index.unlink(missing_ok=True)
        commit = self.run("commit-tree", tree, "-m", "generated files", env=AUTHOR).strip()
        self.run("update-ref", GENERATED, commit)

    def generated(self, path: str) -> str | None:
        return self.show(path, GENERATED)

    def generated_files(self) -> list[str]:
        return [p for p in self.run("ls-tree", "-r", "--name-only", "-z", GENERATED, check=False).split("\0") if p]

    def checkpoint(self, label: str) -> str:
        """Record the working tree as it is now. Returns the checkpoint's commit id."""
        tree = self._snapshot_tree()
        previous = self.checkpoints()
        if previous and self.run("rev-parse", f"{previous[0]['id']}^{{tree}}").strip() == tree and previous[0]["label"] == label:
            return previous[0]["id"]
        parent = ["-p", previous[0]["id"]] if previous else []
        commit = self.run("commit-tree", tree, *parent, "-m", label, env=AUTHOR).strip()
        number = int(previous[0]["ref"].rsplit("/", 1)[-1]) + 1 if previous else 1
        self.run("update-ref", f"refs/genii/checkpoints/{number:06d}", commit)
        return commit

    def checkpoints(self) -> list[dict]:
        output = self.run("for-each-ref", "--sort=-refname", "--format=%(refname)%09%(objectname)%09%(committerdate:iso-strict)%09%(subject)", "refs/genii/checkpoints", check=False)
        keys = ("ref", "id", "at", "label")
        return [dict(zip(keys, line.split("\t", 3), strict=True)) for line in output.splitlines()]

    def restore(self, checkpoint: str) -> list[str]:
        """Make the working tree equal a checkpoint. The caller takes a checkpoint first and holds the approval."""
        current = self._snapshot_tree()
        changed = self.run("diff-tree", "-r", "--no-renames", "--name-status", "-z", current, checkpoint).split("\0")
        rows = list(zip(changed[::2], changed[1::2], strict=False))
        # Deletions first: a file may have to make room for a directory of the same name.
        for state, path in sorted(rows, key=lambda row: row[0] != "D"):
            if state == "D":
                remove_inside(self.root, path)
                continue
            blob = subprocess.run(["git", "cat-file", "blob", f"{checkpoint}:{path}"], cwd=self.root, capture_output=True, check=True, timeout=30).stdout
            mode = self.run("ls-tree", checkpoint, "--", path)[:6]
            if mode == "120000":
                link_inside(self.root, path, blob.decode())
            else:
                write_inside(self.root, path, blob, executable=mode == "100755")
        return [path for _, path in rows]

    # ------------------------------------------------------------------ history (approval required)

    def commit(self, message: str, author: dict[str, str] | None = None) -> str:
        self.run("add", "--all")
        if not self.run("diff", "--cached", "--name-only").strip():
            raise GitError("There is nothing to commit.")
        configured = self.run("config", "user.email", check=False).strip()
        env = author or ({} if configured else AUTHOR)
        self.run("commit", "--quiet", "--no-verify", "-F", "-", stdin=message, env=env)
        return self.head() or ""

    def create_branch(self, name: str) -> None:
        if not _BRANCH.match(name):
            raise GitError(f"Not a valid branch name: {name!r}")
        if self.head() is None:
            raise GitError("The repository has no commit yet, so there is nothing to branch from. Commit first.")
        self.run("switch", "--quiet", "-c", name)

    def switch(self, name: str) -> None:
        if name not in self.branches():
            raise GitError(f"No such branch: {name}")
        self.run("switch", "--quiet", name)

    def tag(self, name: str, message: str) -> None:
        if not _BRANCH.match(name):
            raise GitError(f"Not a valid tag name: {name!r}")
        self.run("tag", "-a", name, "-m", message, env=AUTHOR)

    def log(self, limit: int = 50) -> list[dict]:
        if self.head() is None:
            return []
        output = self.run("log", f"-{limit}", "--format=%H%x1f%an%x1f%aI%x1f%D%x1f%s%x1f%b%x1e")
        keys = ("id", "author", "at", "refs", "subject", "body")
        return [dict(zip(keys, row.strip("\n").split("\x1f"), strict=True)) for row in output.split("\x1e") if row.strip()]

    # ------------------------------------------------------------------ explanation

    def describe(self, revision: str = "HEAD") -> dict:
        """Facts about a commit, computed from the objects themselves."""
        commit = self.run("rev-parse", "--verify", f"{revision}^{{commit}}").strip()
        parent = self.run("rev-parse", "--verify", "--quiet", f"{commit}^", check=False).strip() or EMPTY_TREE
        entry = self.log(1)[0] if revision == "HEAD" else {"id": commit, "subject": self.run("log", "-1", "--format=%s", commit).strip()}
        files = []
        states = dict(line.split("\t", 1)[::-1] for line in self.run("diff", "--no-renames", "--name-status", parent, commit).splitlines())
        for line in self.run("diff", "--no-renames", "--numstat", parent, commit).splitlines():
            added, removed, path = line.split("\t", 2)
            files.append({"path": path, "state": states.get(path, "M"), "added": int(added) if added != "-" else 0, "removed": int(removed) if removed != "-" else 0})
        return {"id": commit, "subject": entry["subject"], "files": files, "symbols": self._symbol_changes(parent, commit, [f["path"] for f in files]),
                "areas": dict(Counter(f["path"].split("/", 1)[0] if "/" in f["path"] else "(root)" for f in files))}  # fmt: skip

    def _symbol_changes(self, old: str, new: str, paths: list[str]) -> dict[str, list[str]]:
        from genii_code.editor.symbols import extract

        added, removed = [], []
        for path in paths[:200]:
            before = {s.qualified for s in extract(path, self.show(path, old) or "")} if old != EMPTY_TREE else set()
            after = {s.qualified for s in extract(path, self.show(path, new) or "")}
            added += [f"{path}: {name}" for name in sorted(after - before)]
            removed += [f"{path}: {name}" for name in sorted(before - after)]
        return {"added": added, "removed": removed}

    def status_dict(self) -> dict:
        return {"branch": self.branch(), "head": self.head(), "branches": self.branches(), "files": [asdict(s) for s in self.status()]}
