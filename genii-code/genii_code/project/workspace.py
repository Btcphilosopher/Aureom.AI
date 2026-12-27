"""Guarded access to a project's files.

All reads and writes by agents, tools and the editor pass through here: paths cannot leave the project,
repository metadata and secrets are off limits, and a write must name the version of the file it was
based on, so nobody silently overwrites anybody else's work.
"""

from __future__ import annotations

import fnmatch
import os
import re
import stat
import subprocess
import tempfile
from pathlib import Path

from genii_code.core.files import remove_inside, write_inside
from genii_code.core.models import ChangeSet, Conflict, FileChange, sha256

IGNORED_DIRS = {".git", "node_modules", "target", "build", "dist", ".gradle", ".kotlin", ".venv", "venv", "__pycache__",
                ".pytest_cache", ".ruff_cache", ".mypy_cache", ".idea", ".vscode"}  # fmt: skip
#: Never shown to agents and never sent to a model.
SECRET_PATTERNS = (".env", ".env.*", "*.pem", "*.key", "id_rsa*", "id_ed25519*", "*.keystore", "*.jks", "credentials.json", ".netrc", ".pypirc")
MAX_TEXT = 2_000_000


class WorkspaceError(ValueError):
    pass


class Workspace:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()

    def resolve(self, path: str) -> Path:
        """Absolute path for a project-relative one. Rejects escapes, including through symlinks."""
        if not path or "\x00" in path or os.path.isabs(path):
            raise WorkspaceError(f"Not a project path: {path!r}")
        target = (self.root / path).resolve()
        if target == self.root or not target.is_relative_to(self.root):
            raise WorkspaceError(f"Path leaves the project: {path!r}")
        if target.relative_to(self.root).parts[0] == ".git":
            raise WorkspaceError("Repository metadata can only be changed through version control operations.")
        return target

    @staticmethod
    def is_secret(path: str) -> bool:
        name = path.rsplit("/", 1)[-1]
        return name != ".env.example" and any(fnmatch.fnmatch(name, pattern) for pattern in SECRET_PATTERNS)

    def exists(self, path: str) -> bool:
        return self.resolve(path).is_file()

    def read(self, path: str) -> str:
        target = self.resolve(path)
        if not target.is_file():
            raise WorkspaceError(f"No such file: {path}")
        if target.stat().st_size > MAX_TEXT:
            raise WorkspaceError(f"{path} is larger than {MAX_TEXT // 1_000_000} MB")
        data = target.read_bytes()
        if b"\x00" in data[:8192]:
            raise WorkspaceError(f"{path} is a binary file")
        return data.decode("utf-8", "replace")

    def sha(self, path: str) -> str | None:
        target = self.resolve(path)
        return sha256(target.read_bytes()) if target.is_file() else None

    def files(self, prefix: str = "") -> list[str]:
        """Tracked-looking files, sorted: build output, dependencies and caches are skipped."""
        found: list[str] = []
        for directory, dirs, names in os.walk(self.root):
            dirs[:] = sorted(d for d in dirs if d not in IGNORED_DIRS and not d.endswith(".egg-info"))
            for name in names:
                relative = os.path.relpath(os.path.join(directory, name), self.root).replace(os.sep, "/")
                if relative.startswith(prefix) and not name.startswith("test-results.") and self._ordinary(os.path.join(directory, name)):
                    found.append(relative)
        return sorted(found)

    def _ordinary(self, path: str) -> bool:
        """Leaves out links to places outside the project, and pipes, which would block whoever reads them."""
        try:
            return stat.S_ISREG(os.stat(path).st_mode) and (not os.path.islink(path) or Path(path).resolve().is_relative_to(self.root))
        except OSError:
            return False

    def tree_hash(self, prefix: str) -> str:
        """Fingerprint of the files below a directory; evidence is tied to it."""
        directory = prefix.rstrip("/") + "/" if prefix not in ("", ".") else ""
        lines = [f"{path}\0{self.sha(path)}" for path in self.files(directory) if not path.startswith(".genii/")]
        return sha256("\n".join(lines))[:20]

    def write(self, path: str, text: str) -> None:
        """For files GENII CODE maintains itself. Everybody else's changes go through `apply`."""
        write_inside(self.root, self.resolve(path).relative_to(self.root).as_posix(), text)

    # ------------------------------------------------------------------ search

    def search(self, query: str, *, regex: bool = False, case: bool = False, glob: str | None = None, limit: int = 500) -> list[dict]:
        try:
            pattern = re.compile(query if regex else re.escape(query), 0 if case else re.IGNORECASE)
        except re.error as exc:
            raise WorkspaceError(f"Invalid search pattern: {exc}") from exc
        hits: list[dict] = []
        for path in self.files():
            if (glob and not fnmatch.fnmatch(path, glob)) or self.is_secret(path):
                continue
            try:
                text = self.read(path)
            except WorkspaceError:
                continue
            for number, line in enumerate(text.splitlines(), 1):
                match = pattern.search(line)
                if match:
                    hits.append({"path": path, "line": number, "column": match.start() + 1, "text": line[:400]})
                    if len(hits) >= limit:
                        return hits
        return hits

    # ------------------------------------------------------------------ changes

    def check(self, change: FileChange) -> Conflict | None:
        """A change applies only to the exact version its author read."""
        current = self.sha(change.path)
        if change.action == "create" and current is not None and change.base_sha is None:
            return Conflict(path=change.path, agent=change.agent, reason="The file already exists and was not read before writing.")
        if change.action in ("modify", "delete") and current != change.base_sha:
            why = "The file no longer exists." if current is None else "The file changed after it was read."
            return Conflict(path=change.path, agent=change.agent, reason=why)
        return None

    def apply(self, changes: ChangeSet) -> list[Conflict]:
        """Apply all changes or none of them."""
        conflicts = [c for c in map(self.check, changes.changes) if c]
        if conflicts:
            return conflicts
        for change in changes.changes:
            target = self.resolve(change.path).relative_to(self.root).as_posix()
            if change.action == "delete":
                remove_inside(self.root, target)
            else:
                write_inside(self.root, target, change.content or "", executable=change.executable or None)
        return []


def three_way_merge(base: str, current: str, updated: str, *, favour_update: bool = False) -> tuple[str, bool]:
    """Merge a regenerated file with edits made since it was generated. Returns (text, clean).

    With `favour_update`, lines that both sides changed take the regenerated form; all other edits are kept.
    """
    if current == base:
        return updated, True
    if updated in (base, current):
        return current, True
    with tempfile.TemporaryDirectory(prefix="genii-merge-") as tmp:
        paths = []
        for name, text in (("current", current), ("base", base), ("updated", updated)):
            path = Path(tmp) / name
            path.write_text(text)
            paths.append(str(path))
        result = subprocess.run(
            ["git", "merge-file", "-p", *(["--theirs"] if favour_update else []), "-L", "your version", "-L", "generated earlier", "-L", "this change", *paths],
            capture_output=True, text=True, timeout=30,
        )  # fmt: skip
    if result.returncode < 0 or result.returncode > 127:
        raise WorkspaceError(f"Merge failed: {result.stderr.strip()}")
    return result.stdout, result.returncode == 0
